"""Disposable loopback PostgreSQL only. All external provider calls are simulated."""
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase, skipUnless
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from studio import agent_accounts as accounts, agent_cloud
from studio.agent import Agent
from tests.test_agent_accounts import LOGIN, PAT, UNSAFE, Provider, USER


@skipUnless(os.environ.get("STUDIO_TEST_PG_URL"),"Needs a disposable loopback PostgreSQL schema")
class PersonalAccounts(TestCase):
    def setUp(self):
        import psycopg
        from tests.pg_fixture import pg_pool
        self.pool = self.enterContext(pg_pool())
        with self.pool.connection() as pg:
            schema = pg.execute("SELECT current_schema()").fetchone()[0]
        self.root = os.urandom(32)
        self.env = dict(AGENT_ACCOUNT_SLOT="personal-one", AGENT_KEY=base64.b64encode(self.root).decode(),
                        AGENT_DATABASE_URL=psycopg.conninfo.make_conninfo(
                            self.pool.fixture_dsn,options="-csearch_path="+schema))
        # The certificate route has precedence over AGENT_DATABASE_URL. Do
        # not inherit any live deployment configuration into fixture calls.
        self.enterContext(patch.dict(os.environ,self.env,clear=True))
        self.fleet = agent_cloud.Fleet(self.pool,self.root)
        self.person = Agent.create(self.fleet.slot("personal-one"),"One")
        Agent.create(self.fleet.slot("personal-two"),"Two")
        self.provider = Provider()
        self.enterContext(patch.object(accounts,"HTTPSConnection",self.provider))
        self.provider.responses = [USER]
        self.ref,request = accounts._add(self.person,"Build","github",hours=1)
        self.assertEqual("verified",accounts._verify(self.person,self.ref,request,token=PAT,login=LOGIN)["outcome"])

    def test_cold_process_and_encrypted_rows(self):
        # A distinct process, empty working directory, same deployment, no
        # inherited in-memory Agent, mock adapter or team credentials.
        env = dict(self.env,PYTHONPATH=os.pathsep.join(str(Path(p).resolve()) for p in sys.path if p))
        with TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable,"-B","-s","-c", """
from unittest.mock import MagicMock, patch
from studio import agent_accounts as accounts
from tests.test_agent_accounts import PAT, Provider, USER
p = Provider()
p.responses = [USER]
with patch.object(accounts,'HTTPSConnection',p):
    row, = accounts.inventory()
    status = accounts.main(['verify',row['id']])
assert len(p.calls)==1 and p.calls[0][3]['Authorization']=='Bearer '+PAT
raise SystemExit(status)
"""],env=env,cwd=tmp,text=True,capture_output=True,timeout=35)
            self.assertEqual(0,result.returncode)
            self.assertEqual([],list(Path(tmp).iterdir()))
            receipt = json.loads(result.stdout)
            self.assertEqual("verified",receipt["outcome"])
            self.assertEqual(receipt["request_id"],accounts.inventory()[0]["request_id"])
            self.assertFalse(result.stderr)
            self.assertNotIn(self.env["AGENT_KEY"], result.stdout)
            self.assertNotIn(PAT,result.stdout)
        with patch.dict(os.environ,AGENT_ACCOUNT_SLOT="personal-two"):
            self.assertFalse(accounts.inventory())
            with self.assertRaises(accounts.Held):
                accounts.invoke(self.ref,"verify_identity")
        with patch.dict(os.environ,AGENT_KEY=base64.b64encode(os.urandom(32)).decode()):
            with self.assertRaises(accounts.Held):
                accounts.inventory()
        with self.pool.connection() as pg:
            self.assertEqual({"agent_snapshots","agent_snapshot_blocks"},
                {r[0] for r in pg.execute("SELECT tablename FROM pg_tables WHERE schemaname=current_schema()")})
            for (chunk,) in pg.execute("SELECT payload FROM agent_snapshot_blocks UNION ALL SELECT seal FROM agent_snapshots"):
                self.assertFalse(any(value in chunk for value in (self.root, PAT.encode(), LOGIN.encode(),
                                  UNSAFE.encode(), b"private_accounts", b"SQLite format",self.ref.encode())))

    def test_revoke_on_another_connection_while_waiting_for_provider(self):
        entered,done = Event(),Event()
        def delayed():
            entered.set()
            if not done.wait(8):
                raise TimeoutError()
        self.provider.after = delayed
        self.provider.responses = [USER]
        with ThreadPoolExecutor(max_workers=1) as threads:
            call = threads.submit(accounts.invoke,self.ref,"verify_identity")
            try:
                self.assertTrue(entered.wait(8))
                self.assertEqual("checking",accounts.inventory()[0]["status"])
                with self.assertRaises(accounts.Held):
                    accounts.invoke(self.ref,"verify_identity")
                accounts._revoke(self.person,self.ref)
            finally:
                done.set()
            self.assertEqual("held",call.result(timeout=10)["outcome"])
        self.assertEqual("revoked",accounts.inventory()[0]["status"])
        self.assertEqual(2,len(self.provider.calls))
        with self.person.store() as db:
            self.assertNotIn(PAT.encode(),db.serialize())


class EnvironmentSafety(TestCase):
    def test_account_fixture_override_cannot_inherit_an_external_tls_route(self):
        from studio import pg_tls
        import importlib.util
        if not importlib.util.find_spec("psycopg"):
            self.skipTest("Needs psycopg for DSN parsing")
        pool = MagicMock()
        pool.fixture_dsn = "host=localhost hostaddr=127.0.0.1 port=5544 dbname=fixture user=fixture"
        pg = pool.connection.return_value.__enter__.return_value
        pg.execute.return_value.fetchone.return_value = ("test_" + "a" * 32,)
        fixture = SimpleNamespace(pg_pool=lambda: nullcontext(pool))
        trial = PersonalAccounts()
        # Stop at the first fleet construction: the setup's real environment
        # is installed, but no database, provider or worker is ever opened.
        with patch.dict(os.environ, {"AGENT_DATABASE_MTLS":"external-fixture", "DATABASE_URL":"outside"}), \
                patch.dict(sys.modules, {"tests.pg_fixture":fixture}), \
                patch.object(agent_cloud,"Fleet",side_effect=RuntimeError("stop before connection")):
            try:
                with self.assertRaisesRegex(RuntimeError,"stop before connection"):
                    trial.setUp()
                self.assertEqual(pg_tls.settings(os.environ,personal=True),trial.env["AGENT_DATABASE_URL"])
                self.assertNotIn("AGENT_DATABASE_MTLS",os.environ)
                self.assertNotIn("DATABASE_URL",os.environ)
            finally:
                trial.doCleanups()
            self.assertEqual(os.environ["AGENT_DATABASE_MTLS"],"external-fixture")
            self.assertEqual(os.environ["DATABASE_URL"],"outside")
