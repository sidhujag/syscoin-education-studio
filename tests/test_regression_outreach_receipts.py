"""An interrupted review keeps its draft and accepts one late usage receipt."""

import json
from unittest import TestCase

from studio import outreach
from studio.swarm import StepError
from tests import test_outreach as scripted


class OutreachReceipts(TestCase):
    def setUp(self):
        self.t = scripted.OutreachTests()
        self.addCleanup(self.t.doCleanups)
        self.t.setUp()
        self.key = self.t.submit("x")
        # Seed a validated draft so the review is the only provider request.
        with self.t.swarm._connection(write=True) as db:
            packet = db.execute("SELECT packet FROM outreach_campaigns WHERE id=?",
                                (self.key,)).fetchone()[0]
            piece = outreach._piece("x", scripted.draft("x"), json.loads(packet), 1)
            self.pieces = outreach.pack([piece])
            db.execute("UPDATE outreach_campaigns SET pieces=?,status='checking' WHERE id=?",
                       (self.pieces, self.key))

    def campaign(self):
        with self.t.swarm._connection() as db:
            return db.execute("SELECT * FROM outreach_campaigns WHERE id=?", (self.key,)).fetchone()

    def pending(self):
        with self.t.swarm._connection() as db:
            return [r[0] for r in db.execute(
                "SELECT token FROM outreach_pending_usage WHERE campaign_id=?", (self.key,))]

    def review(self, failure):
        def provider(name, *args, before_send, **kwargs):
            self.assertEqual(name, "outreach_check")
            before_send()
            raise failure

        self.t.swarm._request.side_effect = provider
        self.assertTrue(outreach.process_one(self.t.swarm))
        self.assertFalse(outreach.process_one(self.t.swarm))
        self.assertEqual(self.t.swarm._request.call_count, 1)
        row = self.campaign()
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["pieces"], self.pieces)
        return row

    def test_interrupted_review_accepts_the_same_late_receipt_once(self):
        row = self.review(StepError("Synthetic interruption.", retryable=True))
        self.assertEqual(row["calls"], 1)
        tokens = self.pending()
        self.assertEqual(len(tokens), 1)
        self.assertIn("unknown token usage", row["error"])
        for _ in range(2):
            with self.t.swarm._connection(write=True) as db:
                outreach._settle_usage(db, self.key, tokens[0], (110, 43), False)
            row = self.campaign()
            self.assertEqual((row["calls"], row["input_tokens"], row["output_tokens"]), (1, 110, 43))
            self.assertEqual(row["pieces"], self.pieces)
            self.assertEqual(row["status"], "failed")
            self.assertEqual(self.pending(), [])
        self.assertFalse(outreach.process_one(self.t.swarm))
        self.assertEqual(self.t.swarm._request.call_count, 1)

    def test_completed_timeout_releases_worker_and_reconciles_across_owner_retry(self):
        self.review(TimeoutError())
        token, = self.pending()
        with self.t.swarm._connection() as db:
            self.assertEqual(db.execute("SELECT deadline FROM outreach_pending_usage").fetchone()[0], 0)
        self.assertEqual(self.t.current()["unknown_usage"], 1)
        self.t.update(self.key, "retry")
        self.t.swarm._request.side_effect = self.t.infer
        self.t.settle()
        self.assertEqual(self.t.current()["status"], "review")
        self.assertEqual(self.t.current()["unknown_usage"], 1)
        with self.t.swarm._connection(write=True) as db:
            outreach._settle_usage(db, self.key, token, (15, 7), True)
            outreach._settle_usage(db, self.key, token, (15, 7), False)
        result = self.t.current()
        self.assertEqual((result["calls"], result["input_tokens"], result["output_tokens"]), (2, 125, 50))
        self.assertEqual(result["unknown_usage"], 0)
        self.assertEqual(result["status"], "review")

    def test_receipt_updates_warning_without_resubmitting_failed_review(self):
        self.review(TimeoutError())
        token, = self.pending()
        with self.t.swarm._connection(write=True) as db:
            outreach._settle_usage(db, self.key, token, (5, 4), False)
        state = self.t.current()
        self.assertIn("reconciled", state["error"])
        self.assertEqual((state["unknown_usage"], state["status"]), (0, "failed"))
        self.assertFalse(outreach.process_one(self.t.swarm))

    def test_confirmed_unspent_failure_releases_the_request(self):
        row = self.review(StepError("Synthetic refusal.", unspent=True))
        self.assertEqual((row["calls"], row["input_tokens"], row["output_tokens"]), (0, 0, 0))
        self.assertEqual(self.pending(), [])
        self.assertNotIn("unknown token usage", row["error"])

    def test_reported_zero_usage_is_a_complete_receipt(self):
        row = self.review(StepError("Synthetic interruption.", usage=(0, 0)))
        self.assertEqual((row["calls"], row["input_tokens"], row["output_tokens"]), (1, 0, 0))
        self.assertEqual(self.pending(), [])
        self.assertNotIn("unknown token usage", row["error"])
