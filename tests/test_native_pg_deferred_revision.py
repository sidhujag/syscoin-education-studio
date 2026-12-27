"""Actual outer commit revision ordering; no shared authority or provider bypass."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest import TestCase

from studio import pg_workspace, pg_org
from tests.pg_fixture import pg_pool


class DeferredRevision(TestCase):
    def setUp(self):
        self.pool=self.enterContext(pg_pool(shared=True))
        self.workspace=pg_workspace.Workspace(self.pool,None)

    def test_no_revision_row_lock_until_commit_and_ordered_increment(self):
        started, release=Event(), Event()
        def first():
            # Exercise the trigger directly, independently of the existing
            # coarse admission fence; no authorization is emulated here.
            with self.pool.connection() as pg:
                db=pg_org.Database(pg,write=True)
                db.execute("INSERT INTO org_receipts VALUES('a','a','{}',10)")
                started.set()
                self.assertTrue(release.wait(10))
        with ThreadPoolExecutor(max_workers=1) as workers:
            pending=workers.submit(first)
            try:
                self.assertTrue(started.wait(10))
                with self.pool.connection() as pg:
                    pg.execute("SET LOCAL lock_timeout='1s'")
                    pg.execute("INSERT INTO org_receipts VALUES('b','b','{}',10)")
                self.assertEqual(self.workspace.revision(),2)
            finally:
                release.set()
            pending.result(timeout=10)
        self.assertEqual(self.workspace.revision(),3)

    def test_savepoint_mode_and_noop(self):
        w=self.workspace
        with self.pool.connection() as pg:
            with w.org_database(write=True) as db:
                db.execute("UPDATE org_control SET budget=1")
                with db.transaction(force_rollback=True):
                    db.execute("UPDATE org_control SET budget=2")
            self.assertEqual(w.revision(),1)
            with w.org_database(write=True) as db:
                db.execute("UPDATE org_control SET budget=3")
        self.assertEqual(w.revision(),2)
        with w.org_database(write=True) as db:
            db.execute("UPDATE org_control SET budget=3")
            with db.transaction(force_rollback=True):
                db.execute("UPDATE org_control SET budget=4")
        self.assertEqual(w.revision(),2)
        with self.pool.connection() as pg:
            with w.org_database(write=True) as db:
                db.execute("UPDATE org_control SET budget=5")
                with db.transaction(force_rollback=True):
                    db.execute("SET CONSTRAINTS ALL IMMEDIATE")
                    self.assertEqual(w.revision(),3)
                self.assertEqual(w.revision(),2)
                db.execute("UPDATE org_control SET budget=6")
        self.assertEqual(w.revision(),3)
