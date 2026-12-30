"""An ordinary private worker can deliberately follow a mailbox reference."""
import json
from secrets import token_bytes
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,actual_functions

from studio import agent_cloud, agent_inference, agent_iterative, agent_local, agent_mailbox, agent_models
from studio import client_agentmail
from studio.agent import Agent
from tests.agent_fixture import operator_directory
from tests.test_agent_mail_one_brain import CONTACT, INBOX, KEY, KEY_ID, NOW, PURPOSE, ROUTE, lesson


class PrivateMailboxLookup(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(target,side_effect=AssertionError("Stay offline.")))
        self.enterContext(patch.object(agent_local,"now",return_value=NOW))
        self.root=operator_directory(self)
        self.slot=agent_cloud.Fleet(self.root,token_bytes(32)).slot("reader")
        self.agent=Agent.create(self.slot,"Reader")
        self.agent.memory(enabled=True)
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=ROUTE,private=True,calls=12,payer="own")
        self.agent.prefer(ROUTE)
        self.body="First milestone. "+"Cedar " * 340+"Second milestone."
        self.native=dict(inbox_id=INBOX,message_id="original",timestamp=NOW,labels=["received"],
                         subject="Schedule",text=self.body,**{"from":CONTACT})
        self.requests=[]
        self.enterContext(patch.object(client_agentmail,"_request",side_effect=self.provider))
        agent_mailbox.configure(self.agent,"mail",inbox=INBOX,key_id=KEY_ID,address=INBOX,value=KEY,
            purpose=PURPOSE,recipients=[],daily=0,confirmed=True,included=True,history_reviewed=True)
        self.assertEqual(self.agent.mailbox.poll(),"observed")
        item,=self.agent.observations()["items"]
        self.ident=item["id"]
        self.assertNotIn("reply_allowed",item)
        self.agent.consume_observations([self.ident],retain=True)
        self.requests.clear()
        self.limit=dict(route=ROUTE,effort="low",steps=4,budget_micros=0)
        self.agent.continuation(dict(self.limit,observation_sources=["personal_mail"]))
        self.model=self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))

    def provider(self,host,key,path,*,params=None,before_read=None,**kw):
        self.assertEqual((host,key),(client_agentmail.HOST,KEY))
        self.assertFalse(kw)
        if before_read:
            before_read()
        self.requests.append(path)
        if path=="/v0/auth/me":
            return dict(scope_type="inbox",scope_id=INBOX,inbox_id=INBOX,api_key_id=KEY_ID,
                        permissions=list(agent_mailbox._BASE))
        if path.endswith("/messages"):
            return dict(messages=[self.native])
        if path.endswith("/messages/original"):
            return self.native
        self.assertTrue(path.endswith(INBOX.replace("@","%40")))
        return dict(inbox_id=INBOX,email=INBOX,status="active")

    def decide(self,lookup=None):
        return json.dumps(dict(action="reconsider" if lookup else "answer",text=lookup or "Review complete.",
                               next="keep",reflection=lesson("",""))),(40,12)

    def choose(self):
        self.model.return_value=self.decide(dict(mailbox=self.ident,offset=0))
        goal=self.agent.goal("Review the schedule")
        self.assertEqual(self.agent.run(goal=goal,steps=1)["state"],"ready")
        self.assertFalse(self.requests)
        return goal

    def test_private_pages_are_deliberate_and_never_checkpointed(self):
        goal=self.agent.goal("Review the schedule")
        def reason(route,prompt,**kw):
            self.assertEqual(route,ROUTE)
            packet=json.loads(prompt)
            properties=actual_functions(kw)
            self.assertNotIn("mail_reply",properties)
            if self.model.call_count==1:
                self.assertIn("mailbox",str(properties["work_tool"]["properties"]["text"]))
                self.assertIn("local_recall",properties)
                return self.decide(dict(query="Schedule",cursor="",open=[]))
            row,=[r["record"] for r in packet["your_memory"]["reminders"] if r["kind"]=="history"]
            self.assertEqual(row["id"],self.ident)
            self.assertNotIn("reply_allowed",row)
            if self.model.call_count==2:
                self.assertNotIn("milestone",prompt)
                self.assertFalse(self.requests)
                return self.decide(dict(mailbox=row["id"],offset=0))
            self.assertEqual((row["claimed_sender"],row["direction"]),(CONTACT,"incoming"))
            self.assertEqual(row["text"],self.body[row["offset"]:row["offset"]+2000])
            if self.model.call_count==3:
                self.assertEqual((row["offset"],row["next_offset"]),(0,2000))
                return self.decide(dict(mailbox=row["id"],offset=row["next_offset"]))
            self.assertEqual((row["offset"],row["next_offset"]),(2000,None))
            return self.decide()
        self.model.side_effect=reason
        for state in ("ready","ready","ready","completed"):
            self.assertEqual(Agent(self.slot).run(goal=goal,steps=1)["state"],state)
        self.assertEqual(self.model.call_count,4)
        self.assertEqual(sum(p.endswith("/messages/original") for p in self.requests),2)
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"idle")
        with self.agent.store() as db:
            self.assertNotIn("milestone"," ".join(db.iterdump()))
        self.agent.export(self.root/"archive")
        self.assertNotIn("milestone",(self.root/"archive").read_text())

    def test_paid_decision_replays_without_reading_the_provider(self):
        goal=self.choose()
        self.model.return_value=self.decide()
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("interrupted")), self.assertRaises(RuntimeError):
            self.agent.run(goal=goal)
        with self.agent.store() as db:
            offer=agent_iterative.policy(db,goal)["offer"]
            self.assertTrue(offer)
            self.assertNotIn("milestone",offer)
        self.requests.clear()
        self.assertEqual(Agent(self.slot).run(goal=goal)["state"],"completed")
        self.assertEqual(self.model.call_count,2)
        self.assertFalse(self.requests)

    def test_withdrawal_during_read_stops_before_another_model_call(self):
        goal=self.choose()
        read=agent_mailbox.Tools.open
        def withdraw(tools,*args,**kwargs):
            page=read(tools,*args,**kwargs)
            self.agent.consume_observations([self.ident],retain=False)
            return page
        with patch.object(agent_mailbox.Tools,"open",withdraw):
            self.assertEqual(self.agent.run(goal=goal)["state"],"held")
        self.model.assert_called_once()

    def test_changed_remote_body_is_not_a_successful_read(self):
        goal=self.choose()
        self.native["text"]+=" Changed after the preview."
        result=self.agent.run(goal=goal)
        self.assertEqual(result["state"],"held")
        self.assertNotIn("milestone",str(result))
        self.model.assert_called_once()

    def test_narrower_goal_retains_only_offline_history(self):
        goal=self.agent.goal("Check the schedule",loop=self.limit)
        def reason(route,prompt,**kw):
            options=actual_functions(kw)["work_tool"]["properties"]["text"]["anyOf"]
            self.assertFalse(any("mailbox" in option.get("properties",{}) for option in options))
            self.assertIn("local_recall",actual_functions(kw))
            self.assertIn("query",actual_functions(kw)["local_recall"]["properties"])
            return self.decide()
        self.model.side_effect=reason
        self.assertEqual(self.agent.run(goal=goal)["state"],"completed")
        self.assertFalse(self.requests)

    def test_mail_lesson_tracks_source_after_reopening(self):
        goal=self.choose()
        self.model.return_value=(json.dumps(dict(action="answer",text="Schedule reviewed.",next="keep",
            reflection=lesson("Delivery plan","Review the schedule at both checkpoints."))),(40,12))
        self.assertEqual(self.agent.run(goal=goal)["state"],"completed")
        insight,=self.agent.reflections()
        self.assertEqual(insight["topic"],"Delivery plan")
        # A remembered decision can lead back to a generically titled message.
        # The topic isn't in the subject, and only the provider has its wording.
        self.requests.clear()
        restored=Agent(self.slot)
        hit,=restored.history("checkpoints")["personal"]["items"]
        self.assertEqual(hit["recalled_provenance"],["personal_mail"])
        note,=restored.open_observations([hit["id"]])["items"]
        link,=[s["id"] for s in note["links"] if s["id"].startswith("personal_mail:")]
        self.assertEqual(link,self.ident)
        source,=restored.open_observations([link])["items"]
        self.assertEqual(source["title"],"Schedule")
        self.assertNotIn("First milestone",str(source))
        self.assertFalse(self.requests)
        original=restored.mailbox.open(link,purpose=PURPOSE)
        self.assertIn("First milestone",original["text"])
        self.assertEqual(sum(p.endswith("/messages/original") for p in self.requests),1)
        with self.agent.store() as db:
            saved=db.execute("SELECT sources FROM agent_iteration_context WHERE goal=? AND step=1",(goal,)).fetchone()
            self.assertIn(self.ident,json.loads(saved["sources"])["local_records"])
        self.agent.consume_observations([self.ident],retain=False)
        self.assertFalse(self.agent.reflections())

    def test_discard_during_inference_prevents_using_stale_answer(self):
        goal=self.choose()
        def decide(route,prompt,**kw):
            self.assertIn("First milestone",prompt)
            self.agent.consume_observations([self.ident],retain=False)
            return self.decide()
        self.model.side_effect=decide
        self.assertEqual(self.agent.run(goal=goal)["state"],"failed")
        with self.agent.store() as db:
            self.assertNotIn("Review complete."," ".join(db.iterdump()))

    def test_standing_revocation_prevents_using_fetched_message(self):
        goal=self.choose()
        read=agent_mailbox.Tools.open
        def revoke(tools,*args,**kwargs):
            page=read(tools,*args,**kwargs)
            self.agent.continuation(False)
            return page
        with patch.object(agent_mailbox.Tools,"open",revoke):
            self.assertNotEqual(self.agent.run(goal=goal)["state"],"completed")
        self.model.assert_called_once()

    def test_only_exact_deliberate_selection_can_open_provider(self):
        for change in (dict(next="another"),dict(action="answer"),dict(text=dict(mailbox=self.ident,offset=True)),
                       dict(text=dict(mailbox="studio_chat:1",offset=0)),dict(text=dict(mailbox=self.ident,offset=-1))):
            with self.subTest(change=change):
                choice=agent_iterative.Choice({}, {}, {}, 0, 0, "pin",memory_history=True,mailbox=True)
                with self.assertRaises(ValueError):
                    choice.unpack(dict(dict(action="reconsider",next="keep",text=dict(mailbox=self.ident,offset=0)),**change))
        self.model.return_value=self.decide(dict(mailbox=self.ident+"x",offset=0))
        goal=self.agent.goal("Review a missing record")
        self.assertEqual(self.agent.run(goal=goal)["state"],"failed")
        self.assertFalse(self.requests)

    def test_lost_checkpoint_cannot_replay_a_changed_page_fingerprint(self):
        goal=self.choose()
        self.model.return_value=self.decide()
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("interrupted")), self.assertRaises(RuntimeError):
            self.agent.run(goal=goal)
        with self.agent.store(write=True) as db:
            offer=json.loads(agent_iterative.policy(db,goal)["offer"])
            self.assertIn("history_page",offer)
            offer["history_page"]="0"*64
            db.execute("UPDATE agent_goal_loops SET offer=? WHERE goal=?",(json.dumps(offer),goal))
        self.requests.clear()
        self.assertEqual(Agent(self.slot).run(goal=goal)["state"],"held")
        self.assertEqual(self.model.call_count,2)
        self.assertFalse(self.requests)

    def test_no_mail_selector_without_private_memory(self):
        self.agent.memory(enabled=False)
        goal=self.agent.goal("Review the schedule")
        def reason(route,prompt,**kw):
            self.assertNotIn("mailbox",str(actual_functions(kw)))
            self.assertNotIn(self.ident,prompt)
            return json.dumps(dict(action="answer",text="Completed.",next="keep")),(40,12)
        self.model.side_effect=reason
        self.assertEqual(self.agent.run(goal=goal)["state"],"completed")
        self.assertFalse(self.requests)
