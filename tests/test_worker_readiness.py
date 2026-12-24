from contextlib import closing, redirect_stderr
from datetime import datetime, timedelta, timezone
import io
import json
import sqlite3
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

from studio import worker_readiness as readiness

NOW = 1_800_000_000


class WorkerReadiness(TestCase):
    def run_probe(self, status, expected, now=NOW):
        raw = status if isinstance(status, bytes) else json.dumps(status).encode()
        output = io.StringIO()
        code = readiness.main(io.BytesIO(raw),output,lambda: now)
        self.assertEqual(code, expected)
        self.assertEqual(output.getvalue().count("\n"),1)
        self.assertNotIn("private",output.getvalue())
        return output.getvalue()

    def test_heartbeat_age_independent_of_cached_online_and_team_state(self):
        status = dict(worker_online=True,last_seen=NOW,enabled=False,goal="private")
        self.run_probe(status, 0)
        self.run_probe(status, 0, NOW+89)
        self.assertIn("expired", self.run_probe(status, 1, NOW+90))
        self.assertIn("compatible", self.run_probe(dict(status,worker_online=False), 1))
        self.run_probe(dict(status,worker_online=False,last_seen=None), 1)

    def test_unknown_and_invalid_never_print_context(self):
        for status in (None, {}, [], {"worker_online":False},
                       b'{"private":', b'\xff', b'x'*65537, b'['*2000+b']'*2000,
                       b'{"worker_online":false,"worker_online":true,"last_seen":1799999999}',
                       dict(worker_online=1,last_seen=NOW), dict(worker_online=True,last_seen=True),
                       dict(worker_online=True,last_seen=NOW+1),dict(worker_online=True,last_seen=None)):
            with self.subTest(status=str(status)[:40]):
                self.assertEqual(self.run_probe(status, 2),"Worker status unavailable\n")


class DatabaseReadiness(TestCase):
    """Execute the SELECT against synthetic presence rows. No PostgreSQL driver or server."""

    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline only")))
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.now = datetime.fromtimestamp(NOW, timezone.utc)
        self.db.create_function("clock_timestamp", 0, lambda: self.now.isoformat())
        self.db.execute("CREATE TABLE studio_presence_workers(deployment,model,capacity,seen)")
        self.db.execute("CREATE TABLE studio_presence(id,deployment,model,capacity,seen)")
        self.pg = MagicMock()
        self.pg.read_only = False
        self.connect = MagicMock()
        self.connect.return_value.__enter__.return_value = self.pg
        self.parse = Mock(return_value={"sslmode":"require"})
        self.enterContext(patch.dict("sys.modules", {
            "psycopg": SimpleNamespace(connect=self.connect),
            "psycopg.conninfo": SimpleNamespace(conninfo_to_dict=self.parse),
        }))
        self.env = dict(VERCEL_ENV="production", VERCEL_DEPLOYMENT_ID="dpl_expected",
                        CLOUD_API_MODEL="test-model", DATABASE_URL="private fixture")
        self.queries = []

        def execute(sql, values=()):
            self.queries.append((self.pg.read_only, sql, values))
            if sql == "SET LOCAL statement_timeout = '4s'":
                return
            # Translate only the driver placeholders and result types.
            row = self.db.execute(sql.replace("%s", "?"), values).fetchone()
            if row:
                seen, now, match = row
                row = datetime.fromisoformat(seen), datetime.fromisoformat(now), bool(match)
            return SimpleNamespace(fetchone=lambda: row)
        self.pg.execute.side_effect = execute

    def heartbeat(self, age, *, deployment="dpl_expected", model="", capacity=8, legacy=False):
        insert = ("INSERT INTO studio_presence VALUES(1,?,?,?,?)" if legacy else
                  "INSERT INTO studio_presence_workers VALUES(?,?,?,?)")
        self.db.execute(insert, (deployment,model,capacity,(self.now-timedelta(seconds=age)).isoformat()))

    def probe(self, expected, message, args=("--database",)):
        source, output, errors = io.BytesIO(b"private owner input"), io.StringIO(), io.StringIO()
        writes = self.db.total_changes
        self.db.execute("PRAGMA query_only=ON")
        with patch.dict("os.environ",self.env,clear=True), redirect_stderr(errors):
            result = readiness.main(source,output,lambda: 0,args=args)
        self.db.execute("PRAGMA query_only=OFF")
        self.assertEqual((result, output.getvalue(), errors.getvalue()), (expected,message+"\n",""))
        self.assertEqual((self.db.total_changes,source.tell()), (writes,0))

    def test_db_clock_and_strict_expiry_without_studio_access(self):
        self.heartbeat(89.999999)
        self.probe(0,"current")
        self.connect.assert_called_once_with("private fixture",connect_timeout=5,prepare_threshold=None)
        self.assertEqual(len(self.queries),2)
        self.assertEqual(self.queries[0], (True,"SET LOCAL statement_timeout = '4s'",()))
        self.assertTrue(self.queries[1][0])
        self.assertEqual(self.queries[1][2], ("dpl_expected","",8))
        self.assertTrue(self.queries[1][1].startswith("SELECT "))
        self.now += timedelta(microseconds=1)
        self.probe(1,"stale")
        self.heartbeat(0,legacy=True)
        self.probe(0,"current")

    def test_fresh_other_worker_cannot_hide_expired_exact_match(self):
        self.heartbeat(0,deployment="other")
        self.heartbeat(1,model="another",legacy=True)
        self.heartbeat(2,capacity=4)
        self.probe(1,"different build")
        self.heartbeat(100)
        self.probe(1,"stale")
        self.env["CLOUD_WORKERS"] = "4"
        self.probe(0,"current")

    def test_empty_future_and_unavailable_are_unknown_without_diagnostics(self):
        self.probe(2,"unknown")
        self.heartbeat(-1)
        self.probe(2,"unknown")
        self.pg.execute.side_effect = TimeoutError("private SQL diagnostics")
        self.probe(2,"unknown")
        self.connect.side_effect = OSError("private connection string")
        self.probe(2,"unknown")
        self.parse.side_effect = ValueError("private URL")
        self.probe(2,"unknown")

    def test_independent_worker_ignores_retired_environment_but_not_old_model_rows(self):
        # A legacy row for this exact release/capacity is not a current
        # coordination worker, even if its model matches an obsolete env value.
        self.heartbeat(0, model=self.env["CLOUD_API_MODEL"])
        self.probe(1, "different build")
        self.heartbeat(0)
        self.probe(0, "current")
        self.env["CLOUD_API_MODEL"] = "invalid stale model"
        self.probe(0, "current")
        self.env.pop("CLOUD_API_MODEL")
        self.probe(0, "current")

    def test_invalid_config_and_extra_arguments_never_connect(self):
        for key, value in (("VERCEL_ENV","preview"),("VERCEL_DEPLOYMENT_ID"," "),
                           ("CLOUD_WORKERS","9"),("CLOUD_WORKERS","0")):
            with self.subTest(key=key),patch.dict(self.env,{key:value}):
                self.probe(2,"unknown")
        self.probe(2,"unknown",("--database","private argument"))
        self.parse.assert_not_called()
        for tls in ("disable","prefer",None):
            self.parse.return_value = {"sslmode":tls}
            self.probe(2,"unknown")
        self.connect.assert_not_called()
