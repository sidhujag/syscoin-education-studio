"""Provider-backed mail reads with the ordinary worker, SQLite and a fake mailbox."""
import json
import os
from unittest import TestCase
from unittest.mock import patch

from studio.agent import Agent
from studio import agent_inference, agent_iterative, agent_recall, agent_store, client_agentmail
from tests import test_agent_mail_one_brain as mail
from tests.borrowed_fixture import setup_fixture
from tests.native_work_fixture import NativeMemoryFixture


class MailLinks(TestCase):
    def setUp(self):
        self.box=setup_fixture(self,mail.MailOneBrain())
        self.agent=self.box.agent
        self.ident=self.agent.observations()["items"][0]["id"]

    def test_reclassified_detail_retires_pending_preview_without_waking_or_reimporting(self):
        def provider(host,key,path,**kwargs):
            message=self.box.provider(host,key,path,**kwargs)
            return dict(message,labels=["received","spam"]) if path.endswith("/messages/native") else message
        mail.agent_local.now.return_value+=121
        with patch.object(client_agentmail,"_request",side_effect=provider):
            self.assertEqual(self.agent.mailbox.poll(),"idle")
        cold=Agent(self.agent.path)
        self.assertEqual(cold.observations()["pending"],0)
        with patch.object(mail.agent_models,"complete",side_effect=AssertionError("No new decision")) as model:
            self.assertIn(cold.run()["state"],("held","help","idle"))
            model.assert_not_called()
        with cold.store() as db:
            self.assertNotIn(mail.BODY,"\n".join(db.iterdump()))
        mail.agent_local.now.return_value+=121
        self.assertEqual(cold.mailbox.poll(),"idle")
        self.assertFalse(cold.observations()["items"])
        self.assertFalse(self.box.sent)

    def test_the_link_survives_consideration_without_a_body_archive(self):
        selector=dict(query="",cursor="",open=[self.ident])
        with self.agent.store() as db:
            before,pin=agent_recall.capture_page(db,self.agent,selector)
        self.assertNotIn(mail.BODY,str(before))
        self.box.consider()
        reopened=Agent(self.agent.path)
        with patch.object(client_agentmail,"_request",side_effect=AssertionError("Offline recall")):
            with reopened.store() as db:
                after=agent_recall.restore_page(db,reopened,selector,pin)
                self.assertNotIn(mail.BODY,"\n".join(db.iterdump()))
            self.assertTrue(before["items"][0]["pending"])
            self.assertEqual(after,dict(before,items=[dict(before["items"][0],pending=False)]))
            self.assertIn(self.ident,str(reopened.history(mail.CONTACT)))
            self.assertIn(mail.LEARNED,str(reopened.reflections()))
        self.assertEqual(reopened.mailbox.open(self.ident,purpose=mail.PURPOSE)["text"],mail.BODY)
        self.assertFalse(self.box.sent)

    def test_no_lookup_of_an_unavailable_reference(self):
        with patch.object(client_agentmail,"_request",side_effect=AssertionError("Unexpected provider read")):
            for ident,purpose in ((self.ident,"different purpose"),("work:1",mail.PURPOSE),
                                  (self.ident+"a",mail.PURPOSE)):
                with self.assertRaises(ValueError):
                    self.agent.mailbox.open(ident,purpose=purpose)
            self.agent.consume_observations([self.ident],retain=False)
            with self.assertRaises(ValueError):
                self.agent.mailbox.open(self.ident,purpose=mail.PURPOSE)

    def test_reclassified_full_page_replays_only_the_original_selection(self):
        selector=dict(query="",cursor="",open=[self.ident,self.agent.remember("Travel.")])
        with self.agent.store() as db:
            page=agent_recall.model_page(db,self.agent,selector)
        free=9000-len(agent_store.encode(page).encode())
        selector["open"][1]=self.agent.remember("Travel."+"."*free)
        with self.agent.store() as db:
            before,pin=agent_recall.capture_page(db,self.agent,selector)
            self.assertEqual(len(agent_store.encode(before).encode()),9000)
        with patch.dict(self.box.native,labels=["received","spam"]):
            self.agent.mailbox.read(purpose=mail.PURPOSE)
        cold=Agent(self.agent.path)
        with cold.store() as db:
            after=agent_recall.restore_page(db,cold,selector,pin)
            self.assertEqual(after,dict(before,items=[dict(before["items"][0],pending=False),before["items"][1]]))
            fresh=agent_recall.model_page(db,cold,selector)
            self.assertLessEqual(len(agent_store.encode(fresh).encode()),9000)

    def test_reclassified_history_keeps_paid_choice_through_dispatch_and_restart(self):
        route="openai:private-history-fixture"
        self.enterContext(patch.dict(os.environ,HISTORY_OFFER_KEY="synthetic-fixture-only"))
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=10,payer="own",
                key_env="HISTORY_OFFER_KEY",budget_micros=100000,input_rate=1000,output_rate=1000,efforts=["low"])
        self.agent.prefer(route)
        self.agent.continuation(dict(route=route,effort="low",steps=2,budget_micros=100000,
                                     observation_sources=["personal_mail"],observation_wake=True))
        goal=self.agent.goal("Review the build.")
        selector=dict(query="",cursor="",open=[self.ident])
        def choose(route,prompt,**kw):
            kw["before_post"]()
            return json.dumps(dict(action="reconsider",text=selector,next="keep",reflection=mail.lesson("",""))),(40,12)
        with patch.object(mail.agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose):
            self.assertEqual(self.agent.run(goal=goal,steps=1)["state"],"ready")
        def answer(route,prompt,**kw):
            item,=[v["record"] for v in json.loads(prompt)["your_memory"]["reminders"] if v.get("kind")=="history"]
            self.assertEqual(item["id"],self.ident)
            with patch.dict(self.box.native,labels=["received","trash"]):
                self.agent.mailbox.read(purpose=mail.PURPOSE)
            kw["before_post"]()
            return json.dumps(dict(action="answer",text="Reviewed.",next="keep",reflection=mail.lesson("",""))),(40,12)
        with patch.object(mail.agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=answer) as model:
            with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("After inference")):
                with self.assertRaisesRegex(RuntimeError,"After inference"):
                    self.agent.run(goal=goal,steps=1)
            result=Agent(self.agent.path).run(goal=goal,steps=1)
            self.assertEqual((result["state"],result["text"]),("completed","Reviewed."))
            model.assert_called_once()
        self.assertFalse(self.box.sent)

    def test_current_permission_and_exact_item_are_required_through_response(self):
        def read(*args,**kwargs):
            result=self.box.provider(*args,**kwargs)
            if args[2].endswith("/messages/native"):
                self.agent.consume_observations([self.ident],retain=False)
            return result
        with patch.object(client_agentmail,"_request",side_effect=read),self.assertRaises(ValueError):
            self.agent.mailbox.open(self.ident,purpose=mail.PURPOSE)
        self.assertFalse(self.box.sent)

    def test_changed_mail_is_unavailable_and_original_can_be_read_again(self):
        self.agent.consume_observations([self.ident])
        self.box.native["text"]+=" changed"
        with self.assertRaises(ValueError):
            self.agent.mailbox.open(self.ident,purpose=mail.PURPOSE)
        self.box.native["text"]=mail.BODY
        self.assertEqual(self.agent.mailbox.open(self.ident,purpose=mail.PURPOSE)["text"],mail.BODY)
        self.agent.mailbox.stop()
        with self.assertRaises(ValueError):
            self.agent.mailbox.open(self.ident,purpose=mail.PURPOSE)


class LongMail(TestCase):
    def test_open_full_message_in_pages_with_no_unrequested_reads(self):
        original="Here are the signed-off sample locations. "+"港辺の記録を読み直す。"*395+"The last marker."
        self.enterContext(patch.object(mail,"BODY",original))
        box=setup_fixture(self,mail.MailOneBrain())
        item,=box.agent.observations()["items"]
        self.assertEqual(item["text"],original[:600])
        ident=item["id"]
        box.agent.consume_observations([ident])
        cold=Agent(box.agent.path)
        pages=[]
        offset=0
        while offset is not None:
            page=cold.mailbox.open(ident,purpose=mail.PURPOSE,offset=offset)
            self.assertEqual(page["offset"],offset)
            self.assertEqual(page["id"],ident)
            self.assertEqual(page["direction"],"incoming")
            self.assertEqual(page["claimed_sender"],mail.CONTACT)
            self.assertNotIn("reply_allowed",page)
            self.assertNotIn("native",str(page))
            self.assertLessEqual(len(page["text"]),2000)
            pages.append(page["text"])
            offset=page["next_offset"]
            self.assertLessEqual(len(pages),3)
        self.assertEqual("".join(pages),original)
        with cold.store() as db:
            archive="\n".join(db.iterdump())
            self.assertNotIn(original[:40],archive)
            self.assertNotIn(original[-40:],archive)
        self.assertFalse(box.sent)
