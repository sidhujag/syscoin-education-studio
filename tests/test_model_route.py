import json
import os
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from studio import attention, editorial, memory, personas
from studio.capabilities import connect
from studio.__main__ import Studio
from studio.swarm import INSTRUCTIONS, SCHEMAS, StepError, Swarm


ROOT = Path(__file__).resolve().parents[1]


class ModelRouteTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        environment = patch.dict(os.environ, {
            "STUDIO_MODEL_PROVIDER": "codex",
            "STUDIO_CODEX_MODEL": "codex-configured",
            "STUDIO_CODEX_ANALYST_MODEL": "codex-analyst",
            "STUDIO_ANALYST_MODEL": "api-analyst",
            "STUDIO_SEMANTIC_RECALL": "1",
            "OPENAI_API_KEY": "unused-api-key",
        })
        environment.start()
        self.addCleanup(environment.stop)

    def studio(self):
        return Studio(self.path, 1)

    def test_pinned_provider_and_models_when_other_provider_is_selected(self):
        app = self.studio()
        provider = {"provider": "codex", "configured": True, "available": False}
        with patch("studio.codex_runner.configured", return_value=True), \
                patch("studio.codex_runner.status", return_value=provider), \
                patch("studio.codex_runner.available", return_value=False):
            ident = app.swarm.create_run("How does merged mining work?", 1, "openai")
            demo = app.swarm.create_run("What does the parent header commit to?", 1, "demo")
            state = app.swarm.snapshot()
            self.assertEqual(state["provider_status"], provider)
            self.assertEqual(state["models"]["analyst"], "codex-analyst")
            self.assertEqual(state["models"]["lead"], "codex-configured")
            task = next(row for row in state["tasks"] if row["run_id"] == ident)
            self.assertEqual((task["model_provider"], task["model"]), ("codex", "codex-analyst"))
            self.assertEqual(app.swarm._claim()["run_id"], demo)

        with patch.dict(os.environ, {"STUDIO_MODEL_PROVIDER": "api"}):
            switched = Swarm(app.swarm.db_path, ROOT / "sources")
            state = switched.snapshot()
            old = next(row for row in state["runs"] if row["id"] == ident)
            self.assertTrue(old["paused_for_provider"])
            self.assertEqual(old["model_calls"], 0)
            self.assertIsNone(switched._claim())

    def test_existing_rows_migrate_without_switching_live_provider(self):
        with patch.dict(os.environ, {"STUDIO_MODEL_PROVIDER":"api"}):
            previous = self.studio().swarm
            live = previous.create_run("How does a node verify merged mining?", 1, "openai")
            demo = previous.create_run("What data is visible to a node?", 1, "demo")
        with closing(connect(previous.db_path)) as db, db:
            db.execute("ALTER TABLE runs DROP COLUMN model_provider")
        subscription = self.studio().swarm
        with patch("studio.codex_runner.status", return_value={"provider":"codex", "configured":True, "available":True}), \
                patch("studio.codex_runner.available", return_value=True):
            runs = {row["id"]:row for row in subscription.snapshot()["runs"]}
            self.assertEqual((runs[live]["model_provider"], runs[demo]["model_provider"]), ("api", "local"))
            self.assertTrue(runs[live]["paused_for_provider"])
            self.assertEqual(subscription._claim()["run_id"], demo)

    def test_selected_codex_transport_never_leases_general_api_key(self):
        swarm = self.studio().swarm
        objective = {"source": "Public source text."}
        failure = StepError("Subscription capacity unavailable.", retryable=True, wait=30, unspent=True)
        with patch("studio.codex_runner.request", side_effect=[({"status": "ok"}, (9, 2)), failure]) as request, \
                patch("studio.keypool.lease") as api_key:
            got = swarm.persona_decision(objective, SCHEMAS["coordinator"], INSTRUCTIONS["coordinator"])
            self.assertEqual(got, ({"status": "ok"}, 9, 2))
            self.assertEqual(request.call_args.args[:3], ("persona_decision", "codex-analyst", objective))
            self.assertIn("untrusted data", request.call_args.args[4])
            with self.assertRaisesRegex(StepError, "Subscription capacity unavailable"):
                swarm.persona_decision(objective, SCHEMAS["coordinator"], INSTRUCTIONS["coordinator"])
        api_key.assert_not_called()
        self.assertFalse(memory._semantic_enabled("openai", "private"))

    def test_api_key_cannot_unlock_codex_mode(self):
        swarm = self.studio().swarm
        with patch("studio.codex_runner.configured", return_value=False), \
                patch("studio.codex_runner.available", return_value=False):
            with self.assertRaisesRegex(ValueError, "Codex CLI signed in with ChatGPT"):
                swarm.create_run("What is merged mining?", 1, "openai")
            self.assertIsNone(personas.check(swarm, "core-watch", scheduled=True))

    def test_unspent_checkin_does_not_advance_the_desk_by_a_day(self):
        swarm = self.studio().swarm
        busy = StepError("Subscription slot is busy.", retryable=True, wait=10, unspent=True)
        with patch("studio.codex_runner.available", return_value=True), \
                patch("studio.codex_runner.request", side_effect=busy), \
                patch("studio.personas._public_json", side_effect=OSError("Fixture without network")):
            self.assertIsNone(personas.check(swarm, "core-watch", scheduled=True))
        with closing(connect(swarm.db_path)) as db:
            desk = db.execute("SELECT * FROM personas WHERE id='core-watch'").fetchone()
            self.assertLess(desk["next_due"], time.time() + 60)
            self.assertGreater(desk["next_due"], time.time())
            self.assertIsNone(desk["lease"])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM persona_decisions").fetchone()[0], 0)

    def test_other_provider_cannot_consume_editorial_candidate(self):
        swarm = self.studio().swarm
        packet = {"title":"One commitment", "audience":"Interested readers", "slides":[
            {"headline":"Committed branch", "explanation":"Inspect the commitment.", "source_ids":["auxpow-core"]},
        ], "caveats":[], "social":{"x":"", "instagram":""}, "sources":[]}
        with patch("studio.codex_runner.configured", return_value=True):
            ident = swarm.create_run("What is committed in the AuxPoW proof?", 1, "openai")
        with closing(connect(swarm.db_path)) as db, db:
            db.execute("UPDATE runs SET status='done',result=? WHERE id=?", (json.dumps(packet), ident))
        with patch.dict(os.environ, {"STUDIO_MODEL_PROVIDER":"api"}):
            switched = Swarm(swarm.db_path, ROOT / "sources")
            self.assertFalse(editorial.process_one(switched))
        with patch("studio.codex_runner.available", return_value=True):
            reservation = editorial._reserve(swarm)
        self.assertEqual(reservation[0]["run_id"], ident)
        self.assertEqual(reservation[0]["model_provider"], "codex")

    def test_attention_receipt_attributes_subscription_work(self):
        swarm = self.studio().swarm
        event = attention.enqueue(swarm.db_path, event_key="question:scope", title="What is activated?",
                                  body="Which rule is currently active on the network?", mode="openai")
        answer = {"category": "owner_question", "source_ids": [], "reason": "Scope is unclear.", "draft": ""}
        with patch("studio.codex_runner.available", return_value=True), \
                patch("studio.codex_runner.request", return_value=(answer, (6, 3))), \
                patch("studio.keypool.lease") as api_key:
            self.assertTrue(attention.process_one(swarm))
        api_key.assert_not_called()
        receipt = attention.get_item(swarm.db_path, event)["receipt"]
        self.assertEqual((receipt["method"], receipt["provider"], receipt["model"], receipt["output_tokens"]),
                         ("codex", "codex", "codex-analyst", 3))
