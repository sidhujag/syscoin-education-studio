import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.swarm import PLAN_TEXT_FIELDS, StepError, Swarm


ROOT = Path(__file__).resolve().parents[1]


class PlanFormatTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        environment = patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER":"api", "OPENAI_API_KEY":"test-placeholder"})
        environment.start()
        self.addCleanup(environment.stop)
        self.path = Path(directory.name) / "test.sqlite"
        self.swarm = Swarm(self.path, ROOT / "sources")

    def make_child(self):
        topic = "What does the AuxPoW proof commit to?"
        parent = self.swarm.create_run(topic, 1, "openai")
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE runs SET status='done' WHERE id=?", (parent,))
        return self.swarm.create_run(topic, 1, "openai", editorial_revision={
            "parent_id":parent, "version":"review-version", "brief":"Separate the proof check and the parent inclusion claim.",
        })

    def make_ready(self, run_id):
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE tasks SET available_at=0 WHERE run_id=? AND status='queued'", (run_id,))

    def test_internal_question_preserves_useful_detail_above_old_limit(self):
        run_id = self.make_child()
        question = ("Which exact verification conditions distinguish a qualifying parent hash from independent proof of "
                    "active-chain inclusion? Assess each condition against the tagged source and explain which facts the reader "
                    "can confirm locally. Include the roles of the child commitment and Merkle branch. Distinguish the scope of the "
                    "target comparison from proof of transactions or finality on a separate chain. Mark open questions as such. Then "
                    "give a concrete test a reader can independently perform from the cited reference and identify its limitations.")
        self.assertGreater(len(question), 500)

        def request(role, model, context, schema, instructions, **settings):
            self.assertEqual(role, "coordinator")
            self.assertIn("editorial_revision", context)
            self.assertIn("lenses[].question 1200", instructions)
            plan = self.swarm._local({"role":role}, context)
            plan["lenses"] = [{**plan["lenses"][0], "question":question}]
            return plan, (11, 8)

        with patch.object(self.swarm, "_request", side_effect=request) as model:
            self.assertTrue(self.swarm.tick())
        self.assertEqual(model.call_count, 1)
        tasks = [task for task in self.swarm.snapshot(run_id)["tasks"] if task["run_id"] == run_id]
        self.assertEqual((tasks[0]["status"], tasks[0]["attempts"]), ("done", 1))
        self.assertEqual(tasks[1]["question"], question)

    def test_correction_survives_restart_and_unspent_reservation(self):
        run_id = self.make_child()
        initial_usage = (12, 9)
        corrected_usage = (14, 7)
        prompts = []

        def request(role, model, context, schema, instructions, **settings):
            prompts.append(instructions)
            self.assertNotIn("plan_format_field", context["payload"])
            self.assertNotIn("text_format_field", context["payload"])
            plan = self.swarm._local({"role":role}, context)
            if len(prompts) == 1:
                plan["lenses"][0]["question"] = "  \n  "
                return plan, initial_usage
            self.assertIn("previous response failed the lenses[].question formatting check", instructions)
            self.assertIn("at most 1200 characters", instructions)
            if len(prompts) == 2:
                raise StepError("Test provider slot unavailable.", retryable=True, unspent=True)
            return plan, corrected_usage

        with patch.object(self.swarm, "_request", side_effect=request):
            self.assertTrue(self.swarm.tick())
        before = next(run for run in self.swarm.snapshot(run_id)["runs"] if run["id"] == run_id)
        self.assertEqual((before["model_calls"], before["input_tokens"], before["output_tokens"]), (1, *initial_usage))

        # Simulate a coordinator retry already queued by the preceding version.
        with self.swarm._connection(write=True) as db:
            db.execute("""UPDATE tasks SET payload=json_remove(json_set(payload,'$.plan_format_field',
                       json_extract(payload,'$.text_format_field')),'$.text_format_field')
                       WHERE run_id=? AND role='coordinator'""", (run_id,))
        self.swarm = Swarm(self.path, ROOT / "sources")
        self.make_ready(run_id)
        with patch.object(self.swarm, "_request", side_effect=request):
            self.assertTrue(self.swarm.tick())
            after_unspent = next(run for run in self.swarm.snapshot(run_id)["runs"] if run["id"] == run_id)
            self.assertEqual(after_unspent["model_calls"], 1)
            self.make_ready(run_id)
            self.assertTrue(self.swarm.tick())
        state = self.swarm.snapshot(run_id)
        run = next(run for run in state["runs"] if run["id"] == run_id)
        coordinator = next(task for task in state["tasks"] if task["run_id"] == run_id and task["role"] == "coordinator")
        self.assertEqual((coordinator["status"], coordinator["attempts"], coordinator["error"]), ("done", 2, None))
        self.assertEqual((run["model_calls"], run["input_tokens"], run["output_tokens"]), (2, 26, 16))

    def test_format_retry_cannot_exceed_attempt_budget(self):
        run_id = self.make_child()
        _, limit = PLAN_TEXT_FIELDS["lenses[].question"]

        def invalid(role, model, context, schema, instructions, **settings):
            plan = self.swarm._local({"role":role}, context)
            plan["lenses"][0]["question"] = "A" * (limit + 1)
            return plan, (10, 5)

        with patch.object(self.swarm, "_request", side_effect=invalid) as model:
            self.assertTrue(self.swarm.tick())
            self.make_ready(run_id)
            self.assertTrue(self.swarm.tick())
            self.assertFalse(self.swarm.tick())
        self.assertEqual(model.call_count, 2)
        failed = next(run for run in self.swarm.snapshot(run_id)["runs"] if run["id"] == run_id)
        self.assertEqual((failed["status"], failed["model_calls"], failed["input_tokens"], failed["output_tokens"]), ("failed", 2, 20, 10))

    def test_format_retry_cannot_exceed_campaign_budget(self):
        run_id = self.make_child()

        def invalid(role, model, context, schema, instructions, **settings):
            plan = self.swarm._local({"role":role}, context)
            plan["lenses"][0]["question"] = ""
            return plan, (10, 5)

        with patch.object(self.swarm, "_request", side_effect=invalid) as model, patch("studio.swarm.MAX_RUN_CALLS", 1):
            self.assertTrue(self.swarm.tick())
            self.make_ready(run_id)
            self.assertFalse(self.swarm.tick())
        self.assertEqual(model.call_count, 1)
        failed = next(run for run in self.swarm.snapshot(run_id)["runs"] if run["id"] == run_id)
        self.assertEqual((failed["status"], failed["model_calls"], failed["error"]), ("failed", 1, "Run reached its model request limit."))

    def test_source_scope_error_stays_a_hard_failure(self):
        run_id = self.make_child()

        def invalid(role, model, context, schema, instructions, **settings):
            plan = self.swarm._local({"role":role}, context)
            plan["lenses"][0]["source_ids"] = ["invented-source"]
            return plan, (10, 5)

        with patch.object(self.swarm, "_request", side_effect=invalid) as model:
            self.assertTrue(self.swarm.tick())
            self.assertFalse(self.swarm.tick())
        self.assertEqual(model.call_count, 1)
        failed = next(run for run in self.swarm.snapshot(run_id)["runs"] if run["id"] == run_id)
        self.assertEqual(failed["status"], "failed")
        self.assertIn("outside its verified scope", failed["error"])
