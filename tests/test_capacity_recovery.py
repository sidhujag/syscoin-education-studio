from http.client import IncompleteRead
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from studio import editorial, personas, research_feed, source_registry
from studio.swarm import MAX_ACTIVE_RUNS, MAX_RUN_CALLS, MAX_SOURCES, PERSONA_FIELDS, StepError, Swarm
from tests.test_persona_coordination import FIRST, SECOND, consult, decision, reply
from tests.test_persona_formation import proposal


class StudioFixture(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environment = patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER": "codex"})
        environment.start()
        self.addCleanup(environment.stop)
        self.swarm = Swarm(Path(folder.name) / "studio.sqlite", Path(__file__).resolve().parents[1] / "sources")
        personas.init(self.swarm.db_path)
        editorial.init(self.swarm.db_path)
        self.swarm.model_available = self.swarm.model_configured = lambda: True
        self.swarm.model_status = lambda: {"provider":"codex", "configured":True, "available":True}
        self.swarm.persona_decision = Mock(return_value=(consult(), 5, 3))
        offline = patch.object(personas, "_public_json", side_effect=OSError("offline"))
        offline.start()
        self.addCleanup(offline.stop)

    def fill(self):
        return [self.swarm.create_run(f"Existing campaign {i}", 1, "openai") for i in range(MAX_ACTIVE_RUNS)]

    def free(self, run):
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE runs SET status='closed' WHERE id=?", (run,))

    def query(self, sql):
        with self.swarm._connection() as db:
            return db.execute(sql).fetchone()

    def consult(self):
        message = personas.check(self.swarm, FIRST, "openai")["message_id"]
        self.swarm.persona_decision.reset_mock()
        self.swarm.persona_decision.return_value = (reply(message, "accept", "research"), 13, 7)


class CapacityRecoveryTests(StudioFixture):
    def test_saturated_schedule_preserves_peer_and_avoids_model_call(self):
        self.consult()
        busy = self.fill()
        personas.check_due(self.swarm)
        self.swarm.persona_decision.assert_not_called()
        self.assertEqual(tuple(self.query("SELECT status,lease FROM persona_messages")), ("pending", None))
        self.free(busy[0])
        personas.check_due(self.swarm)
        self.swarm.persona_decision.assert_called_once()
        status, run_id = self.query("SELECT status,run_id FROM persona_messages")
        self.assertEqual(status, "accepted")
        self.assertIsNotNone(run_id)

    def test_occupied_slot_during_decision_preserves_reply_budget_and_records_spent_tokens(self):
        self.consult()
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE persona_messages SET status='deferred',deferred_count=1")
        busy = []

        def decide(*args):
            busy.extend(self.fill())
            return self.swarm.persona_decision.return_value

        self.swarm.persona_decision.side_effect = decide
        before = int(time.time())
        result = personas.check(self.swarm, SECOND, "openai", scheduled=True)
        self.assertEqual(result["action"], "idle")
        self.assertIn("campaign slot", result["reason"])
        saved = self.query("SELECT status,lease,deferred_count,run_id FROM persona_messages")
        self.assertEqual(tuple(saved), ("deferred", None, 1, None))
        self.assertEqual(tuple(self.query("SELECT input_tokens,output_tokens FROM persona_decisions ORDER BY id DESC")), (13, 7))
        desk = self.query("SELECT next_due,lease FROM personas WHERE id='tanenbaum-lab'")
        self.assertIsNone(desk["lease"])
        self.assertTrue(before < desk["next_due"] <= int(time.time()) + 60)
        self.free(busy[0])
        self.swarm.persona_decision.side_effect = None
        personas.check_due(self.swarm)
        self.swarm.persona_decision.assert_called_once()
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE personas SET next_due=0 WHERE id=?", (SECOND,))
        personas.check_due(self.swarm)
        self.assertEqual(tuple(self.query("SELECT status,deferred_count FROM persona_messages")), ("accepted", 1))

    def test_other_peer_failures_are_not_replayed(self):
        self.consult()
        with patch.object(self.swarm, "create_run", side_effect=RuntimeError("Ambiguous receipt")):
            result = personas.check(self.swarm, SECOND, "openai", scheduled=True)
        self.assertEqual(result["action"], "error")
        self.assertEqual(self.query("SELECT status FROM persona_messages")[0], "interrupted")

    def test_new_consultation_during_due_check_gets_one_early_wakeup(self):
        def decide(context, *args):
            if context["desk"]["name"] == "Core Watch":
                return consult(), 2, 1
            self.assertEqual(context["peer_inbox"], [])
            personas.check(self.swarm, FIRST, "openai")
            return decision("idle"), 3, 2

        self.swarm.persona_decision.side_effect = decide
        personas.check(self.swarm, SECOND, "openai", scheduled=True)
        due = self.query("SELECT next_due FROM personas WHERE id='tanenbaum-lab'")[0]
        self.assertTrue(time.time() < due <= time.time() + 60)
        # If the desk then sees the message and opts to leave it alone,
        # the unread item must not keep spending another call every minute.
        self.swarm.persona_decision.side_effect = None
        self.swarm.persona_decision.return_value = (decision("idle"), 3, 2)
        with patch.object(personas.time, "time", return_value=due):
            personas.check(self.swarm, SECOND, "openai", scheduled=True)
        self.assertEqual(self.query("SELECT next_due FROM personas WHERE id='tanenbaum-lab'")[0], due + 36 * 3600)

    def test_handling_one_consultation_keeps_the_other_scheduled(self):
        self.swarm.persona_decision.return_value = (proposal(repo=""), 1, 1)
        third = personas.check(self.swarm, FIRST, "openai")["formed_desk_id"]
        self.swarm.persona_decision.return_value = (consult(), 1, 1)
        personas.check(self.swarm, third, "openai")
        self.consult()
        personas.check(self.swarm, SECOND, "openai", scheduled=True)
        self.assertEqual(self.query("SELECT COUNT(*) FROM persona_messages WHERE status='pending'")[0], 1)
        due = self.query("SELECT next_due FROM personas WHERE id='tanenbaum-lab'")[0]
        self.assertTrue(time.time() < due <= time.time() + 60)

    def revision(self, attempts=0):
        parent = self.swarm.create_run("Revisit the evidence for Syscoin finality", 2, "openai")
        now = time.time()
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE runs SET status='done',result='{}',updated_at=? WHERE id=?", (now, parent))
            db.execute("""INSERT INTO editorial_rounds
                          (run_id,version,mode,origin,draft,run_updated,created_at,status,decision,brief,dispatch_attempts)
                          VALUES (?,?,'openai','delivery','{}',?,?,'complete','revise','Clarify the evidence.',?)""",
                       (parent, editorial.version_of({}), now, now, attempts))

    def test_full_queue_preserves_attempts_then_dispatches_exactly_once(self):
        self.revision()
        busy = self.fill()
        for _ in range(4):
            self.assertFalse(editorial.process_one(self.swarm))
        self.assertEqual(self.query("SELECT dispatch_attempts FROM editorial_rounds")[0], 0)
        self.free(busy[0])
        self.assertTrue(editorial.process_one(self.swarm))
        self.assertFalse(editorial.process_one(self.swarm))
        self.assertEqual(tuple(self.query("SELECT dispatch_attempts,revision_run_id IS NOT NULL FROM editorial_rounds")), (1, 1))
        self.assertEqual(self.query("SELECT COUNT(*) FROM runs WHERE editorial_parent IS NOT NULL")[0], 1)

    def test_capacity_race_refunds_current_attempt_and_keeps_backoff(self):
        self.revision(attempts=2)
        launch = self.swarm.create_run
        busy = []

        def race(*args, **kwargs):
            busy.extend(launch(f"Other campaign {i}", 1, "demo") for i in range(MAX_ACTIVE_RUNS))
            return launch(*args, **kwargs)

        with patch.object(self.swarm, "create_run", side_effect=race):
            self.assertFalse(editorial.process_one(self.swarm))
        attempts, after = self.query("SELECT dispatch_attempts,dispatch_after FROM editorial_rounds")
        self.assertEqual(attempts, 2)
        self.assertGreater(after, time.time())
        self.free(busy[0])
        self.assertFalse(editorial.process_one(self.swarm))
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE editorial_rounds SET dispatch_after=0")
        self.assertTrue(editorial.process_one(self.swarm))
        self.assertEqual(tuple(self.query("SELECT dispatch_attempts,revision_run_id IS NOT NULL FROM editorial_rounds")), (3, 1))

    def test_hold_after_reservation_preserves_the_last_revision_attempt(self):
        self.revision(attempts=2)
        with patch.object(editorial, "_held", return_value=True):
            self.assertFalse(editorial.process_one(self.swarm))
        attempts, after = self.query("SELECT dispatch_attempts,dispatch_after FROM editorial_rounds")
        self.assertEqual(attempts, 2)
        self.assertGreater(after, time.time())
        self.assertFalse(editorial.process_one(self.swarm))
        with patch.object(time, "time", return_value=after+1):
            self.assertTrue(editorial.process_one(self.swarm))
        self.assertEqual(tuple(self.query("SELECT dispatch_attempts,revision_run_id IS NOT NULL FROM editorial_rounds")), (3, 1))

    def test_unknown_error_still_exhausts_final_attempt(self):
        self.revision(attempts=2)
        with patch.object(self.swarm, "create_run", side_effect=ValueError("Invalid draft")):
            self.assertTrue(editorial.process_one(self.swarm))
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE editorial_rounds SET dispatch_after=0")
        self.assertFalse(editorial.process_one(self.swarm))
        self.assertEqual(tuple(self.query("SELECT dispatch_attempts,revision_run_id FROM editorial_rounds")), (3, None))


class DeskResilienceTests(StudioFixture):
    def test_failed_desk_does_not_block_its_neighbor_or_spend_again_immediately(self):
        self.swarm.persona_decision.side_effect = [(None, 4, 1), (decision("idle"), 6, 2)]
        with patch.object(personas, "_public_json", side_effect=IncompleteRead(b"truncated")):
            personas.check_due(self.swarm)
            personas.check_due(self.swarm)
        self.assertEqual(self.swarm.persona_decision.call_count, 2)
        self.assertEqual(tuple(self.query("SELECT action,input_tokens,output_tokens FROM persona_decisions ORDER BY id")),
                         ("error", 4, 1))
        self.assertEqual(self.query("SELECT persona_id FROM persona_decisions WHERE action='idle'")[0], SECOND)
        self.assertEqual(self.query("SELECT COUNT(*) FROM personas WHERE lease IS NOT NULL")[0], 0)

    def test_unexpected_first_desk_exception_does_not_starve_the_batch(self):
        original = personas._profile

        def profile(db, ident, **kwargs):
            if ident == FIRST:
                raise RuntimeError("unreadable desk")
            return original(db, ident, **kwargs)

        self.swarm.persona_decision.return_value = (decision("idle"), 6, 2)
        with patch.object(personas, "_profile", side_effect=profile), self.assertLogs("studio.personas") as logs:
            personas.check_due(self.swarm)
            personas.check_due(self.swarm)
        self.assertEqual(len(logs.output), 1)
        self.assertEqual(self.query("SELECT persona_id FROM persona_decisions")[0], SECOND)
        self.assertGreater(self.query("SELECT next_due FROM personas WHERE id='core-watch'")[0], time.time())

    def test_permanent_failure_and_spent_error_get_receipts(self):
        self.swarm.persona_decision.side_effect = [StepError("setup", unspent=True), StepError("spent", usage=(101, 21))]
        personas.check_due(self.swarm)
        with self.swarm._connection() as db:
            rows = db.execute("SELECT action,input_tokens,output_tokens FROM persona_decisions ORDER BY id")
            self.assertEqual([tuple(row) for row in rows], [("error", 0, 0), ("error", 101, 21)])
        self.assertGreater(self.query("SELECT MIN(next_due) FROM personas")[0], time.time()+600)

    def test_pause_between_check_and_commit_leaves_the_consultation_open(self):
        self.consult()
        launch = self.swarm.create_run

        def pause_then_launch(*args, **kwargs):
            settings = self.query("SELECT mode,hours,voice,beat FROM personas WHERE id='tanenbaum-lab'")
            personas.configure(self.swarm.db_path, SECOND, {**settings, "enabled":False})
            return launch(*args, **kwargs)

        with patch.object(self.swarm, "create_run", side_effect=pause_then_launch):
            result = personas.check(self.swarm, SECOND, "openai", scheduled=True)
        self.assertEqual(result["action"], "idle")
        self.assertEqual(self.query("SELECT COUNT(*) FROM runs")[0], 0)
        self.assertEqual(tuple(self.query("SELECT status,lease FROM persona_messages")), ("pending", None))
        self.assertEqual(tuple(self.query("SELECT input_tokens,output_tokens FROM persona_decisions ORDER BY id DESC")), (13, 7))

    def test_replacement_check_owns_the_only_campaign_and_decision(self):
        research = decision("research"), 4, 2
        with patch.object(time, "time", return_value=time.time()) as clock:
            def replaced(*args):
                clock.return_value += 181
                self.swarm.persona_decision.side_effect = None
                self.swarm.persona_decision.return_value = research
                personas.check(self.swarm, FIRST, "openai", scheduled=True)
                return research

            self.swarm.persona_decision.side_effect = replaced
            with self.assertRaisesRegex(RuntimeError, "lease expired"):
                personas.check(self.swarm, FIRST, "openai", scheduled=True)
        self.assertEqual(tuple(self.query("""SELECT COUNT(*),COUNT(d.run_id) FROM runs r
                                              LEFT JOIN persona_decisions d ON d.run_id=r.id""")), (1, 1))

    def test_interruption_before_commit_rolls_back_the_whole_campaign(self):
        self.consult()
        launch = self.swarm.create_run

        def interrupt(*args, **kwargs):
            record = kwargs["desk_commit"]
            def crash(db, run_id):
                record(db, run_id)
                raise RuntimeError("simulated failure before commit")
            kwargs["desk_commit"] = crash
            return launch(*args, **kwargs)

        with patch.object(self.swarm, "create_run", side_effect=interrupt):
            self.assertEqual(personas.check(self.swarm, SECOND, "openai", scheduled=True)["action"], "error")
        self.assertEqual(self.query("SELECT COUNT(*) FROM runs")[0], 0)
        self.assertEqual(self.query("SELECT COUNT(*) FROM tasks")[0], 0)
        self.assertEqual(self.query("SELECT COUNT(*) FROM persona_decisions WHERE action='research'")[0], 0)
        self.assertEqual(self.query("SELECT status FROM persona_messages")[0], "interrupted")

    def test_long_beat_and_frozen_citation_survive_a_changed_library(self):
        cited = {**self.swarm.catalog["auxpow-core"], "id":"chosen-source", "title":"Cited before the update"}
        research = {**decision("research"), "source_ids":[cited["id"]]}
        self.swarm.persona_decision.return_value = research, 4, 2
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE personas SET beat=? WHERE id=?", ("Long beat " * 75, FIRST))
        with patch.object(self.swarm, "research_sources", return_value={cited["id"]:cited}):
            result = personas.check(self.swarm, FIRST, "openai", scheduled=True)
        self.assertEqual(result["action"], "research")
        persona, catalog = self.query("SELECT persona,catalog FROM runs")
        self.assertLessEqual(len(json.loads(persona)["beat"]), PERSONA_FIELDS["beat"])
        self.assertEqual(self.query("SELECT length(beat) FROM personas WHERE id='core-watch'")[0], 750)
        self.assertEqual(json.loads(catalog)[cited["id"]], cited)

    def test_eligible_peer_survives_a_full_shortlist_of_paused_desks(self):
        paused = [{"id":str(i),"beat":"Mining","enabled":False} for i in range(personas.TEAM_CONTEXT_LIMIT)]
        available = {"id":SECOND,"beat":"Wallet","enabled":True}
        shortlist, peers = personas._team_context([*paused, available], "Mining", [available])
        self.assertIn(available, shortlist)
        self.assertEqual(peers, [{"id":SECOND}])

    def test_recipient_can_accept_a_citation_outside_its_topic_shortlist(self):
        self.consult()
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE personas SET beat='Wallet compatibility' WHERE id=?", (SECOND,))
            for i in range(MAX_SOURCES):
                source_registry.save(db, source_id=f"mobile-{i}", title="Wallet compatibility",
                                     url=f"https://example.org/mobile/{i}", status="example",
                                     summary="Wallet compatibility on mobile.",
                                     excerpt="This example checks mobile wallet compatibility.")
        self.assertNotIn("auxpow-core", self.swarm.research_sources("Wallet compatibility"))
        result = personas.check(self.swarm, SECOND, "openai", scheduled=True)
        self.assertEqual(result["action"], "research")
        self.assertEqual(self.query("SELECT status FROM persona_messages")[0], "accepted")
        self.assertIn("auxpow-core", json.loads(self.query("SELECT catalog FROM runs")[0]))

    def test_source_led_desk_gets_only_fresh_public_leads_once(self):
        research_feed.init(self.swarm.db_path)
        now = int(time.time())
        lead = {"kind":"open","title":"Explain reader verification","at":now-10,
                "url":"https://github.com/syscoin/syscoin/pull/16"}
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE personas SET repo='',beat='Reader outreach' WHERE id=?", (FIRST,))
            db.execute("""UPDATE research_activity SET last_success=?,items=?
                          WHERE repo='syscoin/syscoin' AND route='pulls'""", (now, json.dumps([lead])))
            db.execute("""UPDATE research_activity SET last_success=?,items=?
                          WHERE repo='syscoin/pali-wallet' AND route='pulls'""", (now-3*3600, json.dumps([lead])))
        self.swarm.persona_decision.return_value = decision("idle"), 3, 2
        personas.check(self.swarm, FIRST, "openai", scheduled=True)
        personas.check(self.swarm, FIRST, "openai")
        first, second = [call.args[0]["development_updates"] for call in self.swarm.persona_decision.call_args_list]
        self.assertEqual(first, [{"repo":"syscoin/syscoin","kind":"open","title":lead["title"],"at":now-10}])
        self.assertEqual(second, [])
        self.assertEqual(self.query("SELECT COUNT(*) FROM runs")[0], 0)


class EditorialBudgetTests(StudioFixture):
    def candidate(self, prior_calls):
        self.swarm.models["analyst"] = "original-analyst"
        run_id = self.swarm.create_run("Review a technical explanation", 2, "openai")
        packet = {"slides":[{"headline":"A basis for comparison", "explanation":"Check the parent commitment.",
                            "source_ids":["auxpow-core"]}]}
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE tasks SET status='done' WHERE run_id=?", (run_id,))
            db.execute("UPDATE runs SET status='done',result=?,api_calls=? WHERE id=?",
                       (json.dumps(packet), prior_calls, run_id))
        return run_id

    def test_exhausted_panel_fails_closed_without_new_calls_or_revisions(self):
        self.candidate(MAX_RUN_CALLS)
        self.assertTrue(editorial.process_one(self.swarm))
        self.assertFalse(editorial.process_one(self.swarm))
        self.swarm.persona_decision.assert_not_called()
        self.assertEqual(self.query("SELECT decision FROM editorial_rounds")[0], "discard")
        self.assertEqual(self.query("SELECT api_calls FROM runs")[0], MAX_RUN_CALLS)

    def test_last_slot_is_reserved_once_and_refunded_only_before_send(self):
        self.candidate(MAX_RUN_CALLS-1)
        self.swarm.persona_decision.side_effect = StepError("busy", unspent=True, retryable=True, wait=30)
        self.assertTrue(editorial.process_one(self.swarm))
        self.assertEqual(self.query("SELECT api_calls FROM runs")[0], MAX_RUN_CALLS-1)
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE editorial_votes SET deadline=0")
        job = editorial._reserve(self.swarm)
        self.assertEqual(job[1], "protocol")
        self.assertEqual(self.query("SELECT api_calls FROM runs")[0], MAX_RUN_CALLS)
        self.assertIsNone(editorial._reserve(self.swarm))
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE editorial_votes SET deadline=0")
        self.assertTrue(editorial.process_one(self.swarm))
        self.assertEqual(self.query("SELECT api_calls FROM runs")[0], MAX_RUN_CALLS)
        self.assertEqual(self.query("SELECT decision FROM editorial_rounds")[0], "discard")
        self.swarm.persona_decision.assert_called_once()

    def test_hold_before_provider_refunds_only_the_unsent_panel_claim(self):
        self.candidate(7)
        with patch.object(editorial, "_held", return_value=True):
            self.assertFalse(editorial.process_one(self.swarm))
        self.swarm.persona_decision.assert_not_called()
        self.assertEqual(self.query("SELECT api_calls FROM runs")[0], 7)
        self.assertEqual(tuple(self.query("SELECT status,token FROM editorial_votes")), ("waiting", None))

    def test_permanent_unsent_failure_is_recorded_without_rearming(self):
        self.candidate(7)
        self.swarm.persona_decision.side_effect = StepError("no configuration", unspent=True)
        for _ in range(4):
            self.assertTrue(editorial.process_one(self.swarm))
        self.assertFalse(editorial.process_one(self.swarm))
        self.assertEqual(self.query("SELECT api_calls FROM runs")[0], 7)
        self.assertEqual(self.query("SELECT COUNT(*) FROM editorial_votes WHERE status='done'")[0], 3)
        self.assertEqual(self.query("SELECT decision FROM editorial_rounds")[0], "discard")

    def test_panel_survives_model_change_and_run_totals_include_votes(self):
        self.candidate(4)
        self.swarm.models["analyst"] = "new-analyst"
        del self.swarm.persona_decision

        def vote(name, model, context, schema, instructions, **kwargs):
            if "reviews" in context:
                return {"decision":"release","reason":"Checked.","kept":[],"brief":""}, (12, 4)
            return {"vote":"release","reason":"Checked.","supported":[0],"objections":[]}, (8, 3)

        with patch.object(self.swarm, "_request", side_effect=vote) as request:
            for _ in range(4):
                self.assertTrue(editorial.process_one(self.swarm))
        self.assertEqual([c.args[1] for c in request.call_args_list], ["original-analyst"] * 3)
        run = self.swarm.snapshot()["runs"][0]
        self.assertEqual((run["model_calls"], run["input_tokens"], run["output_tokens"]), (7, 28, 10))
        self.assertEqual(self.query("SELECT COUNT(*) FROM editorial_votes WHERE model='original-analyst'")[0], 3)
