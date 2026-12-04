from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import time
import unittest
from unittest.mock import patch

from studio import editorial, media, personas
from studio.__main__ import Studio
from studio.manager_dispatch import dispatch_owner_commission
from studio.swarm import MAX_ACTIVE_RUNS, StepError


DESK = "core-watch"
TOPIC = "Compare how Bitcoin and Syscoin verify the same proof of work."


class ManagerDispatchTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.app = Studio(Path(temporary.name), 1)
        self.swarm = self.app.swarm
        for method in ("model_available", "model_configured"):
            patched = patch.object(self.swarm, method, return_value=True)
            self.addCleanup(patched.stop)
            patched.start()

    def dispatch(self, ident="manager:1", *, desk=DESK, topic=TOPIC, mode="openai", count=3):
        return dispatch_owner_commission(self.swarm, desk, topic, count, mode, ident)

    def test_concurrent_replay_queues_one_live_desk_run_and_keeps_prior_identity(self):
        personas.add_note(self.swarm.db_path, DESK, "An internal code name stays in this notebook.", "openai")
        ready = Barrier(4)

        def dispatch(_):
            ready.wait(timeout=5)
            return self.dispatch()

        with ThreadPoolExecutor(max_workers=4) as workers:
            ids = list(workers.map(dispatch, range(4)))
        self.assertEqual(1, len(set(ids)))
        run_id = ids[0]
        with self.swarm._connection() as db:
            rows = db.execute("SELECT * FROM runs").fetchall()
            self.assertEqual(1, len(rows))
            run = rows[0]
            self.assertEqual((run_id, TOPIC, "queued", "manager:1", 0),
                             tuple(run[field] for field in ("id", "topic", "status", "owner_commission", "api_calls")))
            persona = json.loads(run["persona"])
            self.assertEqual((DESK, "Core Watch", "owner_commission"),
                             tuple(persona[field] for field in ("id", "name", "decision")))
            self.assertIn("verifiable Syscoin education", persona["reason"])
            self.assertNotIn("internal code name", run["persona"])
            self.assertEqual(1, db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0])
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE personas SET enabled=0 WHERE id=?", (DESK,))
        self.swarm.model_available.return_value = False
        self.swarm.model_configured.return_value = False
        self.assertEqual(run_id, self.dispatch())
        with self.assertRaisesRegex(ValueError, "different commission"):
            self.dispatch(topic="A different question about Syscoin.")

    def test_disabled_provider_and_active_limit_defer_without_committing(self):
        self.swarm.model_available.return_value = False
        with self.assertRaises(StepError) as error:
            self.dispatch()
        self.assertTrue(error.exception.retryable and error.exception.unspent)
        self.swarm.model_available.return_value = True
        for index in range(MAX_ACTIVE_RUNS):
            self.swarm.create_run(f"Local fixture {index}", 1, "demo")
        with self.assertRaises(StepError) as error:
            self.dispatch()
        self.assertTrue(error.exception.retryable and error.exception.unspent)
        with self.swarm._connection() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM runs WHERE owner_commission IS NOT NULL").fetchone())

    def test_mission_gate_can_close_a_commission_before_enqueuing_research(self):
        run_id = self.dispatch(topic="Plan meal reservations for a family trip.")
        decision = {"mission": {"decision": "out_of_scope", "reason": "A reservation is outside the education mission."}}
        with patch.object(self.swarm, "_openai", return_value=(decision, (12, 8))) as request:
            self.assertTrue(self.swarm.tick())
            self.assertFalse(self.swarm.tick())
        request.assert_called_once()
        with self.swarm._connection() as db:
            self.assertEqual(("closed", 1), tuple(db.execute("SELECT status,api_calls FROM runs WHERE id=?", (run_id,)).fetchone()))
            self.assertEqual(["coordinator"], [row["role"] for row in db.execute("SELECT role FROM tasks WHERE run_id=?", (run_id,))])

    def test_only_live_desk_scope_and_public_safe_question_reach_queue(self):
        token = "ghp_" + "SyntheticStagingTestValueLetters9876543210"
        for arguments in ({"desk": "unknown"}, {"mode": "demo"}, {"count": 13},
                          {"topic": f"Use {token} for the research"}, {"topic": "Read /Users/name/private-notes"}):
            with self.subTest(arguments=arguments):
                with self.assertRaises(ValueError) as exc:
                    self.dispatch(**arguments)
                self.assertNotIn(token, str(exc.exception))
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE personas SET voice=? WHERE id=?", (f"Private configuration: {token}", DESK))
        with self.assertRaisesRegex(ValueError, "public-safe identity"):
            self.dispatch()
        with self.swarm._connection() as db:
            self.assertEqual(0, db.execute("SELECT COUNT(*) FROM runs").fetchone()[0])

    def test_creation_in_demo_does_not_authorize_live_commission(self):
        decision = {
            "action": "form_desk", "subject": "Stand up public evidence editing",
            "reason": "Keep the qualification with each public citation.", "note": "",
            "source_ids": ["auxpow-core"], "syscoin_value": "Help Syscoin readers check the scope of each claim.",
            "desk_proposal": {"name": "Public Evidence Review", "voice": "Explain one caveat at a time.",
                              "beat": "Compare release notes with cited evidence and explain what the evidence establishes.",
                              "repo": "", "hours": 2},
        }
        with patch.object(personas, "_offline", return_value=decision):
            child = personas.check(self.swarm, DESK, "demo")["formed_desk_id"]
        self.assertIsNotNone(child)
        with self.assertRaisesRegex(ValueError, "not a live desk"):
            self.dispatch(desk=child)

    def test_reviewed_commission_and_revision_render_without_inheriting_social_route(self):
        direct = self.dispatch("manager:direct-release")
        parent = self.dispatch("manager:needs-revision")
        self.settle(direct, "release")
        version = self.settle(parent, "revise")
        child = self.swarm.create_run(TOPIC, 3, "openai", editorial_revision={
            "parent_id": parent, "version": version, "brief": "Teach the limits of the underlying evidence.",
        })
        self.settle(child, "release")
        route = self.app.data / "draft-routes.json"
        route.write_text(json.dumps({DESK: {"x": {"account": "test-owned-x", "action": "publish"}}}))
        route.chmod(0o600)

        def render(args, **_):
            Path(args[3]).write_bytes(b"test fixture video")

        with patch.object(media, "binaries", return_value=("node", "chrome", "ffmpeg")), \
                patch.object(media.subprocess, "run", side_effect=render) as render_file, \
                patch("studio.postmill.publish_release") as publish, patch("studio.postmill.export_draft") as draft:
            self.assertTrue(media.process_one(self.app, 8765))
            self.assertTrue(media.process_one(self.app, 8765))
            self.assertFalse(media.process_one(self.app, 8765))
        self.assertEqual(2, render_file.call_count)
        publish.assert_not_called()
        draft.assert_not_called()
        self.assertEqual({direct, child}, set(media.receipts(self.swarm.db_path)))

    def settle(self, run_id, decision):
        output = {"slides": []}
        version = editorial.version_of(output)
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE runs SET status='done',result=? WHERE id=?", (json.dumps(output), run_id))
            now = time.time()
            db.execute("""INSERT INTO editorial_rounds (run_id,version,mode,origin,draft,run_updated,created_at,status,decision)
                          VALUES (?,?,'openai','delivery',?,?,?,'complete',?)""",
                       (run_id, version, json.dumps(output), now, now, decision))
        return version


if __name__ == "__main__":
    unittest.main()
