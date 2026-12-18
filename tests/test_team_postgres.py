"""External profiles use the same mission and relay as the local rehearsal."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from scripts import team_pilot as pilot, team_postgres as demo


class TeamStorage(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.home / "mission"

    def test_external_profiles_preserve_negative_then_compare(self):
        # Exercise every profile lookup even without PostgreSQL installed.
        def profiles(actor):
            return self.home / (actor + ".db")

        demo._prepare(self.root, profiles)
        ids, messages = demo._snapshot(self.root, profiles)
        self.assertEqual(len(ids), 42)
        self.assertFalse(messages)
        with patch.object(pilot, "_worker", wraps=pilot._worker) as worker:
            first = pilot.run(self.root, steps=2, resume=True, profiles=profiles)
            self.assertEqual([j["state"] for j in first["jobs"]], ["verified", "rejected"])
            self.assertEqual(len(demo._snapshot(self.root, profiles)[1]), 12)
            second = pilot.run(self.root, steps=1, resume=True, profiles=profiles)
        self.assertEqual(worker.call_count, 3)
        self.assertEqual(second["jobs"][:2], first["jobs"])
        self.assertEqual(second["jobs"][2]["method"], "compare")
        self.assertEqual(len(pilot._input(self.root, second["jobs"][1])["failures"]), 3)
        after, messages = demo._snapshot(self.root, profiles)
        self.assertEqual(after, ids)
        self.assertEqual(len(messages), 18)
        self.assertEqual(len(list(self.home.glob("*.db"))), 42)
        self.assertFalse((self.root / "people").exists())
        with self.assertRaises(ValueError):
            demo._snapshot(self.root, lambda actor: profiles(pilot.LEAD))

    def test_no_host_settings_in_activity_process(self):
        private = {key: "host-only-test-value" for key in
                   ("STUDIO_TEST_PG_URL", "PGPASSWORD", "AGENT_DATABASE_URL", "AGENT_KEY", "OPENAI_API_KEY")}
        with patch.dict(os.environ, private), patch.object(pilot.subprocess, "run") as child:
            child.return_value.stdout = "{}"
            pilot._worker(self.root, {"method":"first-build"}, {}, 96)
        call = child.call_args
        self.assertTrue(call.kwargs["close_fds"])
        self.assertTrue(private.keys().isdisjoint(call.kwargs["env"]))
        self.assertNotIn("host-only-test-value", repr(call))
        self.assertEqual(json.loads(call.kwargs["input"]), [{"method":"first-build"}, {}, 96])

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use a disposable loopback PostgreSQL server")
    def test_encrypted_roster_and_first_handoff(self):
        from tests.pg_fixture import pg_pool
        from studio.agent_cloud import Fleet
        with pg_pool() as pool:
            profiles = Fleet(pool, os.urandom(32)).slot
            demo._prepare(self.root, profiles)
            first = pilot.run(self.root, steps=2, resume=True, profiles=profiles)
            self.assertEqual(first["jobs"][-1]["state"], "rejected")
            ids, messages = demo._snapshot(self.root, profiles)
            self.assertEqual((len(ids), len(messages)), (42, 12))
            with pool.connection() as pg:
                self.assertEqual(pg.execute("SELECT count(*) FROM agent_snapshots").fetchone()[0], 42)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL") and os.getenv("CHROME_PATH"),
                "Set up disposable PostgreSQL and local media and RPC tools")
    def test_complete_postgres_rehearsal(self):
        with patch.object(pilot, "_worker", wraps=pilot._worker) as worker:
            result = demo.run(self.root)
        self.assertEqual(worker.call_count, 7)
        self.assertEqual((result["profiles"], result["local_profiles"], result["pools"]), (42, 0, 3))
        self.assertEqual((result["first_steps"], result["rejected"], result["missed"]), (2, "decimal-only", 3))
        self.assertTrue(result["same_identities"])
        self.assertEqual((result["state"], result["jobs"], result["relay_receipts"]), ("verified", 7, 42))
        self.assertEqual(result["new_jobs_on_resume"], 0)
        self.assertLessEqual(result["peak_bound"], result["budget"])
        report = pilot._read(self.root / "report.json")
        self.assertEqual(report["jobs"][1]["evidence"], result["evidence"])
        self.assertNotIn(os.environ["STUDIO_TEST_PG_URL"], json.dumps([result, report]))
        self.assertFalse((self.root / "people").exists())
