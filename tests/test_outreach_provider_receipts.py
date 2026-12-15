"""Exercise the API response parser with synthetic replies and a disposable Outreach queue."""

from contextlib import nullcontext
from io import BytesIO
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import keypool, outreach
from studio.swarm import StepError
from tests import test_outreach as scripted


def response(result, **fields):
    content = [{"type": "output_text", "text": json.dumps(result)}]
    return json.dumps({"status": "completed", "output": [{"type": "message", "content": content}],
                       **fields}).encode()


class OutreachProviderReceipts(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER": "api"}, clear=True))
        self.t = scripted.OutreachTests()
        self.addCleanup(self.t.doCleanups)
        self.t.setUp()
        self.s = self.t.swarm
        del self.s._request  # Use Swarm._request, replacing only the transport and provider slot.
        self.enterContext(patch.object(keypool, "lease", side_effect=lambda _: nullcontext(Mock(key="fake"))))
        self.send = self.enterContext(patch("urllib.request.build_opener")).return_value.open

    def request(self, name, body):
        self.send.return_value = BytesIO(body)
        return self.s._request(name, "test", {}, {}, "Test", output_tokens=100, timeout=1)

    def test_incomplete_review_receipt_preserves_existing_draft_and_stops(self):
        self.t.submit("x")
        self.send.side_effect = [
            BytesIO(response(scripted.draft("x"), usage={"input_tokens": 20, "output_tokens": 4})),
            BytesIO(response(scripted.CHECK, usage={"input_tokens": 10})),
        ]
        self.assertTrue(outreach.process_one(self.s))
        saved = self.t.current()["pieces"]
        self.assertTrue(outreach.process_one(self.s))
        self.assertFalse(outreach.process_one(self.s))
        row = self.t.current()
        self.assertEqual((row["status"], row["pieces"]), ("failed", saved))
        self.assertIn("unknown token usage", row["error"])
        self.assertEqual((row["calls"], row["input_tokens"], row["output_tokens"]), (2, 20, 4))
        self.assertEqual(self.send.call_count, 2)

    def test_missing_and_malformed_receipts_are_unknown(self):
        bodies = [b"{", response({}), response({}, usage=None), response({}, usage={"output_tokens": 2})]
        for invalid in (None, True, -1, "3", 3.5, 2**63):
            bodies.append(response({}, usage={"input_tokens": invalid, "output_tokens": 0}))
        for body in bodies:
            with self.subTest(body=body):
                with self.assertRaises(StepError) as error:
                    self.request("outreach_draft", body)
                self.assertIsNone(error.exception.usage)
                self.assertFalse(error.exception.unspent)

    def test_refusal_and_invalid_copy_retain_reported_usage(self):
        usage = {"input_tokens": 110, "output_tokens": 43}
        refusal = [{"type": "message", "content": [{"type": "refusal"}]}]
        for body, fatal in [(response({}, usage=usage, output=refusal), True),
                            (response([], usage=usage), False)]:
            with self.assertRaises(StepError) as error:
                self.request("outreach_check", body)
            self.assertEqual(error.exception.usage, (110, 43))
            self.assertEqual(error.exception.fatal, fatal)

    def test_explicit_zero_and_existing_non_outreach_defaults(self):
        zero = {"input_tokens": 0, "output_tokens": 0}
        self.assertEqual(self.request("outreach_draft", response({}, usage=zero)), ({}, (0, 0)))
        self.assertEqual(self.request("coordinator", response({})), ({}, (0, 0)))
