"""Real signed owner DM and private call over framed pipes, with both providers simulated."""
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from studio import agent_arrival as wire, agent_live, agent_memory, agent_models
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

    def start(self):
        self.call.start()
        self.assertEqual(self.call.status(),("live","session_7"))
        self.assertEqual(self.call.sdk.create.call_count,1)
        self.assertEqual(self.model.call_count,1)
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
                          "background","background","private"])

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

    def test_prior_correction_hides_the_source_without_disabling_the_call(self):
        first = self.teach()
        self.ask("Use Cherry for the compiler instead.",reply_to=first)
        self.ask("Please discuss compiler testing.")
        self.assertNotIn(LESSON,self.start())
        self.assertEqual(self.requests(),[dict(type="recall",ids=[first])])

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
