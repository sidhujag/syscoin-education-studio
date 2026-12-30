"""Private calls do not create shared reminder/voice-followup records; typed DM remains explicit."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_history, agent_cloud, cloud_voice as voice, org_spoken
from tests import test_agent_hiring as hiring, test_agent_live_recall as recall
from tests import test_agent_memory_mail as mail, test_independent_voice as calls
from tests.test_live_connection import TICKET

QUESTION="Check the Juniper compiler."
ANSWER="Juniper passed both checks."


class Reminder(TestCase):
    def setUp(self):
        r=self.r=recall.Recall()
        self.addCleanup(r.doCleanups)
        r.setUp()
        self.f,self.call=r.f,r.call
        self.source=r.teach()

    def start(self):
        self.assertNotIn(recall.LESSON,self.r.private_start())
        self.assertNotIn("sources",self.call.wire[-1])
        self.through=None

    def request(self, *, typed=True):
        self.call.clock+=2
        if typed:
            self.question=self.r.ask(QUESTION)
            queued=voice.process(self.call.service,TICKET,{})
            self.assertIn(QUESTION,str(queued["events"]))
            self.through=queued["through"]
        else:
            queued=voice.process(self.call.service,TICKET,dict(lines=[calls.line(QUESTION)],
                tools=[calls.tool("studio_work",request=QUESTION)]))
            self.assertNotIn("message_id",queued)
            self.assertEqual(queued["saved"],0)
            self.assertIn("Keep private follow-ups",str(queued["events"]))
            with self.f.db() as db:
                self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE body=%s",(QUESTION,)).fetchone())
            self.question=None
        return queued

    def work(self, *, queued=False, typed=True):
        if not queued:
            self.request(typed=typed)
        if self.question is None:
            return
        self.r.model.return_value=mail.offer(ANSWER)
        fleet=agent_cloud.Fleet(self.f.personal,self.f.key)
        with patch.object(hiring,"NOW",self.call.clock):
            self.assertEqual(fleet.tick([hiring.PARENT],peers={hiring.PARENT:self.f.send},
                                       mail_tools=True)[hiring.PARENT],"completed")
        self.assertEqual(self.r.model.call_count,2)
        with self.f.db() as db:
            self.answer=db.execute("SELECT report FROM org_chat_answers WHERE message=%s",(self.question,)).fetchone()[0]
            history=org_spoken.history(db,"coordinator",self.call.clock)
            own,=(item for item in history if ANSWER in item["text"])
            self.assertEqual((own["source"],own["role"]),("Studio","assistant"))
            self.assertNotIn(recall.LESSON,str(history))
            self.assertNotIn(self.call.secret,str(history))

    def poll(self):
        page=voice.process(self.call.service,TICKET,dict(through=self.through))
        self.through=page.get("through",self.through)
        self.assertNotIn(recall.LESSON,str(page))
        self.assertNotIn(self.call.secret,str(page))
        return page["events"]

    def assert_private_answer_context(self,events):
        # The current same-actor private model sees its own authored DM once.
        # No speech/output/response creation is triggered by this context.
        self.assertTrue(all(e["type"]=="session.thinking.append" for e in events))
        own,=(e for e in events if ANSWER in e["content"])
        self.assertIn("You wrote",own["content"])
        self.assertFalse(self.poll())

    def test_private_spoken_followup_stays_on_worker_and_does_not_schedule_work(self):
        self.start()
        self.work(typed=False)
        self.r.model.assert_called_once()
        with self.f.db() as db:
            for table in ("org_spoken","org_voice_followups","org_voice_reminders"):
                if db.table_exists(table):
                    self.assertFalse(db.execute(f"SELECT 1 FROM {table}").fetchone(),table)

    def test_typed_message_during_private_call_is_explicit_shared_text(self):
        self.start()
        self.work()
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT body FROM org_events WHERE id=%s",(self.answer,)).fetchone()[0],ANSWER)
        # The answer stays a DM; its text can inform the same private brain.
        self.assert_private_answer_context(self.poll())

    def test_archived_reminder_receipts_stay_unchanged_during_new_signed_call(self):
        from studio import agent_memory, org_agent_history, org_store as store
        with self.f.db() as db:
            org_spoken.install(db)
            now=self.call.clock
            actor="coordinator"
            old=db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,
                revision,deployment,remote,finished) VALUES('archived-reminder',%s,'Studio call','studio',%s,%s,'ended',
                1,'archived','old_provider',%s) RETURNING id""",(actor,now-800,now-500,now-500)).fetchone()[0]
            item,=org_agent_history.sources(db,now,actor,self.source,[self.source])
            self.assertEqual(item["id"],self.source)
            db.execute("""CREATE TABLE org_voice_reminders(call BIGINT PRIMARY KEY REFERENCES org_calls(id),
                through BIGINT NOT NULL,"grant" TEXT NOT NULL,sources TEXT NOT NULL)""")
            db.execute("INSERT INTO org_voice_reminders VALUES(%s,%s,%s,%s)",(old,self.source,"historical-grant",
                       store.compact({str(self.source):agent_history.stamp(item)})))
            db.execute("""CREATE TABLE org_voice_reminder_replies(report BIGINT PRIMARY KEY REFERENCES org_events(id),
                call BIGINT NOT NULL REFERENCES org_voice_reminders(call),message BIGINT NOT NULL REFERENCES org_events(id),
                ids TEXT NOT NULL,earlier TEXT)""")
            report=db.execute("SELECT report FROM org_chat_answers WHERE message=%s",(self.source,)).fetchone()[0]
            db.execute("INSERT INTO org_voice_reminder_replies VALUES(%s,%s,%s,%s,%s)",(report,old,self.source,
                       store.compact([self.source]),None))
            prior=[tuple(row) for row in db.execute("SELECT * FROM org_voice_reminders")]
            replies=[tuple(row) for row in db.execute("SELECT * FROM org_voice_reminder_replies")]
        # Actual signed current owner call and answer use worker-local memory only.
        self.assertNotIn(recall.LESSON,self.r.start())
        self.assertEqual(self.r.requests(),[])
        self.assertNotIn("sources",self.call.wire[-1])
        self.through=None
        self.work()
        self.assert_private_answer_context(self.poll())
        with self.f.db() as db:
            self.assertEqual([tuple(row) for row in db.execute("SELECT * FROM org_voice_reminders")],prior)
            self.assertEqual([tuple(row) for row in db.execute("SELECT * FROM org_voice_reminder_replies")],replies)

    def test_correction_to_the_typed_request_and_authored_reply_are_private_context(self):
        self.start()
        self.work()
        self.r.ask("Check Pine for the compiler instead.",reply_to=self.question)
        events=self.poll()
        self.assertIn("Pine",str(events))
        self.assert_private_answer_context(events)

    def test_correction_to_prior_source_and_authored_reply_are_private_context(self):
        self.start()
        self.work()
        self.r.ask("Use Cherry for the compiler instead.",reply_to=self.source)
        events=self.poll()
        self.assertIn("Cherry",str(events))
        self.assert_private_answer_context(events)

    def test_unrelated_message_retains_authored_answer_as_private_context(self):
        self.start()
        self.work()
        self.r.ask("Where do we meet for lunch?")
        events=self.poll()
        self.assertIn("lunch",str(events))
        self.assert_private_answer_context(events)
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT body FROM org_events WHERE id=%s",(self.answer,)).fetchone()[0],ANSWER)

    def test_new_call_does_not_replay_previous_raw_speech_or_reminder(self):
        from studio import agent_live
        self.start()
        self.request(typed=False)
        service=self.call.service
        voice.process(service,TICKET,dict(seconds=2))
        voice.end(service,TICKET)
        agent_live.reconcile(self.f.agent,self.f.send)
        ticket=TICKET+"_replacement"
        self.call.sdk.create.return_value.session.id="session_8"
        with patch.object(recall.voice,"TICKET",ticket):
            self.call.start()
        self.assertEqual(self.r.requests(),[])
        self.assertNotIn("sources",self.call.wire[-1])
        self.assertNotIn(QUESTION,str(voice.process(service,ticket,{})))

    def exchange(self,action,**fields):
        with patch.object(hiring,"NOW",self.call.clock):
            return agent_arrival.call(self.f.agent,action,fields,self.f.send)["result"]

    def private_answer(self,ids,*,lookup=None):
        msg,=self.exchange("poll")["messages"]
        args=dict(event=msg["id"],source=msg["source"])
        receipt=self.exchange("poll",**args,recall=ids)
        self.assertEqual([r["id"] for r in receipt["items"]],ids)
        if lookup:
            view=self.exchange("poll",**args,lookup=lookup)
            args.update(lookup=lookup,check=view["check"])
        result=self.exchange("deliver",**args,body=ANSWER,recall=ids,recall_check=receipt["check"])
        self.assertEqual(result["state"],"delivered")
        self.assertFalse(self.poll())

    def test_typed_followup_with_separate_lookup_stays_in_dm(self):
        self.start()
        self.request()
        self.private_answer([self.question,self.source],lookup=dict(action="worklog"))

    def test_explicit_extra_signed_owner_reference_does_not_create_new_call_context(self):
        other=self.r.ask("Which compiler revision has a release note?")
        msg,=self.exchange("poll")["messages"]
        self.exchange("deliver",event=other,source=msg["source"],body="I will check.")
        self.start()
        self.request()
        self.private_answer([self.question,self.source,other])
