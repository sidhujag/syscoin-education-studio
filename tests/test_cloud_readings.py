"""Exercise hosted team readings with local Postgres and synthetic external data."""
import json
import os
from pathlib import Path
import time
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import operations, org_store, org_work, research_feed
from studio.pg_workspace import Workspace
from studio.catalog import _load_catalog


SOURCES = Path(__file__).resolve().parents[1] / "sources"
NOW = 1_796_420_000


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Set STUDIO_TEST_PG_URL to a disposable Postgres database")
class CloudReadings(TestCase):
    def setUp(self):
        from tests.pg_fixture import pg_pool
        self.pool = self.enterContext(pg_pool())
        self.enterContext(patch.dict(os.environ, STUDIO_MONITOR="1", STUDIO_INITIAL_ROSTER="demo"))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Offline fixture only")))
        self.enterContext(patch("studio.cloud_provider.Provider.__call__", side_effect=AssertionError("No model calls")))
        self.rpc = self.enterContext(patch.object(operations, "_request", side_effect=self.reply))
        self.block = {"number": "0x2a", "timestamp": hex(int(time.time())), "hash": "0x" + "ab" * 32}
        self.swarm = SimpleNamespace(db_path=Workspace(self.pool, SOURCES), catalog=_load_catalog(SOURCES))
        with org_store.database(self.swarm.db_path) as db:
            self.person = dict(org_store.member(db, "community-spanish"))

    def reply(self, host, calls):
        chain = {"rpc-zk.tanenbaum.io": 57057, "rpc.tanenbaum.io": 5700}[host]
        results = {"eth_getBlockByNumber": self.block, "eth_chainId": hex(chain),
                   "eth_call": "0xba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"}
        return [{"jsonrpc": "2.0", "id": i, "result": results[method]}
                for i, (method, _) in enumerate(calls, 1)]

    def state(self):
        with self.pool.connection() as pg:
            return pg.execute("SELECT revision,digest FROM studio_workspace").fetchone()

    def read(self, key, when=NOW):
        return org_work.observe(self.swarm, self.person, key, "network-status", when)

    def test_all_readings_on_new_workspace_without_samplers_are_read_only(self):
        before = self.state()
        result = {key: self.read(key) for key in org_work.READS}
        self.assertEqual(before, self.state())
        self.assertEqual(result["rpc"]["items"], [])
        self.assertIn("no rpc samples", result["rpc"]["body"].lower())
        for key in ("upstream", "developers"):
            self.assertIn("No fresh public GitHub snapshot", result[key]["body"])
            self.assertIn("/sys-docs/blob/", result[key]["sources"][0]["url"])
        self.assertIn("Pinned Syscoin documentation", result["media"]["body"])
        self.assertIn("Glosario en español", result["community"]["title"])
        self.assertIn("14 Dec 2026", result["settlement"]["body"])
        self.assertEqual(len(result["settlement"]["sources"]), 4)
        self.assertIn(self.person["name"], [row["name"] for row in result["activity"]["items"]])
        self.assertEqual(result["library"]["title"], self.swarm.catalog["network-status"]["title"])
        for key, chain in (("zksys", 57057), ("tanenbaum", 5700)):
            self.assertIn(f"chain ID {chain}", result[key]["body"])
            self.assertIn("SHA-256 check passed", result[key]["title"])
        self.assertEqual(self.rpc.call_count, 6)

    def test_recent_and_expired_public_evidence_after_restart(self):
        url = "https://github.com/syscoin/syscoin/pull/41"
        entries = [{"kind": "open", "title": "Blob fixtures by excluded-text", "at": NOW-2, "url": url}]
        with org_store.database(self.swarm.db_path, write=True) as db:
            db.execute(research_feed.SCHEMA)
            db.execute("""INSERT INTO research_activity(repo,route,last_success,items)
                VALUES('syscoin/syscoin','pulls',?,?)""", (NOW-1, json.dumps(entries)))
            db.executescript(operations.SCHEMA)
            db.executemany("""INSERT INTO operations_samples(check_id,at,observed_at,status,detail,head,delta)
                VALUES(?,?,?,'healthy','excluded-text',1234,3)""",
                [(key, NOW, NOW) for key in ("zksys_rpc", "zksys_head", "sequencer")])
        self.swarm.db_path = Workspace(self.pool, SOURCES)
        before = self.state()
        for key in ("upstream", "developers"):
            report = self.read(key)
            self.assertEqual(report["sources"][0]["url"], url)
            self.assertNotIn("excluded-text", json.dumps(report))
            self.assertIn("No fresh", self.read(key, NOW + 2*research_feed.INTERVAL)["body"])
        public = self.read("rpc")
        samples = {row["id"]: row for row in public["items"]}
        self.assertIn("1,234", public["body"])
        self.assertEqual(samples["zksys_head"]["head"], 1234)
        self.assertTrue(set(operations.OPERATOR).isdisjoint(samples))
        self.assertNotIn("excluded-text", json.dumps(public))
        self.assertIn("stale", self.read("rpc", NOW + operations.STALE_AFTER + 1)["title"])
        with patch.dict(os.environ, STUDIO_MONITOR="0"):
            self.assertEqual(self.read("rpc")["items"], [])
        self.assertEqual(before, self.state())
        self.rpc.assert_not_called()

    def test_offline_testnets_report_incomplete_checks(self):
        self.rpc.side_effect = TimeoutError
        for key in org_work.TESTNET:
            report = self.read(key)
            self.assertIn("incomplete", report["title"])
            self.assertIn("timed out", report["body"])
            self.assertTrue(report["attention"])
