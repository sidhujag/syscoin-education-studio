import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.swarm import MAX_RESEARCH_CAVEAT, MAX_RESEARCH_FINDING, Swarm


ROOT = Path(__file__).resolve().parents[1]


class ResearchFormatTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        environment = patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER":"api", "OPENAI_API_KEY":"test-placeholder"})
        environment.start()
        self.addCleanup(environment.stop)
        self.swarm = Swarm(Path(directory.name) / "test.sqlite", ROOT / "sources")

    def readiness(self, run_id):
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE tasks SET available_at=0 WHERE run_id=? AND status='queued'", (run_id,))

    def researcher(self, run_id):
        state = self.swarm.snapshot(run_id)
        run = next(item for item in state["runs"] if item["id"] == run_id)
        worker = next(item for item in state["tasks"] if item["run_id"] == run_id and item["role"] == "researcher")
        return run, worker

    def test_full_finding_and_caveat_reach_synthesis(self):
        run_id = self.swarm.create_run("Which evidence supports the AuxPoW threshold?", 1, "openai")
        finding = "The assigned verification reference describes the check and the exact conditions it establishes. " * 11
        caveat = "A separate chain observation is needed to establish independent active-chain inclusion. " * 5
        self.assertGreater(len(finding.strip()), 900)
        self.assertGreater(len(caveat.strip()), 420)

        def request(role, model, context, schema, instructions, **settings):
            response = self.swarm._local({"role":role}, context)
            if role == "researcher":
                self.assertIn(f"finding of at most {MAX_RESEARCH_FINDING} characters", instructions)
                self.assertIn(f"caveat of at most {MAX_RESEARCH_CAVEAT} characters", instructions)
                response.update(finding=finding, caveat=caveat, evidence_id=next(iter(context["evidence_spans"])))
                response.pop("evidence_quote")
            elif role == "synthesis":
                self.assertEqual(context["evidence"][0]["finding"], finding.strip())
                self.assertEqual(context["evidence"][0]["caveat"], caveat.strip())
                self.assertIn("headline 200", instructions)
            return response, (10, 5)

        with patch.object(self.swarm, "_request", side_effect=request) as model:
            for _ in range(3):
                self.assertTrue(self.swarm.tick())
        self.assertEqual([call.args[0] for call in model.call_args_list], ["coordinator", "researcher", "synthesis"])
        run, worker = self.researcher(run_id)
        self.assertEqual((run["model_calls"], run["failed"], worker["status"], worker["attempts"]), (3, 0, "done", 1))
        self.assertEqual((worker["result"]["finding"], worker["result"]["caveat"]), (finding.strip(), caveat.strip()))

    def test_researcher_retries_known_text_fields_and_reuses_tool_receipt(self):
        for field, invalid_value, limit in (("finding", "  ", MAX_RESEARCH_FINDING),
                                            ("caveat", "x" * (MAX_RESEARCH_CAVEAT + 1), MAX_RESEARCH_CAVEAT)):
            with self.subTest(field=field):
                self.swarm = Swarm(self.swarm.db_path.with_name(f"{field}.sqlite"), ROOT / "sources")
                run_id = self.swarm.create_run("How are the two paths through the proof checked?", 1, "openai")
                requests = 0

                def request(role, model, context, schema, instructions, **settings):
                    nonlocal requests
                    response = self.swarm._local({"role":role}, context)
                    if role == "researcher":
                        requests += 1
                        response["evidence_id"] = next(iter(context["evidence_spans"]))
                        response.pop("evidence_quote")
                        self.assertNotIn("text_format_field", context["payload"])
                        if requests == 1:
                            response[field] = invalid_value
                        else:
                            self.assertIn(f"previous response failed the {field} formatting check", instructions)
                            self.assertIn(f"at most {limit} characters", instructions)
                            if field == "caveat":
                                response["caveat"] = ""
                    return response, (10, 5)

                with patch.object(self.swarm, "_request", side_effect=request), \
                        patch.object(self.swarm, "_invoke", wraps=self.swarm._invoke) as tool:
                    self.assertTrue(self.swarm.tick())
                    self.assertTrue(self.swarm.tick())
                    run, worker = self.researcher(run_id)
                    self.assertEqual((run["model_calls"], worker["status"], worker["attempts"]), (2, "queued", 1))
                    self.readiness(run_id)
                    self.assertTrue(self.swarm.tick())
                self.assertEqual(tool.call_count, 1)
                run, worker = self.researcher(run_id)
                self.assertEqual((run["model_calls"], worker["status"], worker["attempts"]), (3, "done", 2))
                self.assertEqual((worker["input_tokens"], worker["output_tokens"]), (20, 10))
                self.assertTrue(worker["result"]["evidence_quote"])

    def test_invalid_evidence_or_citation_never_gets_a_text_repair(self):
        for wrong_field, error in (("evidence_id", "outside its assigned excerpt"),
                                   ("source_ids", "outside its verified scope")):
            with self.subTest(wrong_field=wrong_field):
                run_id = self.swarm.create_run("What is the documented boundary of the proof?", 1, "openai")

                def request(role, model, context, schema, instructions, **settings):
                    response = self.swarm._local({"role":role}, context)
                    if role == "researcher":
                        response.update(finding="", evidence_id=next(iter(context["evidence_spans"])))
                        response.pop("evidence_quote")
                        response[wrong_field] = "unknown-id" if wrong_field == "evidence_id" else ["unknown-source"]
                    return response, (10, 5)

                with patch.object(self.swarm, "_request", side_effect=request) as model:
                    self.assertTrue(self.swarm.tick())
                    self.assertTrue(self.swarm.tick())
                    self.assertFalse(self.swarm.tick())
                self.assertEqual(model.call_count, 2)
                run, worker = self.researcher(run_id)
                self.assertEqual((run["status"], worker["status"], worker["attempts"]), ("failed", "failed", 1))
                self.assertIn(error, worker["error"])
