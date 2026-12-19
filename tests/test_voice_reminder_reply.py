"""Same-owner private call and a cold signed worker. Both model transports are local fakes."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_cloud, cloud_voice as voice, org_arrival_media
from studio import org_knowledge, org_shared_work, org_spoken
from tests import test_agent_hiring as hiring, test_agent_live_recall as recall
from tests import test_agent_memory_mail as mail, test_independent_voice as calls
from tests.test_live_connection import TICKET


QUESTION = "Check the Juniper compiler."
ANSWER = "Juniper passed both checks."


class Reminder(TestCase):
    def setUp(self):
        r = self.r = recall.Recall()
        self.addCleanup(r.doCleanups)
        r.setUp()
        self.f, self.call = r.f, r.call
        self.source = r.teach()

    def start(self):
        self.assertIn(recall.LESSON,self.r.start())
        self.assertEqual(self.call.wire[-1]["sources"], [self.source])

    def request(self, *, typed=False):
        self.call.clock += 2
        if typed:
            self.question = self.r.ask(QUESTION)
            queued = voice.process(self.call.service,TICKET,{})
            self.assertIn(QUESTION,str(queued["events"]))
        else:
            queued = voice.process(self.call.service,TICKET,dict(lines=[calls.line(QUESTION)],
                tools=[calls.tool("studio_work",request=QUESTION)]))
            self.question = queued["message_id"]
        self.through = queued["through"]

    def work(self, *, queued=False, **options):
        if not queued:
            self.request(**options)
        self.r.model.return_value = mail.offer(ANSWER)
        fleet = agent_cloud.Fleet(self.f.personal,self.f.key)
        with patch.object(hiring,"NOW",self.call.clock):
            self.assertEqual(fleet.tick([hiring.PARENT],peers={hiring.PARENT:self.f.send},
                                       mail_tools=True)[hiring.PARENT],"completed")
        self.assertIn(recall.LESSON,self.r.model.call_args.args[1])
        self.assertEqual(self.r.model.call_count,2)
        with self.f.db() as db:
            self.answer = db.execute("SELECT report FROM org_chat_answers WHERE message=?",
                                     (self.question,)).fetchone()[0]
            self.assertNotIn(ANSWER,str(org_spoken.history(db,"coordinator",self.call.clock)))

    def poll(self):
        page = voice.process(self.call.service,TICKET,dict(through=self.through))
        self.through = page.get("through",self.through)
        self.assertNotIn(recall.LESSON,str(page))
        self.assertNotIn(self.call.secret,str(page))
        return page["events"]

    def arrived(self):
        event, = self.poll()
        self.assertIn(ANSWER,event["content"])
        self.assertNotIn("Magnolia",event["content"])
        self.assertFalse(self.poll())

    def test_typed_during_the_call_receives_the_answer_too(self):
        self.start()
        self.work(typed=True)
        self.arrived()

    def test_spoken_answer_rechecks_exact_sources_once_before_return(self):
        from studio import org_agent_history
        self.start()
        self.work()
        with patch.object(org_agent_history,"anchors",wraps=org_agent_history.anchors) as read:
            self.arrived()
        self.assertEqual(read.call_count,1)

    def test_unacknowledged_startup_context_keeps_answer_private(self):
        self.call.ctx.side_effect = TimeoutError
        self.call.start()
        self.assertEqual(self.r.requests(),[dict(type="recall",ids=[self.source])])
        self.assertNotIn("sources",self.call.wire[-1])
        self.work()
        self.assertFalse(self.poll())

    def test_operator_cannot_extend_the_approved_ids_in_its_receipt(self):
        from studio import cloud_operator_live as gateway
        decode = gateway._decode
        def extra(raw):
            data = decode(raw)
            if data.get("type") == "private" and "sources" in data:
                data["sources"].append(self.source + 400)
            return data
        with patch.object(gateway,"_decode",extra):
            self.start()
        self.work()
        self.assertFalse(self.poll())

    def test_prior_correction_after_signed_worker_delivery(self):
        self.start()
        self.work()
        self.r.ask("Use Cherry for the compiler instead.",reply_to=self.source)
        events = self.poll()
        self.assertIn("Cherry",str(events))
        self.assertNotIn(ANSWER,str(events))

    def test_correction_of_the_new_request_after_worker_delivery(self):
        self.start()
        self.work(typed=True)
        self.r.ask("Check Pine for the compiler instead.",reply_to=self.question)
        events = self.poll()
        self.assertIn("Pine",str(events))
        self.assertNotIn(ANSWER,str(events))

    def test_correction_of_the_worker_answer_before_voice_receipt(self):
        self.start()
        self.work()
        self.r.ask("Correction: the compiler failed, use Pine instead.",reply_to=self.answer)
        events = self.poll()
        self.assertIn("Pine",str(events))
        self.assertNotIn(ANSWER,str(events))

    def test_unrelated_message_does_not_hide_the_answer(self):
        self.start()
        self.work()
        self.r.ask("Where do we meet for lunch?")
        events = self.poll()
        self.assertIn("lunch",str(events))
        self.assertIn(ANSWER,str(events))

    def test_followup_crossing_a_restart_cannot_become_input_to_the_next_call(self):
        from studio import agent_live
        self.start()
        self.request()
        service = self.call.service
        voice.process(service,TICKET,dict(seconds=2))
        voice.end(service,TICKET)
        agent_live.reconcile(self.f.agent,self.f.send)
        ticket = TICKET+"_replacement"
        self.call.sdk.create.return_value.session.id = "session_8"
        with patch.object(recall.voice,"TICKET",ticket):
            self.call.start()
        self.assertEqual(self.call.wire[-1]["sources"],[self.source])
        self.work(queued=True)
        self.assertNotIn(ANSWER,str(voice.process(service,ticket,{})))

    def test_new_private_media_marker_closes_the_receipt(self):
        self.start()
        self.work()
        with self.f.db() as db:
            org_arrival_media.mark(db,self.source)
        self.assertFalse(self.poll())

    def test_same_objective_after_revocation_is_a_new_grant(self):
        self.start()
        self.work()
        with self.f.db() as db:
            for enabled in (False,True):
                org_shared_work.change(db,self.call.clock,"Verify the build",enabled)
        self.assertFalse(self.poll())

    def test_withdrawal_of_the_spoken_request_before_voice_delivery(self):
        self.start()
        self.work()
        with self.f.db() as db:
            note = db.execute("SELECT note FROM org_voice_followups WHERE message=?",(self.question,)).fetchone()[0]
            org_knowledge.withdraw(db,note,now=self.call.clock)
        self.assertFalse(self.poll())

    def exchange(self,action,**fields):
        with patch.object(hiring,"NOW",self.call.clock):
            return agent_arrival.call(self.f.agent,action,fields,self.f.send)["result"]

    def private_answer(self, ids, *, lookup=None):
        msg, = self.exchange("poll")["messages"]
        args = dict(event=msg["id"],source=msg["source"])
        receipt = self.exchange("poll",**args,recall=ids)
        self.assertEqual([r["id"] for r in receipt["items"]],ids)
        if lookup:
            view = self.exchange("poll",**args,lookup=lookup)
            args.update(lookup=lookup,check=view["check"])
        result = self.exchange("deliver",**args,body=ANSWER,recall=ids,recall_check=receipt["check"])
        self.assertEqual(result["state"],"delivered")
        self.assertFalse(self.poll())

    def test_followup_with_a_separate_lookup_stays_in_the_dm(self):
        self.start()
        self.request()
        self.private_answer([self.question,self.source],lookup=dict(action="worklog"))

    def test_one_extra_signed_owner_reference_cannot_expand_startup_affirmation(self):
        other = self.r.ask("Which compiler revision has a release note?")
        msg, = self.exchange("poll")["messages"]
        self.exchange("deliver",event=other,source=msg["source"],body="I will check.")
        self.start()
        self.request()
        self.private_answer([self.question,self.source,other])
