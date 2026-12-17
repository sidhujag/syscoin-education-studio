"""Stopped-team conversations, with local storage and a scripted transport only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from importlib.util import find_spec
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, local
from types import SimpleNamespace
from unittest import SkipTest, TestCase
from unittest.mock import Mock, patch

if not all(find_spec(name) for name in ("fastapi","cryptography","psycopg","psycopg_pool")):
    raise SkipTest("Requires the hosted API dependencies.")

from studio import (cloud, cloud_direct, cloud_identity, cloud_media, cloud_presence, cloud_provider,
                    cloud_view, org_capacity, org_chat, org_knowledge, org_runtime, org_spoken,
                    org_store as store, organization)
from tests.test_cloud_provider import response, reply


class Pool:
    def __init__(self):
        self.state=local()

    @contextmanager
    def connection(self):
        self.state.active=True
        try:
            yield self
        finally:
            self.state.active=False

    def execute(self, query, *args):
        if "advisory_xact_lock" not in query and "studio_media" not in query:
            raise AssertionError(query)
        return []


class Direct(TestCase):
    def setUp(self):
        self.now=1800000000
        self.path=Path(self.enterContext(TemporaryDirectory()))/"org.db"
        store.init(self.path,now=self.now-100)
        self.s=cloud.Service.__new__(cloud.Service)
        self.s.pool=Pool()
        self.s.config=SimpleNamespace(model="test-chat")
        self.s.vault=Mock()
        self.s.vault.metadata.return_value={"configured":True,"revision":7}
        self.route=Mock(return_value=7)
        self.sector=Mock(return_value="fixture-only")
        self.swarm=self.s.swarm=SimpleNamespace(db_path=self.path,model_provider="api",
            org_api_request=cloud_provider.Provider(Mock(side_effect=AssertionError),for_sector=self.sector),
            org_api_model="test-chat",org_parallelism=2,org_route_revision=self.route)
        self.transport=self.enterContext(patch.object(cloud_provider,"HTTPSConnection")).return_value
        self.transport.getresponse.side_effect=lambda:reply(response({"answer":"Let's check the log."}))
        self.sent=[]
        def send(method,path,*,body,headers):
            self.assertFalse(getattr(self.s.pool.state,"active",False))
            self.sent.append(json.loads(body))
        self.transport.request.side_effect=send
        self.n=0

    def post(self,text="What should we check?",actor="coordinator",**fields):
        self.n+=1
        payload=dict(action="message",body=text,version=1,request_id=f"m{self.n}",
                     member_id=actor,direct=True)
        payload.update(fields)
        saved=organization.act(self.swarm,payload,now=self.now)
        self.assertEqual(saved,organization.act(self.swarm,payload,now=self.now))
        return dict(member_id=actor,event_id=saved["event_id"],model="test-chat",
                    confirm_spend=True,version=1)

    def ask(self, data):
        return cloud_direct.reply(self.s,data,clock=lambda:self.now)

    def test_lost_reply_survives_restart_but_not_removal_and_rejoin(self):
        from tests import test_org_runtime as scripted

        class WorkerLost(BaseException):
            pass

        f=scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.enterContext(patch("time.time",side_effect=lambda:f.now))
        self.s.identity=Mock()
        self.s.identity.validate.return_value=cloud_identity.Principal("owner@example.invalid","owner",f.now+900,f.now+300)
        def read(member,status=200):
            op="conversation" if ":" in member else "messages"
            response=self.s.handle(op,{},"","",member)
            self.assertEqual(response.status_code,status)
            return json.loads(response.body).get("reply_holds")

        room=f.owner_action("create_group",title="Review",members=["coordinator","engineering"])["group_id"]
        thread=f"group:{room}"
        f.owner_action("group_message",group_id=room,revision=1,body="@Aster Please check the diagram.")
        def lose_reply():
            raise WorkerLost()
        with self.assertRaises(WorkerLost):
            f.tick(during=lose_reply)
        f.restart()
        self.s.swarm=f.swarm
        f.now+=org_runtime.LEASE-1
        self.assertIsNone(read(thread))
        f.now+=1
        self.assertEqual(read(thread),["coordinator"])
        self.assertEqual(read("coordinator"),["coordinator"])
        self.assertIsNone(read("engineering"))
        f.owner_action("remove_group",group_id=room,revision=1,members=["coordinator"])
        f.owner_action("add_group",group_id=room,revision=2,members=["coordinator"])
        self.assertIsNone(read(thread))
        self.assertEqual(read("dm:coordinator"),["coordinator"])
        self.s.identity.validate.return_value=cloud_identity.Principal("reader@example.invalid","viewer",f.now+900,0)
        for member in ("coordinator",thread):
            self.assertIsNone(read(member,403))
        self.assertEqual(f.request.call_count,1)

    def test_private_reply_changes_only_own_meet_intent_once_while_stopped(self):
        from studio import cloud_calendar, org_attendance
        actor="spanish-examples"
        invite=cloud_calendar.Invitation(actor,"test","https://meet.google.com/abc-defg-hij",
                                          self.now-10,self.now+600,"test@example.invalid")
        with store.database(self.path,write=True) as db:
            org_attendance.sync(db,{actor:invite},self.now)
        self.transport.getresponse.side_effect=lambda:reply(response({
            "answer":"I have left.","meet_action":"leave","follow_up":"What's next?"}))
        question=self.post("Please stay out of this call for privacy.",actor)
        receipt=self.ask(question)
        self.assertEqual(receipt["state"],"answered")
        self.assertEqual(self.ask(question),receipt)
        self.assertEqual(len(self.sent),1)
        self.assertIn("leave",json.loads(self.sent[0]["input"])["meet"]["actions"])
        with store.database(self.path) as db:
            self.assertFalse(store.settings(db)["enabled"])
            self.assertEqual(org_attendance.view(db,actor,self.now)["state"],"staying out")
            page=org_chat.history(db,self.now,"dm:"+actor)
            self.assertIn("stay out",page["items"][-1]["body"])
            self.assertFalse(org_chat.suggestion(db,page,None))
        self.transport.getresponse.side_effect=lambda:reply(response({"answer":"Requesting.","meet_action":"join"}))
        self.assertEqual(self.ask(self.post("You can come back now.",actor))["state"],"answered")
        self.assertEqual(len(self.sent),2)
        with store.database(self.path) as db:
            self.assertEqual(org_attendance.view(db,actor,self.now)["state"],"return")

    def test_stopped_leave_blocks_replacement_during_reply_and_after_old_end(self):
        from dataclasses import replace
        from studio import cloud_calendar, org_attendance
        actor="spanish-examples"
        item=cloud_calendar.Invitation(actor,"first","https://meet.google.com/abc-defg-hij",
                                      self.now-10,self.now+21,"test@example.invalid")
        with store.database(self.path,write=True) as db:
            org_attendance.sync(db,{actor:item},self.now)
        new=replace(item,room="second",end=self.now+300)
        def replace_invite():
            self.now+=3
            with store.database(self.path,write=True) as db:
                self.assertNotIn(actor,org_attendance.sync(db,{actor:new},self.now))
                with self.assertRaises(store.Conflict):
                    org_attendance.claim(db,new,self.now)
            self.now=item.end+1
            return reply(response({"answer":"Leaving.","meet_action":"leave"}))
        self.transport.getresponse.side_effect=replace_invite
        receipt=self.ask(self.post("Please step out for privacy.",actor))
        self.assertEqual(receipt["state"],"answered")
        with store.database(self.path,write=True) as db:
            self.assertNotIn(actor,org_attendance.sync(db,{actor:new},self.now))
            self.assertEqual(org_attendance.view(db,actor,self.now)["state"],"staying out")

    def test_one_paid_answer_includes_an_optional_cached_draft_never_a_new_message(self):
        hint="Could you show me that example?"
        self.transport.getresponse.side_effect=lambda:reply(response({"answer":"I have one example.","follow_up":hint}))
        request=self.post()
        self.assertEqual(self.ask(request)["state"],"answered")
        schema=self.sent[0]["text"]["format"]["schema"]
        self.assertEqual(set(schema["required"]),{"answer","follow_up"})
        with store.database(self.path) as db:
            page=org_chat.history(db,self.now,"dm:coordinator")
            self.assertEqual(len(page["items"]),2)
            self.assertEqual(org_chat.suggestion(db,page,None),{"follow_up":hint})
            self.assertEqual(org_chat.suggestion(db,page,100),{})
            self.assertNotIn(hint,str(page))
        self.post("A different question.")
        with store.database(self.path) as db:
            self.assertFalse(org_chat.suggestion(db,org_chat.history(db,self.now,"dm:coordinator"),None))
        self.assertEqual(len(self.sent),1)

    def test_one_off_member_and_owner_can_resolve_direct_and_indirect_managers(self):
        for actor,question,expected in (
            ("engineering-team","Are you reporting to me?",["Mika Soren","Aster Venn"]),
            ("coordinator","Who does Dario report to?",[]),
            ("spanish-examples","Who is your lead?",["Sol Miret","Idris Noll","Aster Venn"])):
            self.assertEqual(self.ask(self.post(question,actor))["state"],"answered")
            person=json.loads(self.sent[-1]["input"])["person"]
            self.assertEqual([m["name"] for m in person["management_chain"]],expected)
            self.assertIn("Dario Moss",str(person["org_chart"]["direct_reports_by_manager"]["Mika Soren"]))
            self.assertEqual(person["email"]["state"],"no linked inbox")

    def test_http_stopped_chat_and_acknowledgment_replay(self):
        if not (find_spec("httpx") or find_spec("httpx2")):
            self.skipTest("Requires the in-process test client.")
        from fastapi.testclient import TestClient
        self.s.config.origin="https://studio.example.invalid"
        self.s.config.alias=""
        self.s.identity=Mock()
        self.s.identity.validate.return_value=cloud_identity.Principal(
            "owner@example.invalid","owner",self.now+600,self.now+300)
        client=self.enterContext(TestClient(cloud.routes(self.s),base_url=self.s.config.origin,
            headers={"X-Studio-Request":"1","Origin":self.s.config.origin}))
        url="/api/studio?op="
        model=client.get(url+"session").json()["direct_model"]
        payload=dict(member_id="coordinator",request_id="http1",body="How are you?",version=1,direct=True)
        saved=client.post(url+"message",json=payload)
        self.assertEqual(saved.status_code,200,saved.text)
        event=saved.json()["event_id"]
        self.assertEqual(client.post(url+"message",json=payload).json(),saved.json())
        conversation=url+"messages&member=coordinator"
        self.assertEqual(client.get(conversation).json()["direct"],dict(id=event,state="saved"))
        self.assertFalse(self.sent)
        data=dict(member_id="coordinator",event_id=event,model=model,version=1,confirm_spend=True)
        result=client.post(url+"reply",json=data)
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(result.json()["state"],"answered")
        self.assertEqual(client.post(url+"reply",json=data).json(),result.json())
        self.assertEqual(len(self.sent),1)
        history=client.get(conversation).json()
        self.assertNotIn("direct",history)
        self.assertEqual([x["id"] for x in history["items"]],[event,result.json()["report"]])
        self.assertEqual(history["items"][-1]["body"],"Let's check the log.")
        with store.database(self.path) as db:
            self.assertFalse(store.settings(db)["enabled"])

    def test_private_chat_needs_neither_start_nor_worker_and_keeps_queue(self):
        with store.database(self.path) as db:
            actors=dict(db.execute("SELECT id,sector FROM org_members WHERE active"))
        self.assertGreater(len(actors),30)
        other=self.post("Please work on this later.",direct=False)
        with store.database(self.path) as db:
            initial=dict(store.settings(db))
            minds=list(map(tuple,db.execute("SELECT * FROM org_minds")))
        for actor,sector in actors.items():
            with self.subTest(actor=actor):
                data=self.post(actor=actor)
                saved=self.ask(data)
                self.assertEqual(saved["state"],"answered")
                self.sector.assert_called_with(sector)
                packet=self.sent[-1]
                self.assertNotIn("tools",packet)
                self.assertFalse(packet["store"])
                self.assertIn("language of the latest owner message",packet["instructions"])
                self.assertEqual(json.loads(packet["input"])["messages"][0]["id"],data["event_id"])
                with store.database(self.path) as db:
                    history=org_chat.history(db,self.now,"dm:"+actor)["items"]
                    self.assertEqual(history[-1]["answers"],[data["event_id"]])
                    self.assertEqual(history[-1]["member_id"],actor)
                    self.assertEqual(org_spoken.history(db,actor,self.now)[-1]["text"],
                        "In reply to the owner (“What should we check?”) — Let's check the log.")
        self.assertEqual(len(self.sent),len(actors))
        with store.database(self.path) as db:
            self.assertEqual(dict(store.settings(db)),initial)
            self.assertEqual(list(map(tuple,db.execute("SELECT * FROM org_minds"))),minds)
            self.assertEqual([r[0] for r in db.execute("SELECT id FROM org_events WHERE unread")],[other["event_id"]])
            self.assertEqual(org_runtime.allowance(db,self.now)["calls"],len(actors))
            self.assertEqual(org_runtime.allowance(db,self.now)["input_tokens"],125*len(actors))
            self.assertFalse(org_runtime.api_authorized(db,self.swarm))

    def test_two_simultaneous_posts_only_send_once_and_expose_owner_presence(self):
        blocked,release=Event(),Event()
        def delayed():
            blocked.set()
            release.wait(5)
            return reply(response({"answer":"Delivered"}))
        self.transport.getresponse.side_effect=delayed
        data=self.post()
        with ThreadPoolExecutor(max_workers=2) as pool:
            running=pool.submit(self.ask,data)
            try:
                self.assertTrue(blocked.wait(3))
                self.assertEqual(self.ask(data)["state"],"pending")
                with store.database(self.path) as db:
                    self.assertEqual(cloud_presence.read(db,self.now)["coordinator"][0]["threads"],["dm:coordinator"])
                self.assertFalse(any(p["working"] for p in cloud_view.snapshot(self.swarm,owner=False)["members"]))
            finally:
                release.set()
            receipt=running.result()
            self.assertEqual(receipt["state"],"answered")
        self.assertEqual(self.ask(data),receipt)
        self.assertEqual(len(self.sent),1)
        with store.database(self.path) as db:
            self.assertFalse(cloud_presence.read(db,self.now))

    def test_voice_output_does_not_replace_the_owners_open_question(self):
        data=self.post()
        def during():
            with store.database(self.path,write=True) as db:
                store.event(db,self.now,"coordinator","owner","Message from call","Here is the separate link.")
                org_spoken.install(db)
                call_id=db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,deployment)
                    VALUES('talk','coordinator','Studio call','global',?,?,'live',7,'')""",
                                    (self.now,self.now+100)).lastrowid
                call=db.execute("SELECT * FROM org_calls WHERE id=?",(call_id,)).fetchone()
                org_spoken.write(db,call,store.member(db,"coordinator"),
                    [{"id":"hello","role":"assistant","text":"You're welcome.","from":10,"to":80}],self.now)
            return reply(response({"answer":"The diagram."}))
        self.transport.getresponse.side_effect=during
        self.assertEqual(self.ask(data)["state"],"answered")
        with store.database(self.path) as db:
            self.assertIsNone(cloud_direct.latest(db,"coordinator",self.now))
            self.assertEqual(org_chat.history(db,self.now,"dm:coordinator")["items"][-1]["reply"]["id"],data["event_id"])
        self.assertEqual(len(self.sent),1)

    def test_timeout_expiry_and_restart_never_replay_an_authorized_send(self):
        data=self.post()
        self.transport.getresponse.side_effect=TimeoutError("provider details")
        self.assertEqual(self.ask(data)["state"],"unconfirmed")
        self.now+=1800
        store.init(self.path,self.now)
        self.assertEqual(self.ask(data)["state"],"unconfirmed")
        self.assertEqual(len(self.sent),1)
        with store.database(self.path) as db:
            self.assertEqual(org_runtime.allowance(db,self.now)["awaiting"],1)
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE unread").fetchone())

    def test_unspent_preparation_expires_old_sender_cannot_overwrite_recovery(self):
        self._replace_preparation(timeout=False)

    def test_unspent_preparation_returns_uncertain_successor_without_replay(self):
        self._replace_preparation(timeout=True)

    def _replace_preparation(self,*,timeout):
        paused,release=Event(),Event()
        data=self.post()
        def prepare(_):
            paused.set()
            release.wait(5)
            return "fixture-only"
        self.sector.side_effect=prepare
        with ThreadPoolExecutor(max_workers=1) as pool:
            first=pool.submit(self.ask,data)
            try:
                self.assertTrue(paused.wait(3))
                self.assertFalse(self.sent)
                self.assertEqual(self.ask(data)["state"],"pending")
                self.now+=60
                self.sector.side_effect=None
                if timeout:
                    self.transport.getresponse.side_effect=TimeoutError("test timeout")
                receipt=self.ask(data)
                self.assertEqual(receipt["state"],"unconfirmed" if timeout else "answered")
            finally:
                release.set()
            canonical={k:v for k,v in receipt.items() if k!="notice"}
            self.assertEqual(first.result(),canonical)
        self.assertEqual(self.ask(data),canonical)
        self.assertEqual(len(self.sent),1)
        with store.database(self.path) as db:
            self.assertEqual(org_runtime.allowance(db,self.now)["calls"],1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM org_chat_answers").fetchone()[0],0 if timeout else 1)

    def test_different_members_use_parallel_slots_and_respect_their_shared_ceiling(self):
        first=self.post(actor="coordinator")
        second=self.post(actor="engineering")
        third=self.post(actor="marketing")
        one,two,release=Event(),Event(),Event()
        def wait_for_both():
            (two if one.is_set() else one).set()
            release.wait(5)
            return reply(response({"answer":"Here."}))
        self.transport.getresponse.side_effect=wait_for_both
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(self.ask,first)
            try:
                self.assertTrue(one.wait(3))
                b=pool.submit(self.ask,second)
                self.assertTrue(two.wait(3))
                self.assertIn("capacity",self.ask(third)["notice"])
                self.assertEqual(len(self.sent),2)
            finally:
                release.set()
            self.assertEqual([r.result()["state"] for r in (a,b)],["answered","answered"])
        self.assertEqual(self.ask(third)["state"],"answered")
        self.assertEqual(len(self.sent),3)

    def test_process_loss_after_dispatch_keeps_the_spend_and_never_reissues(self):
        data=self.post()
        self.transport.getresponse.side_effect=SystemExit
        with self.assertRaises(SystemExit):
            self.ask(data)
        self.now+=59
        self.assertEqual(self.ask(data)["state"],"pending")
        self.now+=1
        store.init(self.path,self.now)
        self.assertEqual(self.ask(data)["state"],"unconfirmed")
        self.transport.getresponse.side_effect=lambda:reply(response({"answer":"A new answer."}))
        self.assertEqual(self.ask(self.post("New request."))["state"],"answered")
        self.assertEqual(len(self.sent),2)
        with store.database(self.path) as db:
            old=db.execute("SELECT status,charged FROM org_turns ORDER BY id LIMIT 1").fetchone()
            self.assertEqual(tuple(old),("expired",1))
            self.assertEqual(org_runtime.allowance(db,self.now)["awaiting"],1)

    def test_late_receipt_and_team_restart_suppress_answer_but_save_usage(self):
        for reason in ("elapsed","restart"):
            data=self.post()
            def change():
                if reason=="elapsed":
                    self.now+=60
                else:
                    with store.database(self.path,write=True) as db:
                        db.execute("UPDATE org_control SET enabled=1,epoch=epoch+1")
                return reply(response({"answer":"No longer current."}))
            self.transport.getresponse.side_effect=change
            self.assertEqual(self.ask(data)["state"],"unconfirmed")
        with store.database(self.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers").fetchone())
            self.assertEqual(org_runtime.allowance(db,self.now)["output_tokens"],68)

    def test_withdrawal_during_inference_invalidates_recalled_context(self):
        with store.database(self.path,write=True) as db:
            note=store.remember(db,self.now,"owner","personal",store.member(db,"coordinator"),
                "note","Saffron","Orchid is the Saffron release theme.","Notebook")
        def withdraw():
            self.now+=3
            with store.database(self.path,write=True) as db:
                org_knowledge.withdraw(db,note,now=self.now)
            return reply(response({"answer":"Orchid"}))
        self.transport.getresponse.side_effect=withdraw
        self.assertEqual(self.ask(self.post("What is the Saffron release theme?"))["state"],"unconfirmed")
        self.assertIn("Orchid",self.sent[0]["input"])
        with store.database(self.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers").fetchone())

    def test_provider_cooldown_applies_across_members_even_before_first_start(self):
        self.transport.getresponse.side_effect=lambda:reply({"error":{"code":"rate_limit_exceeded"}},
            429,**{"Retry-After":"120"})
        self.assertEqual(self.ask(self.post())["state"],"unconfirmed")
        data=self.post(actor="engineering")
        self.now+=119
        self.assertIn("capacity",self.ask(data)["notice"])
        self.assertEqual(len(self.sent),1)
        self.now+=1
        def delayed():
            self.now+=4
            return reply(response({"answer":"Done"}))
        self.transport.getresponse.side_effect=delayed
        self.assertEqual(self.ask(data)["state"],"answered")
        self.assertEqual(len(self.sent),2)
        with store.database(self.path) as db:
            self.assertEqual(org_capacity.status(db,self.now,2)["effective"],1)
        self.assertEqual(self.ask(self.post())["state"],"answered")
        with store.database(self.path) as db:
            self.assertEqual(org_capacity.status(db,self.now,2)["effective"],2)

    def test_newer_question_before_or_after_dispatch_fences_old_answer(self):
        data=self.post()
        def replace(_):
            self.post("Use the updated plan.")
            return "fixture-only"
        self.sector.side_effect=replace
        self.assertEqual(self.ask(data)["state"],"saved")
        self.assertFalse(self.sent)
        self.sector.side_effect=None
        def later():
            self.post("Correction. Use Tuesday.")
            return reply(response({"answer":"See you Friday."}))
        self.transport.getresponse.side_effect=later
        self.assertEqual(self.ask(self.post())["state"],"unconfirmed")
        with store.database(self.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers").fetchone())
            self.assertEqual(org_runtime.allowance(db,self.now)["output_tokens"],34)

    def test_reject_unrelated_queued_held_or_unconfirmed_inputs(self):
        data=self.post(direct=False)
        with self.assertRaises(store.Conflict):
            self.ask(data)
        data=self.post()
        for kwargs in [dict(member_id="engineering"),dict(confirm_spend=1),dict(model="changed"),
                       dict(version=2),dict(event_id=True),dict(body="different")]:
            with self.assertRaises((ValueError,store.Conflict)):
                self.ask({**data,**kwargs})
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
        with self.assertRaises(store.Conflict):
            self.ask(data)
        with self.assertRaises(store.Conflict):
            self.post()
        self.assertFalse(self.sent)

    def test_budget_and_key_change_block_sending_without_losing_the_question(self):
        data=self.post()
        self.s.vault.metadata.return_value["configured"]=False
        self.assertIn("key",self.ask(data)["notice"])
        self.s.vault.metadata.return_value["configured"]=True
        self.route.return_value=8
        self.assertEqual(self.ask(data)["state"],"saved")
        self.assertFalse(self.sent)
        self.route.return_value=7
        self.assertEqual(self.ask(data)["state"],"answered")
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET budget=1")
        self.assertIn("limit",self.ask(self.post())["notice"])
        self.assertEqual(len(self.sent),1)

    def test_old_private_quote_survives_a_url_or_project_number(self):
        for subject in ("Review Project #41", "Check https://example.invalid/guide"):
            first=self.post(subject)
            for _ in range(12):
                self.post("Other discussion.")
            data=self.post("Please explain this.",reply_to=first["event_id"])
            self.assertEqual(self.ask(data)["state"],"answered")
            self.assertIn(subject,json.loads(self.sent[-1]["input"])["messages"][0]["body"])

    def test_preview_quoted_correction_and_same_member_history(self):
        first=self.post("Use the blue file.")
        self.ask(first)
        self.post("Separate conversation.",actor="engineering")
        data=self.post("Make it green.",reply_to=first["event_id"])
        with patch.object(cloud_media,"previews",return_value=[
                cloud_media.Preview(data["event_id"],0,"image/jpeg",b"sample")]) as previews:
            self.ask(data)
        parts=self.sent[-1]["input"][0]["content"]
        self.assertEqual(parts[-1]["type"],"input_image")
        self.assertIn("blue file",json.loads(parts[0]["text"])["messages"][0]["body"])
        self.assertNotIn("Separate conversation",str(parts))
        self.assertEqual(len(previews.call_args.args[1]["messages"]),1)

    def test_calls_and_confirmed_replies_use_the_owner_session_after_five_minutes(self):
        from studio import cloud_voice
        self.s.identity=Mock()
        data=self.post()
        start={"action":"start","confirm":True}
        voice=self.enterContext(patch.object(cloud_voice,"route",return_value={"sdp":"test"}))
        for role,code in [(None,401),("viewer",403),("owner",200)]:
            user=cloud_identity.Principal("member@example.invalid",role,self.now+3000,self.now-1) if role else None
            self.s.identity.validate.side_effect=lambda _,fresh=False:None if fresh else user
            for op,body in (("reply",data),("voice",start)):
                with self.subTest(role=role,op=op):
                    self.assertEqual(self.s.handle(op,body,"","","").status_code,code)
        self.assertEqual(len(self.sent),1)
        voice.assert_called_once_with(self.s,start,session_end=user.expires_at)
        with patch.object(cloud.time,"time",return_value=user.expires_at-2):
            self.assertEqual(self.s.handle("voice",start,"","","").status_code,428)
        self.assertEqual(voice.call_count,1)
        for op in ("save-key","reveal-key","resource","browser","control","maintenance","assignment","sessions"):
            with self.subTest(op=op):
                self.assertEqual(self.s.handle(op,{"action":"start"},"","","").status_code,428)
