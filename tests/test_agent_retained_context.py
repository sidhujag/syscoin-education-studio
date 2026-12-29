"""A private lesson outlives its connection, never its original retained evidence."""
import asyncio
import json
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_call_memory as calls, agent_context, agent_inference, agent_live
from studio import agent_live_sdk, agent_model_pool, agent_models, agent_reflection, client_agentmail
from studio.agent import Agent
from tests import test_agent_mail_one_brain as mail, test_agent_operator_accounts as accounts
from tests import test_agent_model_pool as pool
from tests.anam_local import MEDIA
from tests.borrowed_fixture import setup_fixture


class RetainedContext(TestCase):
    def setUp(self):
        self.box=setup_fixture(self,mail.MailOneBrain())
        self.source=self.box.agent.observations()["items"][0]["id"]
        self.box.consider()
        self.agent=Agent(self.box.agent.path)
        self.enterContext(patch.dict(os.environ,dict(zip(accounts.NAMES,accounts.KEYS)),
            AGENT_MODEL_POOLS=accounts.config(accounts=accounts.NAMES)))
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,key_env=agent_model_pool.reference(pool.LABEL),
                route=accounts.MODEL,private=True,calls=6,input_rate=2,output_rate=4,efforts=["low"],provider_managed=True)
        self.agent.prefer(accounts.MODEL)
        self.enterContext(patch.object(agent_live.Grant,"current",return_value=True))
        self.enterContext(patch.object(agent_live.Grant,"observer_current",return_value=True))
        def visit(shared,native):
            self.assertEqual((shared,native),({},[]))
            return {},set()
        self.visits=self.enterContext(patch.object(agent_live.Grant,"source_snapshot",side_effect=visit))
        self.enterContext(patch.object(agent_models,"complete",side_effect=AssertionError("Unexpected inference")))
        self.enterContext(patch.object(client_agentmail,"_request",side_effect=AssertionError("Unexpected mail request")))

    def grant(self,context):
        cfg=SimpleNamespace(live_route=accounts.MODEL,origin="",voice=True)
        return agent_live.Grant(accounts.KEYS[0],"test-chat","",context,"fixture",self.agent,self.agent,cfg,{},
            _media_json=json.dumps(MEDIA) if context=="private" else "")

    def test_the_same_private_lesson_reaches_work_and_both_call_modes(self):
        self.agent.mailbox.stop()
        self.agent=Agent(self.agent.path)
        self.assertIn(mail.LEARNED,str(self.agent.history("correspondence")))
        with self.agent.store() as db:
            _,allowed=calls.natural_authority(db,self.agent,accounts.MODEL)
            self.assertNotIn("personal_mail",allowed)
            citation=agent_context.private_pin(db,self.agent,allowed,self.source)
            self.assertEqual([key for key,_ in citation.retained],[self.source])
            self.assertFalse(agent_context.families({self.source:citation}))
            records,_,_=agent_reflection._recent(db,accounts.MODEL)
            self.assertIn(mail.LEARNED,str(records))
            self.assertNotIn(self.source,str(records))
        for mode in ("private","meet"):
            with self.subTest(mode=mode):
                grant=self.grant(mode)
                seen=calls.ContextPins()
                ambient=calls.live_context(grant,seen=seen)
                self.assertIn(mail.LEARNED,ambient)
                self.assertNotIn(self.source,seen)
                self.assertNotIn("personal_mail",agent_context.families(seen))
                self.assertFalse(agent_context.shared(seen))
                self.assertTrue(grant.context_access(agent_context.families(seen),pins=seen))
                frame,pins=grant.turn_reminders("Juniper correspondence",set())
                reminders=frame.projection()
                self.assertIn(mail.LEARNED,str(reminders))
                self.assertTrue(grant.context_access(agent_context.families(pins),pins=pins))
                recall=grant.local_recall(json.dumps(dict(query="correspondence",cursor="",open=[])))
                page=grant.recall_current(recall["result"],recall["pins"],{})
                self.assertIn(mail.LEARNED,str(page))
                for secret in (mail.BODY,mail.CONTACT,mail.KEY,"reply_allowed"):
                    self.assertNotIn(secret,str((ambient,reminders,page)))
        with self.assertRaises(ValueError):
            self.agent.mailbox.open(self.source,purpose=mail.PURPOSE)
        self.assertEqual(calls.live_context(self.grant("public")),"")

    def test_a_queued_live_source_cannot_become_a_retained_lookup(self):
        self.check_source_transition(replace=False)

    def test_another_mailbox_cannot_validate_the_original_queued_lookup(self):
        self.check_source_transition(replace=True)

    def check_source_transition(self,*,replace):
        from studio import agent_recall
        grant=self.grant("meet")
        request=json.dumps(dict(query="",cursor="",open=[self.source]))
        offered=grant.local_recall(request)
        with self.agent.store() as db:
            self.assertEqual(offered["pins"],{self.source:agent_recall.record_pin(db,self.source,self.agent)})
        if replace:
            from studio import agent_mailbox
            with patch.object(mail,"INBOX","other@agentmail.to"), patch.object(mail,"KEY_ID","key-other"), \
                 patch.object(mail,"KEY",mail.KEY+"-other"), patch.object(client_agentmail,"_request",side_effect=self.box.provider):
                agent_mailbox.configure(self.agent,"mail",inbox=mail.INBOX,key_id=mail.KEY_ID,address=mail.INBOX,
                    value=mail.KEY,purpose=mail.PURPOSE,confirmed=True,included=True,replace=True)
        else:
            self.agent.mailbox.stop()
        self.assertFalse(grant.recall_current(offered["result"],offered["pins"],{})["items"])
        fresh=grant.local_recall(request)
        self.assertEqual([i["id"] for i in fresh["result"]["items"]],[self.source])
        self.assertNotIn("personal_mail",agent_context.families(fresh["pins"]))

    def test_exact_link_has_the_same_local_lifetime_as_the_note(self):
        self.agent.mailbox.stop()
        lesson,=[row for row in self.agent.reflections() if row["insight"]==mail.LEARNED]
        ids=["reflection:"+lesson["id"],self.source]
        offers=[]
        for mode in ("private","meet"):
            grant=self.grant(mode)
            recall=grant.local_recall(json.dumps(dict(query="",cursor="",open=ids)))
            page=grant.current_recall(recall["result"],recall["pins"],recall["shared"])
            self.assertEqual([item["id"] for item in page["items"]],ids)
            self.assertNotIn(mail.BODY,str(page))
            self.assertNotIn("reply_allowed",str(page))
            self.assertFalse(recall["shared"])
            self.assertTrue(grant.context_access(agent_context.families(recall["pins"])))
            offers.append((grant,recall))
        self.agent.consume_observations([self.source],retain=False)
        for grant,recall in offers:
            page=grant.recall_current(recall["result"],recall["pins"],{})
            self.assertFalse(page["items"])

    def test_retained_lesson_reaches_the_model_without_publication(self):
        self.agent.mailbox.stop()
        async def exercise(mode):
            frames=[]
            async def append(frame):
                self.assertEqual(frame["type"],"session.thinking.append")
                frames.append(frame["content"])
            async def publish(event):
                self.fail("Private memory reached a public audience.")
            live=SimpleNamespace(send=append)
            relay=agent_live_sdk._Relay(self.grant(mode),live,publish,{"local_recall"},"fixture")
            await relay.prime_context()
            await relay._opening_context
            if mode=="private":
                self.assertFalse(frames)
                _,_,admit=live.private_input_context("Juniper correspondence",set())
                text,tools=admit()
                self.assertFalse(tools)
            else:
                text="".join(frames)
            self.assertEqual(text.count(mail.LEARNED),1)
            self.assertNotIn(mail.BODY,text)
        for mode in ("private","meet"):
            with self.subTest(mode=mode):
                asyncio.run(exercise(mode))
        self.visits.assert_called()

    def test_forgetting_the_original_withdraws_the_lesson_from_an_open_call(self):
        grant=self.grant("meet")
        original=calls.ContextPins()
        self.assertIn(mail.LEARNED,calls.live_context(grant,seen=original))
        self.assertIn(self.source,original)
        self.agent.mailbox.stop()
        self.assertFalse(grant.context_access(agent_context.families(original),pins=original))
        seen=calls.ContextPins()
        self.assertIn(mail.LEARNED,calls.live_context(grant,seen=seen))
        learned,=[row["id"] for row in seen.bodies if mail.LEARNED in row.get("text","")]
        self.agent.consume_observations([self.source],retain=False)
        self.assertFalse(grant.context_access(agent_context.families(seen),pins=seen))
        update=calls.live_context(grant,seen=seen)
        self.assertIn(learned,update)
        self.assertEqual(seen[learned],"withdrawn")
        self.assertNotIn(mail.LEARNED,calls.live_context(grant))
        self.assertIn(mail.PRIOR,calls.live_context(grant))
