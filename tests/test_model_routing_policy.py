import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.swarm import StepError, Swarm


ROOT = Path(__file__).resolve().parents[1]


class ModelRoutingPolicyTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "studio.sqlite"

    def test_researchers_suggest_and_coordinator_grants_overrides_or_defers(self):
        environment = {"STUDIO_MODEL_PROVIDER":"codex", "STUDIO_CODEX_WORKER_MODEL":"worker-model",
                       "STUDIO_CODEX_ANALYST_MODEL":"analyst-model", "STUDIO_CODEX_LEAD_MODEL":"lead-model"}
        status = {"provider":"codex", "available":True, "configured":True}
        with patch.dict("os.environ", environment), \
                patch("studio.codex_runner.configured", return_value=True), \
                patch("studio.codex_runner.available", return_value=True), \
                patch("studio.codex_runner.status", return_value=status):
            swarm = Swarm(self.path, ROOT / "sources")
            run_id = swarm.create_run("What can a Syscoin node infer from a mining proof?", 11, "openai")
            calls = []
            followups = [
                ("Resolve whether the verifier commits to Bitcoin inclusion", "lead"),
                ("Find the cited branch and threshold comparison", "analyst"),
                ("Explain the alternative signing roster", "analyst"),
            ]

            def request(role, model, context, schema, instructions, *, output_tokens, timeout, effort):
                calls.append((role, model, effort))
                output = swarm._local({"role":role}, context)
                if role == "coordinator":
                    output["lenses"] = output["lenses"][:2]
                    output["lenses"][1].update(model_tier="analyst", model_reason="Reconcile the mechanism with its stated scope.")
                elif role == "researcher":
                    index = context["payload"]["assignment"] - 1
                    output["followup"] = None
                    if context["delegation"] and index < len(followups):
                        question, tier = followups[index]
                        output["followup"] = {"question":question, "reason":"The first excerpt does not settle this scope question.",
                                              "source_id":"auxpow-core", "tool":"source_lookup", "model_tier":tier,
                                              "model_reason":"The proposed check may require additional reasoning about prerequisites."}
                elif role == "replan":
                    self.assertEqual(context["remaining_slots"], 2)
                    self.assertEqual(len(context["proposals"]), 3)
                    first, second, _ = context["proposals"]
                    output["parent_ids"] = [first["parent_id"], second["parent_id"]]
                    output["model_choices"] = [
                        {"parent_id":first["parent_id"], "model_tier":"lead", "model_reason":"Resolve a consequential chain-inclusion dispute."},
                        {"parent_id":second["parent_id"], "model_tier":"worker", "model_reason":"One quoted comparison settles this question."},
                    ]
                return output, (9, 3)

            with patch.object(swarm, "_request", side_effect=request):
                while swarm.tick():
                    self.assertLessEqual(len(calls), 17)
            state = swarm.snapshot()

        self.assertEqual((state["runs"][0]["status"], state["runs"][0]["model_calls"]), ("done", len(calls)))
        self.assertEqual(state["runs"][0]["id"], run_id)
        research = [task for task in state["tasks"] if task["role"] == "researcher"]
        self.assertEqual(len(research), 11)
        self.assertEqual(tuple(research[0][k] for k in ("model", "model_tier", "model_effort")),
                         ("worker-model", "worker", "low"))
        self.assertEqual(tuple(research[1][k] for k in ("model", "model_tier", "model_effort")),
                         ("analyst-model", "analyst", "medium"))
        granted, overridden = [task for task in research if task["wave"] == 2]
        self.assertEqual((granted["model"], granted["model_tier"], granted["model_effort"]), ("lead-model", "lead", "high"))
        self.assertEqual((overridden["model"], overridden["model_tier"], overridden["model_effort"]), ("worker-model", "worker", "low"))
        self.assertEqual(overridden["model_reason"], "One quoted comparison settles this question.")
        parents = {task["id"]:task for task in research if task["wave"] == 1}
        self.assertEqual(parents[granted["parent_id"]]["result"]["followup"]["model_tier"], "lead")
        self.assertEqual(parents[overridden["parent_id"]]["result"]["followup"]["model_tier"], "analyst")
        self.assertIn(("researcher", "lead-model", "high"), calls)
        self.assertIn(("synthesis", "lead-model", None), calls)
        self.assertIn(("critic", "lead-model", None), calls)
        self.assertNotIn(followups[2][0], [task["question"] for task in research])

    def test_legacy_rows_keep_their_model_and_receive_role_default_metadata(self):
        with patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER":"api", "OPENAI_API_KEY":"test-placeholder",
                                       "STUDIO_ANALYST_MODEL":"previous-analyst"}):
            previous = Swarm(self.path, ROOT / "sources")
            previous.create_run("What is an AuxPoW commitment?", 1, "openai")
        with previous._connection(write=True) as db:
            for column in ("model_tier", "model_reason", "model_effort"):
                db.execute(f"ALTER TABLE tasks DROP COLUMN {column}")

        with patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER":"api", "STUDIO_ANALYST_MODEL":"different-analyst"}):
            upgraded = Swarm(self.path, ROOT / "sources")
            task = upgraded.snapshot()["tasks"][0]
        self.assertEqual((task["model"], task["model_tier"], task["model_effort"]), ("previous-analyst", "analyst", None))
        self.assertEqual(task["model_reason"], "Default for this workflow role.")

    def test_replan_rejects_unbound_choices_and_arbitrary_model_names(self):
        swarm = Swarm(self.path, ROOT / "sources")
        context = {"remaining_slots":1, "proposals":[{"parent_id":"first"}, {"parent_id":"second"}]}
        task = {"role":"replan"}
        base = {"decision":"narrow", "reason":"Only the threshold changes the interpretation.", "parent_ids":["first"]}
        with self.assertRaisesRegex(StepError, "match a selected follow-up"):
            swarm._validate(task, context, {**base, "model_choices":[
                {"parent_id":"second", "model_tier":"lead", "model_reason":"Assess the contested threshold."},
            ]})
        with self.assertRaisesRegex(StepError, "Invalid research model tier"):
            swarm._validate(task, context, {**base, "model_choices":[
                {"parent_id":"first", "model_tier":"outside-provider", "model_reason":"Assess the contested threshold."},
            ]})
        legacy = swarm._validate(task, context, base)
        self.assertEqual(legacy["model_choices"][0]["model_tier"], "worker")
