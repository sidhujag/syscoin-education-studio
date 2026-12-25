"""Failure-path tests for the disposable Postgres fixture, without a database."""
import importlib.util
import os
from pathlib import Path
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
