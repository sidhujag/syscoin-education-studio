"""Signed offline conversations distinguish a private tool preamble from a final reply."""
from tests.local_result_fixture import local_status
import json
from unittest import TestCase

from studio import agent_arrival as wire, agent_arrival_mail as mail, agent_inference as ai
from studio import agent_local, agent_models, agent_reminders, agent_store
from studio.agent import Agent
from tests import test_agent_owner_unified as owner, test_agent_shared_learning as shared
from tests.borrowed_fixture import setup_fixture


class MailPreamble(TestCase):
    def conversation(self,kind,sender,*,rejected=False,blank=False,exhausted=False,listen=False):
        f=setup_fixture(self,shared.SharedLearning())
        w=f.w
        w.hide_anchor=True
        if kind!="message":
            f.message(kind=="group")
            if sender=="owner":
                w.msg.update(sender=sender)
                w.msg["observation"]["name"]="Owner"
                w.rows[-1].update(sender=sender,name="Owner")
        if exhausted:
            with w.agent.store(write=True) as db:
                ai.grant(db,w.agent.actor,route=owner.ROUTE,private=True,calls=1,payer="own")
        w.agent.continuation(dict(route=owner.ROUTE,effort="low",steps=4,budget_micros=0))

        preamble="I am recording the private calibration details."
        note=dict(id="note",name="write_notepad",arguments=dict(text="Private pad 823."))
        timer=dict(id="timer",name="schedule_reminder",arguments={})
        calls=[timer]
        expected=dict(schedule_reminder=dict(ok=False))
        if not rejected:
            valid=kind!="message"
            timer["arguments"]=dict(at=agent_local.now()+3600 if valid else 1,reason="Private timer 481.")
            calls.append(note)
            expected=dict(schedule_reminder=dict(ok=valid),write_notepad=dict(ok=True))
        if listen:
            f.action="read"
            calls.append(dict(id="ack",name="listen",arguments={}))
        prompts=[]
        def model(route,prompt,**kw):
            prompts.append(json.loads(prompt))
            if len(prompts)==1:
                return agent_models.native_turn("" if blank else preamble,calls,kw["functions"]),(30,8)
            return agent_models.NativeTurn("I will check."),(30,8)
        w.model.side_effect=model

        requests=[]
        def send(packet):
            requests.append(wire._verify(packet["public_key"],b"request",packet))
            return (w.send if kind=="message" else f.send)(packet)
        def wake():
            return mail.run_one(Agent(w.agent.path),send,automatic=True,mail_tools=True,decide=True)["state"]
        def bodies():
            return [r["data"]["body"] for r in requests if r["action"]=="deliver"]
        def settled():
            with Agent(w.agent.path).store() as db:
                request,=db.execute("SELECT request_id FROM agent_model_runs WHERE request_id GLOB 'mail-choose:*'").fetchone()
                receipt=ai.receipt(db,w.agent.actor,request)
                self.assertEqual(local_status(receipt["local_results"]),expected)
                saved=db.execute("SELECT text FROM memories WHERE id='working-notepad'").fetchone()
                self.assertEqual(saved[0] if saved else None,None if rejected else note["arguments"]["text"])
                pending=agent_reminders.pending(db)
                self.assertEqual([r["reason"] for r in pending],["Private timer 481."] if expected["schedule_reminder"]["ok"] else [])
                return pending

        self.assertEqual(wake(),"read" if listen else "ready")
        self.assertEqual(bodies(),[""] if listen else [])
        self.assertEqual(len(prompts),1)
        self.assertNotIn("previous_local_results",prompts[0])
        original=settled()
        if not listen:
            self.assertEqual(wake(),"held" if exhausted else "delivered")
            self.assertEqual(len(prompts),1 if exhausted else 2)
            self.assertEqual(bodies(),[] if exhausted else ["I will check."])
            if not exhausted:
                self.assertEqual(local_status(prompts[1]["previous_local_results"]),expected)
                if kind!="message":
                    self.assertEqual(prompts[1]["sender"]["id"],sender)
            self.assertEqual(settled(),original)
        for private in (preamble,"Private timer 481.","Private pad 823.","previous_local_results"):
            self.assertNotIn(private,str(requests))

    def test_owner_dm_pending_note_and_declined_reminder(self):
        self.conversation("message","owner")

    def test_peer_dm_with_private_preamble(self):
        self.conversation("handoff","colleague")

    def test_group_with_private_preamble(self):
        for sender in ("owner","colleague"):
            with self.subTest(sender=sender):
                self.conversation("group",sender)

    def test_rejected_only_call_still_returns_a_result(self):
        for blank in (False,True):
            with self.subTest(blank=blank):
                self.conversation("message","owner",rejected=True,blank=blank)

    def test_last_call_keeps_local_effects_without_a_reply(self):
        self.conversation("handoff","colleague",exhausted=True)

    def test_explicit_group_acknowledgement_keeps_its_own_action(self):
        self.conversation("group","colleague",listen=True)

    def test_owner_read_keeps_its_signed_page_alongside_a_note(self):
        f=setup_fixture(self,owner.OwnerUnified())
        f.hide_anchor=True
        f.agent.continuation(dict(route=owner.ROUTE,effort="low",steps=4,budget_micros=0))
        prompts=[]
        def model(route,prompt,**kw):
            prompts.append(json.loads(prompt))
            if len(prompts)==1:
                read=dict(id="list",name="read_worklog",arguments=dict(selector=""))
                note=dict(id="note",name="write_notepad",arguments=dict(text="Private notes."))
                return agent_models.native_turn("Private preamble.",(read,note),kw["functions"]),(30,8)
            return agent_models.NativeTurn("I reviewed the worklog."),(30,8)
        f.model.side_effect=model
        def wake():
            return mail.run_one(Agent(f.agent.path),f.send,automatic=True,mail_tools=True,decide=True)["state"]
        self.assertEqual(wake(),"ready")
        self.assertFalse(f.delivered)
        self.assertEqual(wake(),"delivered")
        self.assertEqual(len(prompts),2)
        lookup=dict(action="worklog")
        self.assertEqual(prompts[1]["lookup"],lookup)
        self.assertEqual(local_status(prompts[1]["previous_local_results"]),dict(write_notepad=dict(ok=True)))
        sent,=[r["data"] for r in f.requests if r["action"]=="deliver"]
        page=dict(items=[f.rows[1]],before=0)
        self.assertEqual(sent["check"],agent_store.digest([f.msg["source"],lookup,page]))
        self.assertEqual(sent["body"],"I reviewed the worklog.")
        self.assertNotIn("Private preamble.",str(f.requests))
        self.assertNotIn("Private notes.",str(f.requests))
