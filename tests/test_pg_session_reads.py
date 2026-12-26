"""Session checkout and rollback semantics on the opt-in disposable Postgres fixture."""
import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable loopback PostgreSQL.")
class SessionReads(TestCase):
    def setUp(self):
        from tests import test_vercel_http as web
        from studio import cloud
        fixture = web.VercelHTTP()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.login()
        self.token = fixture.client.cookies[cloud.SESSION]
        self.service = fixture.service
        self.auth = fixture.service.identity
        self.pool = fixture.pool

    def test_one_select_restores_mode_on_success_and_sql_error(self):
        import psycopg
        from psycopg.pq import TransactionStatus
        with self.pool.session_read() as db:
            self.assertTrue(db.autocommit)
            self.assertEqual(db.execute("SELECT 1").fetchone(), (1,))
            self.assertEqual(db.info.transaction_status, TransactionStatus.IDLE)
        self.assertFalse(db.autocommit)
        with self.assertRaises(psycopg.errors.DivisionByZero):
            with self.pool.session_read() as broken:
                broken.execute("SELECT 1/0")
        self.assertFalse(broken.autocommit)
        with self.pool.connection() as normal:
            self.assertFalse(normal.autocommit)
            self.assertEqual(normal.execute("SELECT 1").fetchone(), (1,))
            self.assertEqual(normal.info.transaction_status, TransactionStatus.INTRANS)

    def test_outer_logout_is_visible_but_never_committed_by_validation(self):
        original = self.auth.validate(self.token)
        self.assertIsNotNone(original)
        with self.assertRaisesRegex(RuntimeError, "rollback"):
            with self.pool.connection() as outer:
                self.auth.logout(self.token)
                self.assertIsNone(self.auth.validate(self.token))
                self.assertFalse(outer.autocommit)
                raise RuntimeError("rollback")
        self.assertEqual(self.auth.validate(self.token), original)

    def test_snapshot_uses_transaction_and_does_not_publish_rejected_edits(self):
        from studio import org_store
        read = self.auth._session
        modes = []
        def observed(db, key):
            modes.append(db.autocommit)
            return read(db, key)
        def budget():
            reply = self.service.handle("snapshot",{},self.token,None,"")
            self.assertEqual(reply.status_code,200)
            return json.loads(reply.body)["usage"]["budget"]
        with patch.object(self.auth, "_session", side_effect=observed):
            self.assertIsNotNone(self.auth.validate(self.token))
            initial = budget()
            with self.assertRaisesRegex(RuntimeError, "rollback"):
                with self.pool.connection():
                    with org_store.database(self.service.swarm.db_path, write=True) as db:
                        db.execute("UPDATE org_control SET budget=%s", (initial+1,))
                    self.assertEqual(budget(),initial+1)
                    raise RuntimeError("rollback")
            self.assertEqual(budget(),initial)
            self.assertEqual(modes,[True,False,False,False])
