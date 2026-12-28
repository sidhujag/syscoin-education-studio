"""Exercise hosted team readings with local Postgres and synthetic external data."""
import json
import os
from pathlib import Path
import time
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import operations, org_briefs, org_observations, org_store, research_feed
from studio.pg_workspace import Workspace
from studio.catalog import _load_catalog
from tests import seeded_roster
from tests.native_signed_checks import relations


SOURCES = Path(__file__).resolve().parents[1] / "sources"
NOW = 1_796_420_000


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Set STUDIO_TEST_PG_URL to a disposable Postgres database")
class CloudReadings(TestCase):
    def setUp(self):
        from tests.pg_fixture import pg_pool
        self.pool = self.enterContext(pg_pool(shared=True))
        self.enterContext(patch.dict(os.environ, STUDIO_MONITOR="1"))
        self.enterContext(seeded_roster.workspace("demo"))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Offline fixture only")))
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
        # The retired workspace image digest represented every stored row.
        # Native PostgreSQL has no image/digest; compare actual committed
        # revision and all synthetic table contents, independent of row order.
        with org_store.database(self.swarm.db_path) as db:
            revision,=db.execute("SELECT revision FROM studio_workspace WHERE id=1").fetchone()
            rows={name:sorted(r[0] for r in db.execute('SELECT row_to_json(t)::text FROM "'+name+'" t'))
                  for name in relations(db,'r')}
            return revision,rows

    def monitor(self, when=NOW):
        with org_store.database(self.swarm.db_path) as db:
            state = operations.state(self.swarm.db_path, now=when, include_operator=False, db=db)
            public = org_observations.engineering(self.swarm.db_path, when, include_operator=False, db=db)
        return state, public

    def test_direct_readings_on_new_workspace_without_samplers_are_read_only(self):
        before = self.state()
        state, report = self.monitor()
        self.assertIsNone(state["checked_at"])
        self.assertIn("Waiting for the first network check", report["title"])
        for read in (org_briefs.engineering, org_briefs.developers):
            result = read(self.swarm.db_path,NOW)
            self.assertIn("No fresh public GitHub snapshot", result["body"])
            self.assertIn("/sys-docs/blob/", result["sources"][0]["url"])
        self.assertIn("Pinned Syscoin documentation", org_briefs.marketing(self.swarm.db_path,NOW)["body"])
        self.assertIn("Glosario en español", org_briefs.community(self.swarm.db_path,NOW,self.person["region"])["title"])
        for key, chain in (("zksys", 57057), ("tanenbaum", 5700)):
            result = org_observations.testnet(key)
            self.assertIn(f"chain ID {chain}", result["body"])
            self.assertIn("SHA-256 check passed", result["title"])
        self.assertEqual(self.rpc.call_count, 6)
        self.assertEqual(before, self.state())

    def test_recent_and_expired_public_evidence_after_restart(self):
        url = "https://github.com/syscoin/syscoin/pull/41"
        entries = [{"kind": "open", "title": "Blob fixtures by excluded-text", "at": NOW-2, "url": url}]
        with org_store.database(self.swarm.db_path, write=True) as db:
            db.execute(research_feed.SCHEMA)
            db.execute("""INSERT INTO research_activity(repo,route,last_success,items)
                VALUES('syscoin/syscoin','pulls',%s,%s)""", (NOW-1, json.dumps(entries)))
            db.execute(operations.SCHEMA)
            db.executemany("""INSERT INTO operations_samples(check_id,at,observed_at,status,detail,head,delta)
                VALUES(%s,%s,%s,'healthy','excluded-text',1234,3)""",
                [(key, NOW, NOW) for key in ("zksys_rpc", "zksys_head", "sequencer")])
        from tests.native_pg_fixture import reopen_workspace
        self.swarm.db_path = reopen_workspace(self,self.swarm.db_path)
        self.pool=self.swarm.db_path.pool
        before = self.state()
        for read in (org_briefs.engineering, org_briefs.developers):
            report = read(self.swarm.db_path,NOW)
            self.assertEqual(report["sources"][0]["url"], url)
            self.assertNotIn("excluded-text", json.dumps(report))
            self.assertIn("No fresh", read(self.swarm.db_path,NOW + 2*research_feed.INTERVAL)["body"])
        state, public = self.monitor()
        samples = {row["id"]: row for row in state["checks"]}
        self.assertIn("1,234", public["body"])
        self.assertEqual(samples["zksys_head"]["head"], 1234)
        self.assertTrue(set(operations.OPERATOR).isdisjoint(samples))
        self.assertNotIn("excluded-text", json.dumps(public))
        self.assertIn("stale", self.monitor(NOW + operations.STALE_AFTER + 1)[1]["title"])
        with patch.dict(os.environ, STUDIO_MONITOR="0"):
            state, public = self.monitor()
            self.assertFalse(state["enabled"])
            self.assertTrue(all(row["head"] is None for row in state["checks"]))
            self.assertIn("off",public["title"].lower())
        self.assertEqual(before, self.state())
        self.rpc.assert_not_called()

    def test_offline_testnets_report_incomplete_checks(self):
        self.rpc.side_effect = TimeoutError
        for key in ("zksys", "tanenbaum"):
            report = org_observations.testnet(key)
            self.assertIn("incomplete", report["title"])
            self.assertIn("timed out", report["body"])
            self.assertTrue(report["attention"])
