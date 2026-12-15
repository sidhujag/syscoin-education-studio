from contextlib import closing
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from studio import media, motion
from studio.__main__ import Studio
from studio.capabilities import connect


class MotionTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app = Studio(self.folder, 1)
        self.swarm = self.app.swarm
        self.swarm.model_provider = "api"
        self.swarm._request = Mock()
        self.video = self.folder/"renders"/"trial.mp4"
        self.video.parent.mkdir()
        self.work = self.video.with_suffix(".motion")
        with closing(connect(self.swarm.db_path)) as db, db:
            db.execute("""INSERT INTO runs(id, topic, mode, status, research_count, catalog, models, created_at, updated_at)
                       VALUES ('trial', 'one lock', 'openai', 'done', 1, '{}', ?, 1000, 1000)""",
                       (json.dumps({"lead":"director", "analyst":"checker"}),))
            db.execute("""INSERT INTO editorial_rounds(run_id,version,mode,origin,draft,run_updated,created_at,status,decision)
                          VALUES('trial','test','openai','delivery','{}',1000,1000,'complete','release')""")
            db.execute("INSERT INTO media_jobs(run_id,status,updated_at,motion_sha256) VALUES('trial','waiting',0,'')")
        self.enterContext(patch.object(motion.editorial, "can_release", return_value=True))
        self.enterContext(patch.object(motion, "_decode", self.decode))
        self.choice = (dict(direction="route",reason="The two nodes stay legible."), (4,3))
        self.good = (dict(sample=1, observed="Both nodes", expected="Both nodes", verdict="pass"), (5,2))
        self.end = (dict(sample=65, observed="Final node", expected="Final node", verdict="pass"), (7,2))

    def decode(self, ffmpeg, candidate, folder, frames, env):
        self.assertEqual(candidate.read_bytes(), b"encoded")
        sheets = [folder/f"{i}.jpg" for i in range(5)]
        for i, sheet in enumerate(sheets):
            sheet.write_bytes(bytes([i]))
        return sheets

    def render(self, path, flags):
        if path.exists():
            return
        if "--board" in flags:
            path.write_text(json.dumps(dict(fps=24,frames=792,directions=motion.DIRECTIONS,
                                            shots=[dict(start=0,end=33,goal="Show the nodes")])))
            for direction in motion.DIRECTIONS:
                for i in range(3):
                    (path.parent/f"{direction}-{i}.jpg").write_bytes(direction.encode())
        else:
            self.assertEqual(flags, ["--direction","route"])
            self.assertEqual(self.swarm._request.call_count, 1)
            path.write_bytes(b"encoded")

    def produce(self):
        motion.produce(self.swarm, "trial", self.video, [], self.render, "ffmpeg", {})

    def test_preflight_and_decoded_samples_including_partial_sheet(self):
        self.swarm._request.side_effect = [self.choice,self.good,self.end]
        self.produce()
        first, middle, last = self.swarm._request.call_args_list
        self.assertEqual(first.args[1], "director")
        self.assertEqual(len(first.kwargs["images"]), 9)
        self.assertEqual(middle.args[1], "checker")
        self.assertEqual(middle.kwargs["images"], [bytes([i]) for i in range(4)])
        self.assertEqual(last.kwargs["images"], [bytes([4])])
        self.assertEqual(last.args[2]["last_sample"], 65)
        self.assertTrue(motion.reviewed(self.video))
        self.video.write_bytes(b"changed")
        self.assertFalse(motion.reviewed(self.video))
        with self.assertRaises(motion.Hold):
            self.produce()

    def test_late_failure_stays_private(self):
        self.swarm._request.side_effect = [self.choice,self.good,
            (dict(sample=65, observed="Text clipped",expected="Final node",verdict="revise"), (1,2))]
        with self.assertRaisesRegex(motion.Hold,"32.5s. Text clipped"):
            self.produce()
        self.assertFalse(self.video.exists())
        self.assertFalse(json.loads((self.work/"review.json").read_text())["passed"])

    def test_stale_sample_is_rejected(self):
        self.swarm._request.side_effect = [self.choice,self.good,self.good]
        with self.assertRaisesRegex(motion.Hold,"valid sample"):
            self.produce()
        self.assertFalse(self.video.exists())

    def test_unspent_calls_resume_after_last_checked_sheet(self):
        self.swarm._request.side_effect = [self.choice,self.good,
            motion.StepError("busy",unspent=True,retryable=True), self.end]
        with self.assertRaises(motion.StepError):
            self.produce()
        self.assertFalse(self.video.exists())
        self.produce()
        self.assertTrue(motion.reviewed(self.video))
        with closing(connect(self.swarm.db_path)) as db:
            self.assertEqual(db.execute("SELECT api_calls FROM runs").fetchone()[0], 3)

    def test_provider_change_does_not_spend_or_render(self):
        self.swarm.model_provider = "codex"
        with self.assertRaisesRegex(motion.Hold,"original provider"):
            self.produce()
        self.swarm._request.assert_not_called()
        self.assertFalse((self.work/"candidate.mp4").exists())

    def test_missing_binaries_wait_without_charging_or_playback(self):
        self.video.write_bytes(b"leftover")
        with patch.object(media, "binaries", return_value=None):
            with closing(connect(self.swarm.db_path)) as db, db:
                db.execute("DELETE FROM media_jobs")
            self.assertFalse(media.process_one(self.app, 1234))
        self.swarm._request.assert_not_called()
        self.assertEqual(media.receipts(self.swarm.db_path)["trial"]["status"], "waiting")
        self.assertFalse(media.available(self.swarm.db_path, "trial", self.video))

    def test_legacy_availability_survives_migration(self):
        self.video.write_bytes(b"legacy")
        with closing(connect(self.swarm.db_path)) as db, db:
            db.execute("UPDATE media_jobs SET status='ready', motion_sha256=NULL")
        self.assertTrue(media.available(self.swarm.db_path, "trial", self.video))

    def run_worker(self):
        def tool(args, **kwargs):
            self.render(Path(args[3]), args[4:])
        with patch.object(media, "binaries", return_value=("node","chrome","ffmpeg")), \
                patch.object(media.subprocess, "run", side_effect=tool):
            self.assertTrue(media.process_one(self.app, 1234))
        return media.receipts(self.swarm.db_path)["trial"]

    def test_unsupported_vision_provider_cannot_release_candidate(self):
        self.swarm._request.side_effect = [self.choice,motion.StepError("Vision unsupported",usage=(5,1))]
        job = self.run_worker()
        self.assertEqual(job["status"], "failed")
        self.assertEqual((job["input_tokens"],job["output_tokens"]), (9,4))
        self.assertTrue((self.work/"candidate.mp4").exists())
        self.assertFalse(self.video.exists())
        self.assertFalse(media.available(self.swarm.db_path,"trial",self.video))

    def test_worker_retries_only_the_unfinished_sheet_after_a_provider_wait(self):
        with self.swarm._connection(write=True) as db:
            db.execute("DELETE FROM media_jobs")
        busy = motion.StepError("Provider temporarily unavailable", retryable=True, wait=90)
        self.swarm._request.side_effect = [self.choice, self.good, busy, self.end]
        with patch.object(media.time, "time", return_value=10000) as clock:
            job = self.run_worker()
            self.assertEqual((job["status"], job["updated_at"], job["attempts"]), ("waiting", 10090, 1))
            self.assertFalse(self.video.exists())
            clock.return_value = 10089
            with patch.object(media, "binaries", return_value=("node", "chrome", "ffmpeg")):
                self.assertFalse(media.process_one(self.app, 1234))
            self.assertEqual(self.swarm._request.call_count, 3)
            clock.return_value += 1
            job = self.run_worker()
        self.assertEqual((job["status"], job["attempts"]), ("ready", 2))
        self.assertTrue(media.available(self.swarm.db_path, "trial", self.video))
        self.assertEqual(self.swarm._request.call_count, 4)
        self.assertEqual(self.swarm._request.call_args.args[2]["last_sample"], 65)
        with self.swarm._connection() as db:
            self.assertEqual(db.execute("SELECT api_calls FROM runs").fetchone()[0], 4)

    def test_worker_limits_spent_retries_and_reaps_a_crashed_final_attempt(self):
        with self.swarm._connection(write=True) as db:
            db.execute("DELETE FROM media_jobs")
        busy = motion.StepError("Retry later", retryable=True)
        self.swarm._request.side_effect = [self.choice] + [busy] * media.MAX_ATTEMPTS
        with patch.object(media.time, "time", return_value=10000) as clock:
            for attempt in range(1, media.MAX_ATTEMPTS + 1):
                job = self.run_worker()
                self.assertEqual(job["attempts"], attempt)
                self.assertEqual(job["status"], "waiting" if attempt < media.MAX_ATTEMPTS else "failed")
                clock.return_value += 100
            with self.swarm._connection(write=True) as db:
                db.execute("UPDATE media_jobs SET status='rendering',updated_at=0")
            self.assertTrue(media.process_one(self.app, 1234))
            self.assertEqual(media.receipts(self.swarm.db_path)["trial"]["status"], "failed")
            self.assertFalse(media.process_one(self.app, 1234))
        self.assertEqual(self.swarm._request.call_count, media.MAX_ATTEMPTS + 1)
        self.assertFalse(self.video.exists())

    def test_ready_requires_durable_receipt_and_usage_matches(self):
        self.swarm._request.side_effect = [self.choice,self.good,self.end]
        job = self.run_worker()
        self.assertEqual(job["status"], "ready")
        self.assertTrue(media.available(self.swarm.db_path, "trial", self.video))
        with patch.object(self.swarm, "model_status", return_value={"configured":False}):
            run = self.swarm.snapshot()["runs"][0]
        self.assertEqual((run["api_calls"],run["input_tokens"],run["output_tokens"]), (3,16,7))
        self.work.rename(self.folder/"removed")
        self.assertFalse(media.available(self.swarm.db_path, "trial", self.video))

    def test_budget_exhaustion_blocks_review(self):
        with closing(connect(self.swarm.db_path)) as db, db:
            db.execute("UPDATE runs SET api_calls=?", (motion.MAX_RUN_CALLS,))
        job = self.run_worker()
        self.assertEqual(job["status"], "failed")
        self.swarm._request.assert_not_called()
        self.assertFalse(self.video.exists())
