"""Failure-path tests for the disposable Postgres fixture, without a database."""
import importlib.util
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch


@skipUnless(importlib.util.find_spec("psycopg") and importlib.util.find_spec("psycopg_pool"),
            "Requires the cloud extra")
class FixtureSafety(TestCase):
    def setUp(self):
        # The fixture skips at import time without an explicit DSN. Load an
        # isolated copy so importing this unit test never enables other PG tests.
        self.env = self.enterContext(patch.dict(os.environ, {
            "STUDIO_TEST_PG_URL": "host=localhost dbname=fixture",
        }, clear=True))
        spec = importlib.util.spec_from_file_location(
            "_fixture_under_test", Path(__file__).with_name("pg_fixture.py"))
        self.fixture = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.fixture)
        self.connect = self.enterContext(patch.object(self.fixture.psycopg, "connect"))
        self.conn = self.connect.return_value.__enter__.return_value
        self.conn.info.hostaddr = "127.0.0.1"
        self.pool = self.enterContext(patch.object(self.fixture, "Pool"))
        self.conn.execute.side_effect = None

    def sql(self):
        return [str(call.args[0]) for call in self.conn.execute.call_args_list]

    def test_environment_cannot_redirect_local_dsn_to_another_server(self):
        for key, value in (("PGHOSTADDR", "192.0.2.1"), ("PGSERVICE", "external")):
            with self.subTest(key=key), patch.dict(self.env, {key: value}):
                with self.assertRaisesRegex(ValueError, "isolated local database"):
                    with self.fixture.pg_pool():
                        self.fail("The unsafe connection reached the fixture.")
        self.connect.assert_not_called()
        self.pool.assert_not_called()

    def test_loopback_addresses_are_pinned_without_changing_tls_name(self):
        for host, chosen, expected in (("localhost", "127.0.0.1", "127.0.0.1,::1"),
                                       ("localhost", "::1", "127.0.0.1,::1"),
                                       ("127.0.0.1", "127.0.0.1", "127.0.0.1"),
                                       ("::1", "::1", "::1")):
            with self.subTest(host=host, chosen=chosen), patch.dict(self.env, {
                "STUDIO_TEST_PG_URL": f"host={host} port=5544 dbname=fixture user=fixture sslmode=verify-full",
            }):
                self.conn.info.hostaddr = chosen
                with self.fixture.pg_pool():
                    initial = self.fixture.conninfo_to_dict(self.connect.call_args.args[0])
                    lazy = self.fixture.conninfo_to_dict(self.pool.call_args.args[0])
                    self.assertEqual(initial["hostaddr"], expected)
                    self.assertEqual(initial["host"], "localhost,localhost" if host == "localhost" else host)
                    self.assertEqual(lazy["hostaddr"], chosen)
                    self.assertEqual(lazy["host"], host)
                    for key, value in (("port", "5544"), ("dbname", "fixture"), ("user", "fixture"),
                                       ("sslmode", "verify-full")):
                        self.assertEqual(initial[key], value)
                        self.assertEqual(lazy[key], value)

    def test_late_libpq_defaults_cannot_redirect_lazy_checkout(self):
        # No provider socket: use libpq's pure default introspection with a
        # disposable service file, then overlay the exact explicit pool DSN.
        # Explicit connection parameters take precedence over service/defaults.
        with TemporaryDirectory() as directory:
            service = Path(directory, "pg_service.conf")
            service.write_text("[external]\nhost=192.0.2.2\nhostaddr=192.0.2.3\nport=6543\n"
                               "dbname=outside\nuser=outside\nsslmode=disable\n")
            with patch.dict(self.env, {"PGPORT": "5544", "PGUSER": "fixture", "PGSSLMODE": "verify-full"}):
                with self.fixture.pg_pool() as pool:
                    pinned = self.pool.call_args.args[0]
                    self.assertEqual(pool.fixture_dsn, pinned)
                    with patch.dict(self.env, {"PGHOSTADDR": "192.0.2.1", "PGHOST": "192.0.2.1",
                                               "PGPORT": "6543", "PGUSER": "outside", "PGDATABASE": "outside",
                                               "PGSERVICE": "external", "PGSERVICEFILE": str(service),
                                               "STUDIO_TEST_PG_URL": "host=192.0.2.1 dbname=outside"}, clear=False):
                        # Reopening another pool or a fresh worker uses the
                        # fixture's original pinned DSN, including after an
                        # environment override. No socket is opened here.
                        self.assertEqual(pool.fixture_dsn, pinned)
                        lazy = self.fixture.conninfo_to_dict(pool.fixture_dsn)
                        defaults = {opt.keyword.decode(): opt.val.decode() for opt in self.fixture.pq.Conninfo.get_defaults()
                                    if opt.val is not None}
                        self.assertNotIn(defaults["hostaddr"], ("127.0.0.1", "::1"))
                        self.assertEqual(defaults["dbname"], "outside")
                        effective = dict(defaults, **lazy)
                        self.assertEqual([effective[k] for k in ("host", "hostaddr", "port", "dbname", "user", "sslmode")],
                                         ["localhost", "127.0.0.1", "5544", "fixture", "fixture", "verify-full"])
        self.conn.execute.assert_called()
        self.pool.return_value.close.assert_called_once()

    def test_unexpected_connected_address_never_creates_schema(self):
        self.conn.info.hostaddr = "192.0.2.1"
        with self.assertRaisesRegex(ValueError, "isolated local database"):
            with self.fixture.pg_pool():
                self.fail("Unsafe connection reached the fixture.")
        self.conn.execute.assert_not_called()
        self.pool.assert_not_called()

    def test_pool_start_failure_still_drops_created_schema(self):
        self.pool.side_effect = RuntimeError("pool initialization failed")
        with self.assertRaisesRegex(RuntimeError, "pool initialization failed"):
            with self.fixture.pg_pool():
                self.fail("Pool initialization was expected to fail.")
        commands = self.sql()
        self.assertEqual(len(commands), 2)
        self.assertIn("CREATE SCHEMA", commands[0])
        self.assertIn("DROP SCHEMA", commands[1])
        # Both statements target exactly the newly-created random test schema.
        self.assertIn(self.pool.call_args.kwargs["schema"], commands[0])
        self.assertIn(self.pool.call_args.kwargs["schema"], commands[1])

    def test_pool_close_failure_still_drops_created_schema(self):
        self.pool.return_value.close.side_effect = RuntimeError("pool close failed")
        with self.assertRaisesRegex(RuntimeError, "pool close failed"):
            with self.fixture.pg_pool() as pool:
                self.assertIs(pool, self.pool.return_value)
        self.pool.return_value.close.assert_called_once()
        self.assertEqual(len(self.sql()), 2)
        self.assertIn("CREATE SCHEMA", self.sql()[0])
        self.assertIn("DROP SCHEMA", self.sql()[1])

    def test_test_failure_still_closes_pool_and_drops_schema(self):
        order = Mock()
        order.attach_mock(self.conn.execute, "execute")
        order.attach_mock(self.pool.return_value.close, "close")
        with self.assertRaisesRegex(RuntimeError, "test failure"):
            with self.fixture.pg_pool():
                raise RuntimeError("test failure")
        self.assertEqual([call[0] for call in order.mock_calls], ["execute", "close", "execute"])
        self.assertIn("DROP SCHEMA", self.sql()[1])

    def test_create_failure_does_not_drop_or_open_pool(self):
        self.conn.execute.side_effect = RuntimeError("create failed")
        with self.assertRaisesRegex(RuntimeError, "create failed"):
            with self.fixture.pg_pool():
                self.fail("Schema creation was expected to fail.")
        self.assertEqual(len(self.sql()), 1)
        self.assertIn("CREATE SCHEMA", self.sql()[0])
        self.pool.assert_not_called()

    def test_pairing_setup_pins_original_libpq_defaults_before_clearing_service_env(self):
        from studio import cloud
        from tests.test_cloud_worker import Pairing
        trial = Pairing()
        pg = self.pool.return_value.connection.return_value.__enter__.return_value
        pg.execute.return_value.fetchone.return_value = ("test_fixture",)
        original = {"PGPORT": "5544", "PGUSER": "fixture", "PGSSLMODE": "verify-full",
                    "DATABASE_URL": "external-fixture"}
        with patch.dict(self.env, original), patch.dict(sys.modules, {"tests.pg_fixture": self.fixture}), \
                patch.object(cloud, "configured_service", side_effect=RuntimeError("stop before service")):
            try:
                with self.assertRaisesRegex(RuntimeError, "stop before service"):
                    trial.setUp()
                pinned = self.fixture.conninfo_to_dict(self.pool.call_args.args[0])
                self.assertEqual([pinned[k] for k in ("hostaddr", "port", "user", "sslmode")],
                                 ["127.0.0.1", "5544", "fixture", "verify-full"])
                for key in original:
                    self.assertNotIn(key, os.environ)
            finally:
                trial.doCleanups()
            for key, value in original.items():
                self.assertEqual(os.environ[key], value)
        self.connect.assert_called_once()
        self.pool.return_value.close.assert_called_once()
        self.assertIn("DROP SCHEMA", self.sql()[-1])

    def test_pairing_setup_does_not_hide_disallowed_libpq_redirects(self):
        from studio import cloud
        from tests.test_cloud_worker import Pairing
        for key, value in (("PGHOSTADDR", "192.0.2.1"), ("PGSERVICE", "external-fixture")):
            trial = Pairing()
            with self.subTest(key=key), patch.dict(self.env, {key: value}), \
                    patch.dict(sys.modules, {"tests.pg_fixture": self.fixture}), \
                    patch.object(cloud, "configured_service", side_effect=AssertionError("service reached")):
                try:
                    with self.assertRaisesRegex(ValueError, "isolated local database"):
                        trial.setUp()
                finally:
                    trial.doCleanups()
                self.assertEqual(os.environ[key], value)
        self.connect.assert_not_called()
        self.pool.assert_not_called()
