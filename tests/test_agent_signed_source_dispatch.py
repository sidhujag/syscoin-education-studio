"""Exact source admission between a model connection and its first POST.

The SDK, personal SQLite, signed receipts and Responses request are real.
Only Studio's authoritative source projection and the HTTPS edge are synthetic.
"""
from tests.local_result_fixture import local_status
from base64 import b64encode
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from studio import agent_arrival as wire, agent_arrival_mail as mail, agent_inference as ai
from studio import agent_local, agent_mail_context, agent_store, client_provider
from studio.agent import Agent
from tests import provider_fixtures as http
from tests.native_work_fixture import openai_reply

ROUTE = "openai:source-proof-fixture"
KEY = "synthetic-source-proof-credential"
JPEG = b"\xff\xd8\xffsource one\xff\xd9"
OTHER = b"\xff\xd8\xffsource two\xff\xd9"


class SourceDispatch(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Stay offline.")))
        self.enterContext(patch.dict(os.environ, SOURCE_FIXTURE_KEY=KEY))
        self.a = Agent.create(Path(self.enterContext(TemporaryDirectory()))/"actor", "Verifier")
        self.signer = Ed25519PrivateKey.generate()
        self.workspace = wire._public(self.signer)
        self.reference, self.member = "a"*32, "verifier"
        with self.a.store(write=True) as db:
            wire.seed(db)
            db.execute("""UPDATE arrival_link SET workspace=?,reference=?,origin='',id=1,state='placed',member=?""",
                       (self.workspace,self.reference,self.member))
        self.grant()
        self.a.prefer(ROUTE)
        self.http = self.enterContext(patch.object(client_provider,"HTTPSConnection")).return_value
        self.http.getresponse.side_effect = lambda: http.reply(openai_reply(self.http,self.choice))
        self.packet, self.delivered, self.previews = [], [], [JPEG,OTHER]
        self.choice = dict(action="answer",text="Checked.")
        self.page, self.group, self.allowed = None, False, True
        self.proof_member = self.member
        self.after_connection = self.connected = False
        self.http.connect.side_effect = self.connect

    def grant(self, previews=True):
        with self.a.store(write=True) as db:
            ai.grant(db,self.a.actor,route=ROUTE,key_env="SOURCE_FIXTURE_KEY",private=True,
                     tools=["media_previews"] if previews else [],calls=12,
                     provider_managed=True,input_rate=50,output_rate=30)

    def connect(self):
        self.connected = True
        if self.after_connection:
            self.after_connection()

    def message(self):
        msg = dict(id=7,sender="owner",subject="Current evidence",body="Check the release.",
                   kind="message",reply_to=None,can_reply=True,recipient_rank="staff")
        if self.group:
            msg.update(kind="group",group_id=3,revision=1,
                       as_member=dict(name="Verifier",role="Reviewer"),can_acknowledge=True)
        if self.previews:
            msg["media"] = [dict(slot=i*2,mime="image/png",size=1024,withheld=False,
                                 preview=sha256(raw).hexdigest()) for i,raw in enumerate(self.previews) if raw]
        msg["source"] = agent_store.digest([self.reference,self.member,msg])
        return msg

    def send(self, packet):
        fields = wire._verify(packet["public_key"],b"request",packet)
        self.assertEqual((fields["workspace"],fields["reference"]),(self.workspace,self.reference))
        action,data = fields["action"],fields["data"]
        self.packet.append((action,data))
        msg = self.message()
        if action=="poll" and "preview" in data:
            if not self.allowed or data["source"]!=msg["source"]:
                raise ValueError("Source unavailable.")
            raw = self.previews[data["preview"]//2]
            result = dict(event=7,slot=data["preview"],mime="image/png",size=1024,
                          preview=b64encode(raw).decode("ascii"))
        elif action=="poll" and "preview_check" in data:
            if not self.allowed or data["source"]!=msg["source"]:
                raise ValueError("Source unavailable.")
            result = dict(event=7,source=msg["source"])
        elif action=="poll" and "lookup" in data:
            if not self.allowed or data["source"]!=msg["source"]:
                raise ValueError("Source unavailable.")
            result = dict(page=self.page,check=agent_store.digest([msg["source"],data["lookup"],self.page]))
        elif action=="poll":
            messages = [] if self.delivered or "groups_after" in data and not self.group else [msg]
            result = dict(enabled=True,messages=messages,contacts=[])
        elif action=="deliver":
            if not self.allowed or data["source"]!=msg["source"]:
                raise ValueError("Source unavailable.")
            self.delivered.append(data)
            result = dict(state="delivered",event=9)
        else:
            raise AssertionError(action)
        member = self.proof_member if self.connected and "lookup" in data else self.member
        return wire._signed(self.signer,b"reply",dict(request=agent_store.digest(packet),
                            id=1,state="placed",member=member,result=result))

    def wake(self, *, decide=False):
        # A cold actor is intentional: signed proof and receipt are local
        # durable state, never a cached provider result.
        self.a = Agent(self.a.path)
        return mail.idle(self.a,self.send,mail_tools=True,distinguish_wait=True,decide=decide)

    def assert_ranking(self, *, ranked, completed=0, charges=1):
        with self.a.store() as db:
            (objective,), = db.execute("SELECT DISTINCT objective FROM agent_model_runs")
            row, = ai.measurements(db,self.a.actor,objective)
        self.assertEqual((row["attempts"],row["completed"],row["charges"]),(1,completed,charges))
        self.assertEqual((row["ranked_attempts"],row["ranked_completed"]),(ranked,completed))

    def assert_refused(self, paid_before=0):
        state = self.wake()
        self.assertEqual(self.http.request.call_count,paid_before)
        self.assertEqual(state,"failed")
        self.assertFalse(self.delivered)
        with self.a.store() as db:
            row, = db.execute("SELECT * FROM agent_model_runs WHERE state='failed'")
            self.assertEqual((row["reason"],row["cost"],row["inputs"],row["outputs"],row["text"],row["proposed"]),
                             (ai.SOURCE_REFUSED,0,0,0,"",None))
            if not paid_before:
                self.assertEqual(tuple(ai._window(db,row["payer"],agent_local.now())),(1,0,0))
        self.after_connection = self.connected = False
        # The failed exact admission is visible, but the next automatic
        # work opportunity is free; never retry the refused model.
        self.assertEqual(self.wake(),"inactive")
        self.assertEqual(self.http.request.call_count,paid_before)
        self.assertFalse(self.delivered)
        self.assert_ranking(ranked=0,charges=paid_before+1)

    def test_direct_partial_attachment_removed_at_connect(self):
        self.after_connection = lambda: self.previews.__setitem__(1,None)
        self.assert_refused()
        self.assertEqual([p["preview"] for a,p in self.packet if "preview" in p],[0,2])

    def test_retire_media_lesson_only_on_signed_removal(self):
        from studio import agent_memory_mail, agent_messages
        from studio.agent_store import digest
        self.a.memory(enabled=True,profile="Check the release.")
        lesson = "The release chart uses aqua triangles."
        self.choice["reflection"] = dict(topic="release",insight=lesson,summary=lesson,importance="normal")
        original = dict(id=7,at=1770000007,sender="owner",name="Owner",kind="message",title="Current evidence",
                        thread="dm:"+self.member,text=self.message()["body"])
        question = dict(id=11,kind="message",sender="owner",body="Which release chart?",source=digest("second"))
        current = dict(original,id=11,at=1770000011,text=question["body"])
        attached = dict(original,media_check=digest(self.message()["media"]))
        transport = self.send

        def send(packet):
            fields = wire._verify(packet["public_key"],b"request",packet)
            data = fields["data"]
            if fields["action"]=="events":
                raise ValueError("Replay unavailable.")
            if fields["action"]!="poll" or "recall" not in data:
                return transport(packet)
            items = [row for row in (current,old) if row and row["id"] in data["recall"]]
            result = dict(items=items,check=digest([data["source"],data["recall"],items]))
            return wire._signed(self.signer,b"reply",dict(request=digest(packet),id=1,state="placed",
                                                        member=self.member,result=result))

        def check(present):
            self.a = Agent(self.a.path)
            frame = agent_memory_mail.prepare(self.a,send,question)
            self.assertEqual(lesson in str(frame.projection()),present)
            self.assertEqual(lesson in str(self.a.reflections()),present)
            self.assertEqual(frame.recall,(11,))
            self.assertEqual(frame.check,digest([question["source"],[11],[current]]))
            self.assertNotIn("media_",str(frame.projection()))
            self.http.request.assert_called_once()

        old = attached
        with patch.object(self,"send",send):
            self.assertEqual(self.wake(),"completed")
        for old in (attached, None, original, dict(original,media_check=digest("withheld"))):
            check(True)
        with self.assertRaises(TimeoutError):
            agent_memory_mail.prepare(self.a,Mock(side_effect=TimeoutError),question)
        check(True)
        old = dict(original,media_revision=digest([0]))
        check(False)
        with self.a.store(write=True) as db:
            agent_messages.capture_history(self.a,db,[original])
        check(False)

    def test_addressed_group_replaced_at_connect(self):
        self.group = True
        self.after_connection = lambda: self.previews.__setitem__(0,OTHER)
        self.assert_refused()
        self.assertEqual([p["preview"] for a,p in self.packet if "preview" in p],[0,2])

    def test_current_preview_healthy(self):
        self.assertEqual(self.wake(),"completed")
        self.http.request.assert_called_once()
        body = json.dumps(json.loads(self.http.request.call_args.kwargs["body"]))
        self.assertEqual(body.count("data:image/jpeg;base64,"),2)
        for raw in self.previews:
            self.assertIn(b64encode(raw).decode("ascii"),body)
        self.assertEqual(len(self.delivered),1)
        self.assertEqual(self.wake(),"idle")
        self.http.request.assert_called_once()
        self.assert_ranking(ranked=1,completed=1)

    def test_selected_shared_page_withdrawn_at_connect(self):
        self.previews = []
        self.page = dict(items=[dict(key="project:1",title="Current work")])
        self.choice = dict(action="worklog",text="")
        self.assertEqual(self.wake(),"ready")
        self.choice = dict(action="answer",text="Checked.")
        self.after_connection = lambda: setattr(self,"allowed",False)
        self.assert_refused(paid_before=1)

    def test_combined_page_and_preview_has_one_coherent_late_proof(self):
        self.page = dict(items=[dict(key="project:1",title="Current work")])
        self.choice = dict(action="worklog",text="")
        self.assertEqual(self.wake(),"ready")
        self.choice = dict(action="answer",text="Checked.")
        late = []
        self.after_connection = lambda: late.append(len(self.packet))
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.http.request.call_count,2)
        # Exactly one signed lookup proof between second connect and the
        # answer, not an additional independent media proof.
        after = self.packet[late[0]:]
        self.assertEqual([a for a,_ in after],["poll","poll","deliver"])
        self.assertEqual(after[0][1],after[1][1])
        self.assertIn("lookup",after[0][1])
        self.assertEqual(len(self.delivered),1)

    def combined_refusal(self, change):
        self.page = dict(items=[dict(key="project:1",title="Current work")])
        self.choice = dict(action="worklog",text="")
        self.assertEqual(self.wake(),"ready")
        self.choice = dict(action="answer",text="Checked.")
        self.after_connection = change
        self.assert_refused(paid_before=1)

    def test_combined_page_and_preview_denies_changed_sibling(self):
        self.combined_refusal(lambda: self.previews.__setitem__(1,None))

    def test_combined_page_and_preview_denies_replaced_preview(self):
        self.combined_refusal(lambda: self.previews.__setitem__(0,OTHER))

    def test_combined_page_and_preview_denies_changed_page(self):
        self.combined_refusal(lambda: setattr(self,"page",dict(items=[dict(key="project:1",title="Replacement work")])))

    def test_shared_page_wrong_signed_member_is_not_current(self):
        self.previews = []
        self.page = dict(items=[dict(key="project:1",title="Current work")])
        self.choice = dict(action="worklog",text="")
        self.assertEqual(self.wake(),"ready")
        self.choice = dict(action="answer",text="Checked.")
        self.after_connection = lambda: setattr(self,"proof_member","foreign")
        # Even a correctly signed identical page hash can't change the
        # selected actor's seat at this late proof.
        self.assertEqual(self.wake(),"failed")
        self.http.request.assert_called_once()
        self.assertFalse(self.delivered)

    def test_independent_group_answer_survives_rejected_timer(self):
        self.group=True
        self._independent_answer(decide=True)

    def test_group_without_another_decision_keeps_rejected_timer_private(self):
        self.group=True
        self._independent_answer(one_shot=True)

    def test_independent_direct_answer_survives_rejected_timer(self):
        self._independent_answer()

    def _independent_answer(self, *, decide=False, one_shot=False):
        from studio import agent_reminders
        self.previews=[]
        self.a.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=2000000))
        answer="The west entrance is open."
        def reply():
            if self.http.request.call_count==2:
                return http.reply(openai_reply(self.http,dict(action="answer",text=answer)))
            doc=openai_reply(self.http,dict(action="answer",text=answer+" I set the reminder."))
            doc["output"].append(dict(type="function_call",call_id="later",
                name="schedule_reminder",arguments='{"at":1}',status="completed"))
            return http.reply(doc)
        self.http.getresponse.side_effect=reply
        if one_shot:
            self.assertEqual(self.wake(),"failed")
            self.assertEqual(self.wake(),"inactive")
            self.assertFalse(self.delivered)
            self.http.request.assert_called_once()
            with self.a.store() as db:
                request,=db.execute("SELECT request_id FROM agent_model_runs").fetchone()
                self.assertEqual(local_status(ai.receipt(db,self.a.actor,request)["local_results"]),
                                 {"schedule_reminder":dict(ok=False)})
                self.assertFalse(agent_reminders.pending(db))
            return
        self.assertEqual(self.wake(decide=decide),"ready")
        self.assertFalse(self.delivered)
        self.http.request.assert_called_once()
        self.assertEqual(self.wake(decide=decide),"completed")
        self.assertEqual([x["body"] for x in self.delivered],[answer])
        self.assertEqual(self.http.request.call_count,2)
        with self.a.store() as db:
            request,=db.execute("SELECT request_id FROM agent_model_runs WHERE request_id GLOB 'mail-choose:*'").fetchone()
            self.assertEqual(local_status(ai.receipt(db,self.a.actor,request)["local_results"]),
                             {"schedule_reminder":dict(ok=False)})
            self.assertFalse(agent_reminders.pending(db))

    def test_ordinary_failed_choice_remains_held(self):
        self.previews = []
        self.choice = dict(action="invalid",text="Unusable output.")
        self.assertEqual(self.wake(),"failed")
        self.http.request.assert_called_once()
        self.assertEqual(self.wake(),"held")
        self.http.request.assert_called_once()
        self.assert_ranking(ranked=1)

    def test_source_verifier_requires_explicit_true(self):
        # Test the generic gate as well as the SDK call site. No truthy
        # value, malformed proof or ordinary exception can authorize POST.
        offer = agent_mail_context._Mail({}, {}, {}, 0, 0, "source-proof")
        for i, value in enumerate((False,None,1,"yes",{},wire.Superseded("newer"),TimeoutError("no proof"),
                                    wire.ResponseRejected("denied"),wire.SequenceRejected("stale"),TypeError("malformed"),True)):
            def proof():
                self.assertTrue(self.connected)
                # A successful independent writer also proves this callback
                # was not invoked under the personal writer lock.
                with self.a.store(write=True) as db:
                    db.execute("UPDATE person SET paused=0")
                if isinstance(value,Exception):
                    raise value
                return value
            with self.subTest(value=value):
                self.connected=False
                with agent_store.database(self.a.path,detached=True) as db:
                    receipt = ai.infer(db,self.a.actor,"Current evidence.",objective="proof",
                                       request_id=f"verify-{i}",now=1000+i,route=ROUTE,context="private",
                                       personal=offer,before_send=lambda db,target:True,verify_source=proof)
                self.assertEqual(receipt["state"],"completed" if value is True else "failed")
                if value is not True:
                    self.assertEqual((receipt["reason"],receipt["cost_micros"]),(ai.SOURCE_REFUSED,0))
        self.http.request.assert_called_once()


    def test_local_revocation_during_positive_proof_never_posts(self):
        offer = agent_mail_context._Mail({}, {}, {}, 0, 0, "source-proof")
        def proof():
            self.assertTrue(self.connected)
            self.grant(previews=False)
            return True
        with agent_store.database(self.a.path,detached=True) as db:
            receipt = ai.infer(db,self.a.actor,"Current evidence.",objective="proof",
                               request_id="revoked",now=1000,route=ROUTE,context="private",
                               personal=offer,before_send=lambda db,target:True,verify_source=proof)
        self.assertEqual((receipt["state"],receipt["cost_micros"]),("failed",0))
        self.assertEqual(receipt["reason"],"Authorization changed before dispatch.")
        self.http.request.assert_not_called()
        self.assert_ranking(ranked=0)

    def test_non_callable_verifier_does_not_reserve(self):
        offer = agent_mail_context._Mail({}, {}, {}, 0, 0, "source-proof")
        with agent_store.database(self.a.path,detached=True) as db, self.assertRaises(ValueError):
            ai.infer(db,self.a.actor,"Current evidence.",objective="proof",
                     request_id="malformed",now=1000,route=ROUTE,context="private",
                     personal=offer,before_send=lambda db,target:True,verify_source=True)
        with self.a.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs").fetchone())
        self.http.connect.assert_not_called()
        self.http.request.assert_not_called()
