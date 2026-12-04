from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from studio import attention, editorial, manager, preview_review, triage
from studio.__main__ import Studio
from studio.manager_dispatch import dispatch_owner_commission


class PreviewReviewTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        local = Path(temporary.name)
        self.swarm = Studio(local, 1).swarm
        self.path = self.swarm.db_path
        self.deck = local / "episodes" / "one-proof"
        self.deck.mkdir(parents=True)
        self.deck.joinpath("index.html").write_text("<title>Offline fixture</title>")
        self.deck.joinpath("review.mp4").write_bytes(b"offline-video-fixture")
        root = patch.object(preview_review, "ROOT", local)
        root.start()
        self.addCleanup(root.stop)

    def queue(self, **updates):
        fields = {"preview_path": "/episodes/one-proof/", "profile": "@realSidhuJag", "request_id": "studio:proof-review",
                  "title": "Review the proof explainer", "caption": "Try tracing the same commitment in two verifier views.",
                  "video_path": "/episodes/one-proof/review.mp4"}
        return preview_review.queue_preview(self.swarm, **{**fields, **updates})

    def test_staged_review_is_once_in_inbox_with_unchanged_owner_feedback(self):
        with ThreadPoolExecutor(max_workers=4) as workers:
            records = list(workers.map(lambda _: self.queue(), range(4)))
        record = records[0]
        self.assertTrue(all(item == record for item in records))
        ident = record["attention_id"]
        self.assertTrue(record["unread"])
        self.assertEqual("open", record["inbox_status"])
        self.assertEqual(record, attention.get_item(self.path, ident)["preview_review"])
        self.assertEqual(record, attention.peek(self.path, ident)["preview_review"])
        with patch.object(self.swarm, "persona_decision", side_effect=AssertionError("Reviewed items must stay open")):
            attention.process_one(self.swarm)
        self.assertEqual("open", attention.peek(self.path, ident)["status"])
        attention.act(self.path, ident, "resolve", note="Check this claim against the chosen primary source.")
        updated = self.queue()
        self.assertEqual(ident, updated["attention_id"])
        self.assertEqual("resolved", updated["inbox_status"])
        self.assertFalse(updated["unread"])
        self.assertEqual([updated], preview_review.history(self.path))
        self.assertIn("chosen primary source", attention.get_item(self.path, ident)["actions"][0]["note"])

    def test_actual_slideshow_request_is_queued_for_review_and_replays_once(self):
        prompt = ("can you mimick the last slideshow thing one for syscoin and use my account to post it? "
                  "in Jag profile. let me review it first (https://x.com/fluxxrider/status/2125622238481371372)\n"
                  "is this a good one to do?")
        result = manager.respond(self.swarm, prompt, "test-reviewed-slideshow")
        self.assertIn("for review", result["reply"]["text"])
        self.assertEqual("queued", result["commission"]["status"])
        self.assertEqual(result["commission"]["id"], manager.respond(self.swarm, prompt, "test-reviewed-slideshow")["commission"]["id"])
        with self.swarm._connection() as db:
            rows = db.execute("SELECT * FROM manager_preview_jobs").fetchall()
        self.assertEqual(1, len(rows))
        self.assertTrue(rows[0]["reference"].startswith("https://x.com/fluxxrider/"))
        self.assertIsNone(rows[0]["attention_id"])

    def test_interrupted_intake_replays_without_overwriting_or_inventing_review(self):
        with patch.object(attention, "enqueue", side_effect=RuntimeError("interrupted before creating inbox item")):
            with self.assertRaises(RuntimeError):
                self.queue()
        pending = preview_review.history(self.path)[0]
        self.assertEqual("pending", pending["inbox_status"])
        self.assertIsNone(pending["attention_id"])
        self.assertEqual([], attention.peek(self.path))
        received = self.queue()
        with self.assertRaisesRegex(ValueError, "different preview"):
            self.queue(caption="An edited caption must have a new request.")
        self.assertEqual(received, preview_review.history(self.path)[0])
        self.assertEqual(1, len(attention.peek(self.path)))

    def test_only_real_prepared_local_media_for_the_intended_profile_can_be_reviewed(self):
        options = (
            {"preview_path":"https://example.test/deck"}, {"video_path":"/episodes/one-proof/../video.mp4"},
            {"video_path":"/episodes/one-proof/not-produced.mp4"}, {"profile":"@someone_else"},
            {"caption":"ghp_" + "FixtureFakeTokenAbcdefghijklmnopqrstuvwxyz"},
        )
        for option in options:
            with self.subTest(option=option), self.assertRaises(ValueError):
                self.queue(**option)
        self.assertEqual([], preview_review.history(self.path))
        self.assertEqual([], attention.peek(self.path))

    def test_review_keeps_a_local_owner_commission_video_available(self):
        with patch.object(self.swarm,"model_available",return_value=True), patch.object(self.swarm,"model_configured",return_value=True):
            run_id = dispatch_owner_commission(self.swarm, "core-watch", "Explain the source-backed proof boundary.", 3,
                                               "openai", "manager:proof-preview")
        version = editorial.version_of({})
        now = time.time()
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE runs SET status='done',result='{}' WHERE id=?", (run_id,))
            db.execute("""INSERT INTO editorial_rounds(run_id,version,mode,origin,draft,run_updated,created_at,status,decision)
                          VALUES(?,?,'openai','delivery','{}',?,?,'complete','release')""", (run_id,version,now,now))
        folder = self.path.parent / "renders"
        folder.mkdir()
        folder.joinpath(run_id+".mp4").write_bytes(b"offline-video-fixture")
        self.assertTrue(editorial.can_release(self.path, run_id))
        receipt = self.queue(preview_path=f"/runs/{run_id}/episode/", video_path=f"/runs/{run_id}/video.mp4", run_id=run_id)
        self.assertEqual(run_id, receipt["run_id"])
        self.assertTrue(editorial.can_release(self.path, run_id))
        with triage._connection(self.path) as db:
            self.assertIsNone(db.execute("SELECT run_id FROM owner_attention WHERE id=?", (receipt["attention_id"],)).fetchone()[0])

    def test_render_receipt_automatically_opens_one_owner_review(self):
        result = manager.respond(self.swarm, "Create a Syscoin slideshow and let me review it first.",
                                 "review-render-receipt")
        commission = result["commission"]["id"]
        self.assertFalse(preview_review.process_pending(self.swarm))
        with patch.object(self.swarm,"model_available",return_value=True), patch.object(self.swarm,"model_configured",return_value=True):
            self.assertTrue(manager.process_one(self.swarm))
        with self.swarm._connection(write=True) as db:
            run_id = db.execute("SELECT run_id FROM manager_commissions WHERE id=?", (commission,)).fetchone()[0]
            packet = {"title":"A finished Syscoin presentation", "social":{"x":"Check the original evidence."}}
            encoded = json.dumps(packet)
            db.execute("UPDATE runs SET status='done',result=? WHERE id=?", (encoded, run_id))
            db.execute("""INSERT INTO editorial_rounds(run_id,version,mode,origin,draft,run_updated,created_at,status,decision)
                          VALUES(?,?,'openai','delivery',?,1000,1000,'complete','release')""",
                       (run_id, editorial.version_of(packet), encoded))
            db.execute("INSERT INTO media_jobs(run_id,status,updated_at) VALUES(?,'ready',1000)", (run_id,))
        self.assertFalse(preview_review.process_pending(self.swarm))
        folder = self.path.parent / "renders"
        folder.mkdir()
        folder.joinpath(run_id+".mp4").write_bytes(b"offline-video-fixture")
        self.assertTrue(preview_review.process_pending(self.swarm))
        self.assertFalse(preview_review.process_pending(self.swarm))
        records = manager.state(self.path, include_provider=False)["preview_reviews"]
        self.assertEqual([run_id], [record["run_id"] for record in records])
        self.assertEqual("open", records[0]["inbox_status"])


if __name__ == "__main__":
    unittest.main()
