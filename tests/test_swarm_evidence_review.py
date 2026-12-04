import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.swarm import MAX_EVIDENCE_QUOTE, MAX_REVIEW_CHARS, StepError, Swarm, _evidence_spans


ROOT = Path(__file__).resolve().parents[1]


class EvidenceAndReviewTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        with patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER":"api"}):
            self.swarm = Swarm(Path(directory.name) / "test.sqlite", ROOT / "sources")

    def test_live_shape_resolves_exact_source_and_carries_full_critique(self):
        calls = []
        objection = ("An accepted AuxPoW proof alone cannot establish that a parent entered the Bitcoin active chain. " * 6
                     + "Specify that the independent inclusion claim needs chain evidence.")
        excerpt = self.swarm.catalog["auxpow-validation"]["excerpt"]

        def request(role, model, context, schema, instructions, **settings):
            calls.append(role)
            result = self.swarm._local({"role":role}, context)
            if role == "coordinator":
                result["lenses"] = [{"title":"Merkle branch validation", "question":"What is checked in the coinbase branch?",
                                     "source_ids":["auxpow-validation"], "tool":"source_lookup"}]
            elif role == "researcher":
                self.assertNotIn("excerpt", context["source"])
                self.assertNotIn("evidence_quote", schema["properties"])
                passages = context["evidence_spans"]
                self.assertEqual(schema["properties"]["evidence_id"]["enum"], list(passages))
                result["evidence_id"] = next(ident for ident, passage in passages.items() if "coinbaseTx->GetHash()" in passage)
                result.pop("evidence_quote")
            elif role == "critic" and not context["payload"].get("recheck"):
                result["feedback"] = ["  ", objection]
            elif role == "revision":
                self.assertEqual(context["review"], {"verdict":"revise", "feedback":[objection]})
            return result, (11, 7)

        with patch.dict("os.environ", {"OPENAI_API_KEY":"test-placeholder"}), patch.object(self.swarm, "_request", side_effect=request):
            self.swarm.create_run("What does an AuxPoW coinbase branch prove?", 2, "openai")
            while self.swarm.tick():
                self.assertLessEqual(len(calls), 7)
            state = self.swarm.snapshot()
        run = state["runs"][0]
        self.assertEqual((run["status"], run["model_calls"], run["failed"]), ("done", 7, 0))
        for task in [task for task in state["tasks"] if task["role"] == "researcher"]:
            quote = task["result"]["evidence_quote"]
            self.assertIn("coinbaseTx->GetHash()", quote)
            self.assertIn(quote, excerpt)
            self.assertEqual(task["attempts"], 1)

    def test_unknown_id_and_wrong_source_passage_are_rejected(self):
        excerpt = "An independent check must compare the computed Merkle root."
        quote = "must compare the computed Merkle root"
        context = {"source":{"id":"test-source","excerpt":excerpt}, "tool_receipt":{}, "evidence_spans":_evidence_spans(excerpt)}
        result = {"finding":"A root comparison is required.", "evidence_quote":quote, "caveat":"", "source_ids":["test-source"]}
        task = {"role":"researcher"}
        self.assertEqual(self.swarm._validate(task, context, result)["evidence_quote"], quote)
        with self.assertRaisesRegex(StepError, "outside its assigned excerpt"):
            self.swarm._validate(task, context, {**result, "evidence_id":"p999"})
        with self.assertRaisesRegex(StepError, "outside its assigned excerpt"):
            other_source = {**context, "evidence_spans":{"p1":"A quote from a different frozen source."}}
            self.swarm._validate(task, other_source, {**result, "evidence_id":"p1"})

    def test_short_and_long_sources_are_bounded_and_blank_sources_fail_explicitly(self):
        self.assertEqual(_evidence_spans(" \n12345678 "), {"p1":"12345678"})
        with self.assertRaisesRegex(StepError, "no quotable excerpt"):
            _evidence_spans(" \t\n ")
        unbroken = "α" * (MAX_EVIDENCE_QUOTE + 2)
        pieces = _evidence_spans(unbroken).values()
        self.assertEqual("".join(pieces), unbroken)
        self.assertTrue(all(8 <= len(part) <= MAX_EVIDENCE_QUOTE for part in pieces))

    def test_review_checks_shape_and_total_limit(self):
        critic = {"role":"critic"}
        with self.assertRaisesRegex(StepError, "Invalid review note"):
            self.swarm._validate(critic, {}, {"verdict":"revise", "feedback":[42]})
        with self.assertRaisesRegex(StepError, "Review feedback exceeded"):
            self.swarm._validate(critic, {}, {"verdict":"revise", "feedback":["1" * MAX_REVIEW_CHARS, "2"]})
