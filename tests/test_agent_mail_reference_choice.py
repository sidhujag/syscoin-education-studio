"""An authorized private DM can deliberately follow a personal mailbox reference."""
import json
from unittest import TestCase
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from studio import agent_arrival as wire, agent_arrival_mail, agent_mail_outbox, agent_mailbox, agent_recall, agent_store
from studio.agent import Agent
from tests import test_agent_iterative_mail_open as mail, test_agent_owner_unified as owner
from tests.borrowed_fixture import setup_fixture
from tests.native_work_fixture import actual_functions


class MailReferenceChoice(TestCase):
    def setUp(self):
        self.box=box=setup_fixture(self,mail.PrivateMailboxLookup())
        self.dm=dm=owner.OwnerUnified()
        dm.signer=Ed25519PrivateKey.generate()
        dm.scope=(wire._public(dm.signer),"a"*32,"worker")
        with box.agent.store(write=True) as db:
            wire.seed(db)
            db.execute("""UPDATE arrival_link SET workspace=?,reference=?,origin='',id=1,
                state='placed',member=?""",dm.scope)
        question="What is the first milestone in the schedule?"
        dm.msg=dict(id=1,kind="message",sender="owner",subject="Schedule",body=question,
                    source=agent_store.digest(question),can_reply=True,
                    observation=dict(at=mail.NOW+1,title="Rae",name="Owner",event_subject="Schedule"))
        dm.rows=[dm.event(1,"message","dm:worker","owner","Owner","Rae",question,event_subject="Schedule")]
        dm.requests=[]
        dm.delivered=[]
        dm.hide_anchor=dm.drop=False
        dm.lesson=box.body[:50]

    def wake(self,action="answer",text="I checked the requested schedule.",send=None):
        self.box.model.return_value=json.dumps(dict(action=action,text=text)),(40,12)
        return agent_arrival_mail.idle(Agent(self.box.slot),send or self.dm.send,mail_tools=True)

    def offered(self):
        options=self.box.model.call_args.kwargs
        self.assertIsNone(options["schema"])
        functions=actual_functions(options)
        self.assertIn("local_recall",functions)
        if "mailbox_read" in functions:
            self.assertEqual(functions["mailbox_read"],agent_mailbox.READ_SCHEMA)
        return "mailbox_read" in functions

    def select(self):
        self.assertEqual(self.wake("history",dict(mailbox=self.box.ident,offset=0)),"ready")
        self.assertTrue(self.offered())
        prompt=self.box.model.call_args.args[1]
        if self.box.model.call_count==1:
            self.assertIn(self.box.ident,str(json.loads(prompt)["your_memory"]))
        self.assertNotIn(self.box.body[:50],prompt)
        self.assertFalse(self.box.requests)
        self.assertFalse(self.dm.delivered)

    def page(self,offset):
        row,=json.loads(self.box.model.call_args.args[1])["local_history"]["items"]
        self.assertEqual((row["id"],row["source"],row["claimed_sender"]),
                         (self.box.ident,"personal_mail",mail.CONTACT))
        self.assertEqual((row["offset"],row["text"]),(offset,self.box.body[offset:offset+2000]))
        self.assertNotIn("reply_allowed",row)
        self.assertNotIn(self.box.native["message_id"],str(row))
        return row["next_offset"]

    def check_private(self):
        with self.box.agent.store() as db:
            dump="\n".join(db.iterdump())
            records=[tuple(row) for row in db.execute("SELECT text,proposed FROM agent_model_runs")]
            records.extend(tuple(row) for row in db.execute("SELECT value,receipt FROM checkpoints"))
        for token in (self.box.body[:50],self.box.body[-45:]):
            self.assertNotIn(token,dump)
            self.assertNotIn(token,str(self.dm.requests))
        self.assertNotIn(self.box.native["message_id"],str(records))
        self.assertNotIn(self.box.ident,str(self.dm.requests))
        self.assertFalse(any("lookup" in req["data"] for req in self.dm.requests))

    def test_deliberate_read_is_private_and_transient(self):
        self.select()
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.page(0),2000)
        self.assertEqual(self.box.model.call_count,2)
        self.assertEqual(sum(p.endswith("/messages/original") for p in self.box.requests),1)
        self.assertEqual(len(self.dm.delivered),1)
        self.check_private()
        path=self.box.root/"portable"
        self.box.agent.export(path)
        for secret in (self.box.body[:50],self.box.body[-45:],self.box.ident):
            self.assertNotIn(secret,path.read_text())

    def test_learned_abstract_survives_interrupted_delivery_and_ordinary_mail_edit(self):
        self.select()
        topic="Delivery sequence"
        learned="Check the scheduled handoff before making a commitment."
        self.box.model.return_value=(json.dumps(dict(action="answer",text="I checked the schedule.",
            reflection=mail.lesson(topic,learned))),(40,12))
        with patch.object(agent_mail_outbox,"stage",side_effect=RuntimeError("interrupted after inference")):
            with self.assertRaisesRegex(RuntimeError,"interrupted after inference"):
                agent_arrival_mail.idle(Agent(self.box.slot),self.dm.send,mail_tools=True)
        self.assertFalse(self.dm.delivered)
        result=Agent(self.box.slot).reflections(topic)
        self.assertEqual([row["insight"] for row in result],[learned])
        with self.box.agent.store() as db:
            reflection=agent_recall.exact_record(db,"reflection:"+result[0]["id"],self.box.agent)
            self.assertIn(self.box.ident,[link["id"] for link in reflection["links"]])
            self.assertIn("personal_mail",reflection["recalled_provenance"])
        self.check_private()
        # An ordinary provider edit blocks a fresh exact read, not the
        # independent abstract experience already retained by the agent.
        self.box.requests.clear()
        self.box.native["text"]+=" A later ordinary change."
        with self.assertRaises(ValueError):
            self.box.agent.mailbox.open(self.box.ident,purpose=mail.PURPOSE)
        self.assertEqual([row["insight"] for row in Agent(self.box.slot).reflections(topic)],[learned])
        self.assertEqual(sum(p.endswith("/messages/original") for p in self.box.requests),1)
        self.assertEqual(self.box.model.call_count,2)
        self.assertFalse(self.dm.delivered)
        self.check_private()

    def test_next_page_and_paid_replay_do_not_repeat_a_read(self):
        self.select()
        self.assertEqual(self.wake("history",dict(mailbox=self.box.ident,offset=2000)),"ready")
        self.assertEqual(self.page(0),2000)
        self.check_private()
        with patch.object(agent_mail_outbox,"stage",side_effect=RuntimeError("after inference")):
            with self.assertRaisesRegex(RuntimeError,"after inference"):
                self.wake()
        self.assertIsNone(self.page(2000))
        self.assertEqual(sum(p.endswith("/messages/original") for p in self.box.requests),2)
        self.check_private()
        self.box.requests.clear()
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.box.model.call_count,3)
        self.assertFalse(self.box.requests)
        self.assertEqual(len(self.dm.delivered),1)
        self.check_private()

    def test_local_history_does_not_grant_provider_access(self):
        self.box.agent.continuation(dict(self.box.limit,observation_sources=["studio_chat"]))
        self.assertEqual(self.wake("history",dict(query="",cursor="",open=[self.box.ident])),"ready")
        self.assertFalse(self.offered())
        self.assertEqual(self.wake("history",dict(mailbox=self.box.ident,offset=0)),"failed")
        self.assertFalse(self.offered())
        self.assertIn(self.box.ident,self.box.model.call_args.args[1])
        self.assertFalse(self.box.requests)
        self.assertFalse(self.dm.delivered)

    def test_withdrawn_approval_stops_outstanding_read(self):
        self.select()
        self.box.agent.continuation(False)
        self.assertEqual(self.wake(),"held")
        self.box.model.assert_called_once()
        self.assertFalse(self.box.requests)
        self.assertFalse(self.dm.delivered)

    def test_changed_original_is_not_substituted(self):
        self.select()
        self.box.native["text"]+=" The milestone has changed."
        self.assertEqual(self.wake(),"held")
        self.box.model.assert_called_once()
        self.assertFalse(self.dm.delivered)
        self.check_private()

    def test_standing_revoked_after_fetch_stops_before_inference(self):
        self.select()
        read=agent_mailbox.Tools.open
        def revoke(tools,*args,**kwargs):
            page=read(tools,*args,**kwargs)
            self.box.agent.continuation(False)
            return page
        def inbox(packet):
            reply=self.dm.send(packet)
            if "groups_after" not in self.dm.requests[-1]["data"]:
                return reply
            # A deferred DM can leave this wake available for addressed groups.
            data=wire._verify(self.dm.scope[0],b"reply",reply)
            data["result"]=dict(enabled=True,busy=False,messages=[],contacts=[])
            return wire._signed(self.dm.signer,b"reply",data)
        with patch.object(agent_mailbox.Tools,"open",revoke):
            self.assertEqual(self.wake(send=inbox),"held")
        self.box.model.assert_called_once()
        self.assertFalse(self.dm.delivered)
        self.check_private()

    def test_local_reference_stays_offline_until_explicit_open(self):
        self.assertEqual(self.wake("history",dict(query="",cursor="",open=[self.box.ident])),"ready")
        self.select()
        row,=json.loads(self.box.model.call_args.args[1])["local_history"]["items"]
        self.assertEqual(row["id"],self.box.ident)
        self.assertNotIn(self.box.body[:50],str(row))
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.page(0),2000)
        self.assertEqual(sum(p.endswith("/messages/original") for p in self.box.requests),1)
        self.check_private()

    def test_signed_private_text_audience_lost_before_read(self):
        self.select()
        def no_private_text(packet):
            data=wire._verify(self.dm.scope[0],b"reply",self.dm.send(packet))
            data["result"].pop("private_text",None)
            return wire._signed(self.dm.signer,b"reply",data)
        self.assertEqual(self.wake(send=no_private_text),"held")
        self.box.model.assert_called_once()
        self.assertFalse(self.box.requests)
        self.assertFalse(self.dm.delivered)
