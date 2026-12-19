"""Real signed owner DM and private call over framed pipes, with both providers simulated."""
from contextlib import nullcontext
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from studio import agent_arrival as wire, agent_live, agent_live_sdk, agent_memory, agent_models, cloud_voice
from studio import cloud_operator_live as gateway, org_arrivals, org_shared_work, org_store, organization
from studio.agent_store import digest
from tests import test_agent_hiring as hiring, test_agent_memory_mail as mail, test_live_connection as voice


LESSON = "Check Olivine when comparing compiler traces."


class Recall(TestCase):
    def setUp(self):
        self.call = call = voice.Connection()
        self.addCleanup(call.doCleanups)
        call.setUp()
        self.f = call.f
        self.f.agent.prefer(hiring.pool.MODEL)
        self.model = self.enterContext(patch.object(agent_models,"complete",
            return_value=mail.offer(lesson=LESSON)))

    def ask(self, body, **extra):
        with self.f.db() as db:
            version = org_store.settings(db)["version"]
        return organization.act(self.call.service.swarm,dict(action="message",version=version,
            request_id=uuid4().hex,member_id="coordinator",body=body,**extra),now=self.call.clock)["event_id"]

    def teach(self):
        event = self.ask("The compiler release uses Magnolia.")
        result = self.f.fleet.tick([hiring.PARENT],peers={hiring.PARENT:self.f.send},mail_tools=True)
        self.assertEqual(result[hiring.PARENT],"completed")
        self.assertEqual(self.f.agent.reflections("compiler")[0]["events"],[event])
        return event

    def start(self, *, model_calls=1):
        self.call.start()
        self.assertEqual(self.call.status(),("live","session_7"))
        self.assertEqual(self.call.sdk.create.call_count,1)
        self.assertEqual(self.model.call_count,model_calls)
        for value in (self.call.secret,LESSON):
            self.assertNotIn(value,str(self.call.wire))
            self.assertNotIn(value,str(self.call.sdk.create.call_args))
        if self.call.ctx.await_args:
            return self.call.ctx.await_args.args[0].instructions
        return ""

    def requests(self):
        return [p for p in self.call.wire if p["type"]=="recall" and "ids" in p]

    def test_relevant_owner_reflection_on_a_cold_worker_plus_pinned_note(self):
        event = self.teach()
        self.ask("Please discuss compiler testing.")
        result = self.start()
        self.assertIn(self.call.secret,result)
        self.assertIn(LESSON,result)
        self.assertEqual(self.requests(),[dict(type="recall",ids=[event])])
        self.assertEqual([p["type"] for p in self.call.wire],
                         ["ready","open","dispatch","dispatch","recall","recall",
                          "background","background","background","background","private"])

    def test_answered_current_line_is_itself_an_eligible_source(self):
        self.teach()
        self.assertIn(LESSON,self.start())

    def test_quoted_owner_dm_matches_the_same_rendered_line(self):
        event = self.teach()
        self.ask("Can we discuss compiler testing?",reply_to=event)
        self.assertIn(LESSON,self.start())
        self.assertEqual(self.requests(),[dict(type="recall",ids=[event])])

    def test_other_subject_gets_the_profile_but_no_insight_exchange(self):
        self.teach()
        self.ask("Mountain routes and descriptions.")
        self.assertEqual(self.call.wire,[])
        self.assertNotIn(LESSON,self.start())
        self.assertEqual(self.requests(),[])

    def test_disabled_personal_memory_never_contacts_the_recall_channel(self):
        self.teach()
        self.f.agent.memory(enabled=False)
        self.assertEqual(self.start(),"")
        self.assertEqual(self.requests(),[])

    def test_approved_reflection_without_any_configured_core_still_uses_restricted_channel(self):
        self.f.agent.memory(core=[])
        self.teach()
        self.assertIn(LESSON,self.start())
        channel=self.call.sdk.create.call_args.kwargs["session"]["client"]["data_channel"]
        self.assertNotIn("error",[item["type"] for item in channel["allowed_server_events"]])

    def _ticket(self, question):
        first = self.ask("Daily audit of ticket QX1007 for Oslo.")
        self.model.return_value = mail.offer(topic="Daily audit", lesson=LESSON)
        result = self.f.fleet.tick([hiring.PARENT],peers={hiring.PARENT:self.f.send},mail_tools=True)
        self.assertEqual(result[hiring.PARENT],"completed")
        self.ask(question)
        return first, self.start()

    def test_opening_on_the_same_numbered_subject_keeps_the_matching_lesson(self):
        first, instructions = self._ticket("Please bring up qx1007.")
        self.assertIn(LESSON,instructions)
        self.assertEqual(self.requests(),[dict(type="recall",ids=[first])])

    def test_different_ticket_with_a_repeated_topic_skips_unrelated_private_lesson(self):
        _, instructions = self._ticket("Discuss the daily audit of ticket QX1008.")
        self.assertNotIn(LESSON,instructions)
        self.assertEqual(self.requests(),[])

    def test_shared_version_does_not_merge_private_call_subjects(self):
        for ref, advice in (("#462", "Ask the Oslo team."), ("#463", "Ask the Lima team.")):
            event = self.ask("We use v2 for " + ref)
            self.model.return_value = mail.offer(topic="Support", lesson=advice)
            result = self.f.fleet.tick([hiring.PARENT], peers={hiring.PARENT:self.f.send}, mail_tools=True)
            self.assertEqual(result[hiring.PARENT], "completed")
        self.ask("Discuss v2 for #463.")
        result = self.start(model_calls=2)
        self.assertIn("Ask the Lima team.", result)
        self.assertNotIn("Oslo", result)
        self.assertEqual(self.requests(), [dict(type="recall", ids=[event])])

    def test_call_can_compare_different_numbering_systems_without_a_shared_deadline(self):
        events = []
        for ref, advice in (("XY-458", "Check Lima."), ("#58", "Call Riga."), ("#59", "Ask Rome.")):
            events.append(self.ask(f"Please review {ref} by 5pm."))
            self.model.return_value = mail.offer(topic="Review", lesson=advice)
            result = self.f.fleet.tick([hiring.PARENT], peers={hiring.PARENT:self.f.send}, mail_tools=True)
            self.assertEqual(result[hiring.PARENT], "completed")
        self.ask("Compare #58 and XY-458.")
        result = self.start(model_calls=3)
        self.assertIn("Call Riga.", result)
        self.assertIn("Check Lima.", result)
        self.assertNotIn("Rome", result)
        self.assertCountEqual(self.requests()[0]["ids"], events[:2])

    def test_prior_correction_hides_the_source_without_disabling_the_call(self):
        first = self.teach()
        self.ask("Use Cherry for the compiler instead.",reply_to=first)
        self.ask("Please discuss compiler testing.")
        self.assertNotIn(LESSON,self.start())
        self.assertEqual(self.requests(),[dict(type="recall",ids=[first])])

    def test_live_comparison_withholds_only_the_reassigned_ticket_lesson(self):
        events = []
        for ref, name in (("#472","Morgan"), ("QX-1007","Heidi")):
            events.append(self.ask(f"Ask {name} to handle {ref} by 5pm."))
            self.model.return_value = mail.offer(topic="Audit",lesson=f"{name} handles {ref}.")
            result = self.f.fleet.tick([hiring.PARENT],peers={hiring.PARENT:self.f.send},mail_tools=True)
            self.assertEqual(result[hiring.PARENT],"completed")
        self.ask("Drew will replace Heidi on that assignment.",reply_to=events[1])
        self.ask("Compare QX-1007 and #472.")
        result = self.start(model_calls=2)
        self.assertIn("Morgan handles #472.",result)
        self.assertNotIn("Heidi handles QX-1007.",result)
        self.assertCountEqual(self.requests()[0]["ids"],events)

    def test_new_subject_while_provider_creates_is_rechecked(self):
        self.teach()
        def create(**kwargs):
            self.ask("Mountain routes and descriptions.")
            return self.call.sdk.create.return_value
        self.call.sdk.create.side_effect=create
        self.assertNotIn(LESSON,self.start())
        self.assertEqual(len(self.requests()),1)

    def test_orphaned_owner_scope_does_not_reach_studio(self):
        self.teach()
        with self.f.agent.store(write=True) as db:
            db.execute("UPDATE agent_insights SET scope='personal'")
        self.assertNotIn(LESSON,self.start())
        self.assertEqual(self.requests(),[])

    def test_shared_work_paused_has_no_owner_anchors_but_audio_remains(self):
        self.teach()
        with self.f.db() as db:
            org_shared_work.change(db,self.call.clock,"Verify the build",False)
        self.assertNotIn(LESSON,self.start())
        self.assertEqual(len(self.requests()),1)

    def test_signed_hashes_require_the_original_opening_challenge(self):
        self.teach()
        def replace(data):
            if data["type"]=="recall":
                proof = dict(data["authorization"])
                proof.pop("signature")
                proof["binding"] = digest("another private call")
                with self.f.db() as db:
                    data["authorization"] = wire._signed(org_arrivals._signer(db),gateway.RECALL,proof)
        self.call.change = replace
        self.assertNotIn(LESSON,self.start())
        self.assertEqual(len(self.requests()),1)

    def test_modified_proof_keeps_only_ordinary_startup(self):
        self.teach()
        def change(data):
            if data["type"]=="recall":
                data["authorization"]["signature"] = "0"*128
        self.call.change = change
        result = self.start()
        self.assertNotIn(LESSON,result)
        self.assertIn(self.call.secret,result)

    def test_forgotten_during_round_trip_is_not_recalled(self):
        self.teach()
        key = self.f.agent.reflections()[0]["id"]
        def forget(data):
            if data["type"]=="recall":
                self.assertEqual(self.f.agent.forget_reflection(key),1)
        self.call.change = forget
        self.assertNotIn(LESSON,self.start())
        self.assertFalse(self.f.agent.reflections())

    def test_compaction_during_round_trip_cannot_send_the_old_text(self):
        self.teach()
        def compact(data):
            if data["type"]=="recall":
                with self.f.agent.store(write=True) as db:
                    agent_memory.compact(db, self.call.clock + 2*23*agent_memory.DAY)
        self.call.change = compact
        self.assertNotIn(LESSON,self.start())
        self.assertEqual(self.f.agent.reflections()[0]["stage"],2)

    def test_optional_history_read_failure_keeps_the_audio_answer(self):
        self.teach()
        with patch.object(gateway,"_witness",side_effect=TimeoutError()) as lookup:
            self.assertNotIn(LESSON,self.start())
        lookup.assert_called_once()
        self.assertEqual(len(self.requests()),1)

    def test_lookup_count_and_positive_integer_limits(self):
        self.teach()
        with self.f.db() as db:
            for ids in [[], [True], [1]*2, list(range(1,9)), ["1"], [2**63]]:
                with self.subTest(ids=ids), self.assertRaises(ValueError):
                    gateway._witness(db,self.call.clock,"coordinator",ids)

    def test_meet_has_no_private_selection_even_when_given_owner_text(self):
        self.teach()
        packet = dict(session=dict(input=[dict(role="user",content=[dict(
            text="[Earlier Studio · owner · today] compiler")])]))
        with self.f.agent.store() as db:
            self.assertIsNotNone(agent_memory.settings(db))
            self.assertIsNone(agent_live._plan(db,dict(channel="Meet",content=digest(packet)),
                                               packet,self.call.clock))


class SourceTiming(TestCase):
    """The owner can correct one of the lesson's inputs during the signed handoff."""

    def setUp(self):
        actual = agent_live_sdk._personalize
        self.r = r = Recall()
        self.addCleanup(r.doCleanups)
        r.setUp()
        self.call = r.call
        self.call.ctx.side_effect = actual
        r.f.agent.memory(profile="Review each build before commenting on the results. "*10)
        self.original = r.teach()
        self.sent = []
        self.received = 0
        self.after_first = self.after_ack = lambda: None
        client = SimpleNamespace(live=SimpleNamespace(sideband=SimpleNamespace(connect=lambda **kw:nullcontext(self))))
        self.enterContext(patch("openai.AsyncOpenAI",return_value=nullcontext(client)))
        self.enterContext(patch("openai.DefaultAsyncHttpxClient",return_value=None))

    async def send(self, event):
        self.sent.append(event)
        if len(self.sent)==1:
            self.after_first()

    async def recv(self):
        event = self.sent[self.received]
        self.received += 1
        if self.received==len(self.sent):
            self.after_ack()
        return SimpleNamespace(type="session.thinking.appended",client_event_id=event["event_id"])

    def correct(self):
        self.r.ask("Use Cherry for the compiler instead.",reply_to=self.original)

    def open(self, *, delivered=False, reported=False, saved=False):
        self.r.start()
        self.assertTrue(self.sent)
        text = "".join(item["content"].removeprefix("Private context. Do not quote or forward. ")
                       for item in self.sent)
        if delivered:
            self.assertIn(LESSON,text)
        else:
            self.assertNotIn("Olivine",text)
        self.assertEqual(self.call.wire[-1].get("sources",[]),[self.original] if reported else [])
        with self.r.f.db() as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_voice_reminders'").fetchone():
                row = db.execute("SELECT sources FROM org_voice_reminders").fetchone()
            else:
                row = None
        sources = list(json.loads(row[0])) if row else []
        self.assertEqual(sources,[str(self.original)] if saved else [])
        if not saved:
            pending = cloud_voice.process(self.call.service,voice.TICKET,{})
            self.assertIn("Cherry",str(pending["events"]))

    def test_corrected_immediately_after_initial_proof_keeps_ordinary_profile(self):
        self.call.change = lambda item: self.correct() if item["type"]=="recall" else None
        self.open()
        self.assertIn(self.call.secret,"".join(item["content"] for item in self.sent))

    def test_corrected_after_first_fragment_prevents_sending_later_lesson(self):
        self.after_first = self.correct
        self.open()
        self.assertEqual(len(self.sent),1)

    def test_unrelated_message_preserves_both_lesson_and_receipt(self):
        self.after_first = lambda: self.r.ask("What time is lunch?")
        self.open(delivered=True,reported=True,saved=True)
        self.assertEqual(self.received,len(self.sent))

    def test_correction_during_final_ack_withholds_the_source_receipt(self):
        self.after_ack = self.correct
        self.open(delivered=True)
        self.assertEqual(self.received,len(self.sent))

    def test_correction_between_worker_receipt_and_mark_live_skips_the_write(self):
        mark = cloud_voice.mark_live
        def during(*args,**kw):
            self.correct()
            return mark(*args,**kw)
        with patch.object(cloud_voice,"mark_live",during):
            self.open(delivered=True,reported=True)
