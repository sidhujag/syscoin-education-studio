import io
import json
import os
import stat
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError

from studio import triage


RUN_ID = "a" * 32
TITLE = "Private observation from a local review"
EVIDENCE = "Artifact notes.md compares the access check before and after the defensive change."
RESULT = {
    "assessment": "partial",
    "summary": "A locally reported access check changed. The affected deployment set is unknown.",
    "affected_versions": [],
    "evidence_comparison": [{"reference": "notes.md", "finding": "This local artifact records the change."}],
    "mitigations": ["Confirm that supported releases enforce the updated access check."],
    "uncertainties": ["No affected-version evidence was supplied."],
}


class PrivateTriageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "studio.sqlite"
        self.swarm = SimpleNamespace(db_path=self.path)
        self.environment = patch.dict(os.environ, {"STUDIO_DAYBREAK_MODEL": "gpt-6-sol"})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def test_report_is_private_and_holds_only_its_linked_campaign(self):
        self.assertFalse(triage.held(self.path, RUN_ID))
        report_id = triage.flag(self.path, TITLE, EVIDENCE, RUN_ID)
        self.assertEqual(triage.held_runs(self.path), {RUN_ID})
        self.assertTrue(triage.held(self.path, RUN_ID))
        self.assertFalse(triage.held(self.path, "b" * 32))
        redacted = triage.list_items(self.path)
        self.assertEqual(redacted[0]["id"], report_id)
        self.assertEqual(redacted[0]["status"], "queued")
        self.assertTrue(redacted[0]["associated_campaign"])
        self.assertEqual(set(redacted[0]), {"id", "status", "associated_campaign", "created_at", "updated_at"})
        self.assertNotIn(TITLE, json.dumps(redacted))
        self.assertNotIn(EVIDENCE, json.dumps(redacted))
        private = triage.get_item(self.path, str(report_id))
        self.assertEqual(private["evidence"], EVIDENCE)
        self.assertEqual(private["origin"], RUN_ID)
        self.assertFalse(self.path.exists())
        self.assertEqual(stat.S_IMODE(triage._file(self.path).stat().st_mode), 0o600)

    def test_input_rejects_recognized_credentials_and_bad_campaign_ids(self):
        with self.assertRaisesRegex(ValueError, "Remove credential material"):
            triage.flag(self.path, TITLE, "sk-proj-" + "q" * 34)
        with self.assertRaisesRegex(ValueError, "Invalid linked"):
            triage.flag(self.path, TITLE, EVIDENCE, "../../other")
        with self.assertRaisesRegex(ValueError, "report evidence"):
            triage.flag(self.path, TITLE, "a" * (triage.MAX_EVIDENCE_BYTES + 1))
        self.assertEqual(triage.list_items(self.path), [])

    def test_review_does_not_unlock_campaign_and_returns_receipt_only_privately(self):
        report_id = triage.flag(self.path, TITLE, EVIDENCE, RUN_ID)
        with patch("studio.triage._review_with_slot", return_value=(RESULT, {"model": "gpt-6-sol"})) as work:
            self.assertEqual(triage.review(self.swarm, report_id)["status"], "reviewed")
            self.assertEqual(triage.review(self.swarm, report_id)["status"], "reviewed")
        work.assert_called_once_with("gpt-6-sol", TITLE, EVIDENCE)
        self.assertEqual(triage.get_item(self.path, report_id)["receipt"], {"model": "gpt-6-sol"})
        self.assertTrue(triage.held(self.path, RUN_ID))
        self.assertNotIn("receipt", triage.list_items(self.path)[0])

    def test_only_daybreak_lease_is_used_even_when_general_key_exists(self):
        from studio import keypool

        report_id = triage.flag(self.path, TITLE, EVIDENCE, RUN_ID)
        lane_requests = []

        @contextmanager
        def unavailable(group):
            lane_requests.append(group)
            raise keypool.KeyPoolUnavailable("fixture missing")
            yield

        with patch.dict(os.environ, {"OPENAI_API_KEY": "ordinary-fixture-local-key"}):
            with patch("studio.keypool.lease", side_effect=unavailable), patch("studio.triage._request_review") as network:
                summary = triage.review(self.swarm, report_id)
        self.assertEqual(lane_requests, ["daybreak"])
        network.assert_not_called()
        self.assertEqual(summary["status"], "unavailable")
        self.assertNotIn("ordinary", json.dumps(triage.get_item(self.path, report_id)))
        self.assertTrue(triage.held(self.path, RUN_ID))

    def test_http_authorization_failure_is_generic_and_blocks_only_the_slot(self):
        report_id = triage.flag(self.path, TITLE, EVIDENCE)
        blocks = []

        @contextmanager
        def leased(group):
            self.assertEqual(group, "daybreak")
            yield SimpleNamespace(key="dedicated-fixture", block=lambda *, group: blocks.append(group))

        failure = HTTPError(triage.DAYBREAK_URL, 403, "echoed internal value", {}, io.BytesIO(b"provider secret"))
        with patch("studio.keypool.lease", side_effect=leased), patch("studio.triage._request_review", side_effect=failure):
            result = triage.review(self.swarm, report_id)
        private = triage.get_item(self.path, report_id)
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(blocks, [False])
        self.assertIn("denied", private["error"])
        self.assertNotIn("echoed internal value", json.dumps(private))
        self.assertNotIn("provider secret", json.dumps(private))

    def test_payload_is_tool_less_and_uses_documented_daybreak_pair(self):
        body = {
            "status": "completed",
            "model": "gpt-6-sol",
            "access_programs": {"cyber": "daybreak_blue"},
            "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(RESULT)}]}],
            "usage": {"input_tokens": 38, "output_tokens": 51},
        }
        with patch("studio.triage.build_opener") as opener:
            opener.return_value.open.return_value.__enter__.return_value.read.return_value = json.dumps(body).encode()
            answer, receipt = triage._request_review("dedicated-fixture", "gpt-6-sol", TITLE, EVIDENCE)
        request = opener.return_value.open.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(request.full_url, triage.DAYBREAK_URL)
        self.assertEqual(request.headers["Authorization"], "Bearer dedicated-fixture")
        self.assertEqual(payload["access_programs"], {"cyber": "daybreak_blue"})
        self.assertEqual(payload["tools"], [])
        self.assertFalse(payload["store"])
        self.assertEqual(json.loads(payload["input"]), {"title": TITLE, "supplied_evidence": EVIDENCE})
        self.assertEqual(answer, RESULT)
        self.assertTrue(receipt["access_program_confirmed"])
        self.assertEqual(receipt["input_tokens"], 38)
        self.assertNotIn("dedicated-fixture", json.dumps(receipt))

    def test_output_without_supplied_citation_or_with_procedure_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "absent"):
            triage._scope_result({**RESULT, "evidence_comparison": [{"reference": "unprovided.md", "finding": "A claim"}]}, EVIDENCE)
        with self.assertRaisesRegex(ValueError, "Invalid private"):
            triage._scope_result({**RESULT, "mitigations": ["~~~\nunsafe steps\n~~~"]}, EVIDENCE)

    def test_overlapping_review_claim_is_not_dispatched_twice(self):
        report_id = triage.flag(self.path, TITLE, EVIDENCE)
        original, nonce = triage._claim(self.path, report_id)
        self.assertEqual(original["status"], "queued")
        self.assertIsNotNone(nonce)
        with patch("studio.triage._review_with_slot") as work:
            self.assertEqual(triage.review(self.swarm, report_id)["status"], "reviewing")
        work.assert_not_called()


if __name__ == "__main__":
    unittest.main()
