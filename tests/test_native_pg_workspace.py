"""Native PG foundation transaction tests; no provider or non-loopback database.

The migration is staged. This module initially exercises the real Workspace
entry point with the roster/core schema before the other native domain
installers are composed. Remove the bootstrap patch when the whole schema
is native; the transaction assertions remain unchanged.
"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import patch

from psycopg import errors, sql

from studio import cloud_updates, org_roster, org_store, pg_workspace
from tests.pg_fixture import pg_pool


def core(db, _sources):
    org_store.install_core(db)
    org_store.seed_core(db, 100)


class NativeWorkspace(TestCase):
    def setUp(self):
        self.pool = self.enterContext(pg_pool())
        self.bootstrap = self.enterContext(patch.object(pg_workspace, "_bootstrap", wraps=core))
        self.enterContext(patch.object(pg_workspace.org_updates, "watch", return_value=None))
        self.enterContext(patch("studio.org_guide_catalog.upgrade"))

    def workspace(self):
        return pg_workspace.Workspace(self.pool, None)

    def test_concurrent_fresh_seed_is_one_native_schema(self):
        ready = Barrier(4)
        def start(_):
            ready.wait(10)
            return self.workspace()
        with ThreadPoolExecutor(max_workers=4) as workers:
            workspaces = list(workers.map(start, range(4)))
        self.bootstrap.assert_called_once()
        for workspace in workspaces:
            with workspace.org_database() as db:
                row = db.execute("SELECT id,name FROM org_members").fetchone()
                self.assertEqual(tuple(row), ("coordinator", "Awaiting coordinator"))
                self.assertEqual(dict(row), {"id":"coordinator", "name":"Awaiting coordinator"})
                self.assertEqual(row["ID"], row[0])
                self.assertEqual(db.execute("SELECT count(*) FROM org_members").fetchone()[0], 1)
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0], "on")
        with self.pool.connection() as pg:
            self.assertIsNone(pg.execute("SELECT to_regclass('studio_block')").fetchone()[0])
            self.assertEqual(pg.execute("SELECT count(*) FROM org_control").fetchone()[0], 1)

    def test_actual_native_revision_noop_and_outer_rollback(self):
        w = self.workspace()
        self.assertEqual(w.revision(), 1)
        with w.org_database(write=True) as db:
            db.execute("UPDATE org_control SET budget=%s", (17,))
            key = org_roster.add(db, "coordinator", "staff", "İpek", "Scientist", "Global", 101)
        self.assertEqual(w.revision(), 2)
        with w.org_database(write=True) as db:
            db.execute("UPDATE org_control SET budget=17")
        self.assertEqual(w.revision(), 2)
        with self.assertRaisesRegex(RuntimeError, "abort"):
            with self.pool.connection():
                with w.org_database(write=True) as db:
                    db.execute("UPDATE org_control SET budget=29")
                    db.execute("INSERT INTO org_receipts VALUES(%s,%s,%s,%s)", ("r","d","{}",100))
                with w.org_database() as db:
                    self.assertEqual(org_store.settings(db)["budget"],29)
                raise RuntimeError("abort")
        self.assertEqual(w.revision(), 2)
        with self.workspace().org_database() as db:
            self.assertEqual(org_store.settings(db)["budget"], 17)
            self.assertEqual(db.execute("SELECT name FROM org_members WHERE id=%s",(key,)).fetchone()[0], "İpek")
            self.assertIsNone(db.execute("SELECT 1 FROM org_receipts").fetchone())

    def test_read_only_server_rejects_write_even_inside_existing_writer(self):
        w = self.workspace()
        with self.assertRaises(errors.ReadOnlySqlTransaction):
            with w.org_database() as db:
                db.execute("UPDATE org_control SET budget=9")
        with self.pool.connection() as pg:
            with w.org_database(write=True) as db:
                db.execute("UPDATE org_control SET budget=8")
                with self.assertRaises(errors.ReadOnlySqlTransaction):
                    with w.org_database() as read:
                        self.assertEqual(read.execute("SHOW transaction_read_only").fetchone()[0], "on")
                        self.assertEqual(org_store.settings(read)["budget"], 8)
                        read.execute("""WITH edited AS (UPDATE org_control SET budget=9 RETURNING budget)
                            SELECT budget FROM edited""")
                self.assertEqual(pg.execute("SHOW transaction_read_only").fetchone()[0], "off")
                self.assertEqual(org_store.settings(db)["budget"], 8)
                db.execute("UPDATE org_control SET budget=11")
        with w.org_database() as db:
            self.assertEqual(org_store.settings(db)["budget"], 11)
        self.assertEqual(w.revision(), 2)

    def test_portal_session_checkout_is_already_server_read_only(self):
        w = self.workspace()
        with self.pool.portal_read():
            with self.pool.connection() as pg:
                self.assertEqual(pg.execute("SHOW transaction_read_only").fetchone()[0], "on")
            with w.org_database() as db:
                self.assertEqual(org_store.settings(db)["budget"], 0)
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0], "on")
        with self.pool.connection() as pg:
            self.assertEqual(pg.execute("SHOW transaction_read_only").fetchone()[0], "off")

    def test_overlapping_writer_aborts_without_receipt_or_revision(self):
        w = self.workspace()
        with self.assertRaisesRegex(RuntimeError, "Overlapping"):
            with w.org_database(write=True) as db:
                db.execute("UPDATE org_control SET budget=3")
                with w.org_database(write=True):
                    self.fail("A nested writer must be refused")
        self.assertEqual(w.revision(),1)
        with w.org_database() as db:
            self.assertEqual(org_store.settings(db)["budget"],0)

    def test_shared_reader_holds_actual_writer_lock_until_scope_exit(self):
        w = self.workspace()
        starting = Event()
        pid = []
        def write():
            with self.pool.connection() as pg:
                pid.append(pg.info.backend_pid)
                starting.set()
                with w.org_database(write=True) as db:
                    db.execute("UPDATE org_control SET budget=7")
        with ThreadPoolExecutor(max_workers=1) as worker:
            with w.org_database() as db:
                pending = worker.submit(write)
                self.assertTrue(starting.wait(5))
                deadline = monotonic()+5
                while monotonic()<deadline:
                    with self.pool._connections.connection() as observer:
                        waiting = observer.execute("""SELECT 1 FROM pg_locks WHERE pid=%s
                            AND locktype='advisory' AND NOT granted""",(pid[0],)).fetchone()
                    if waiting:
                        break
                    sleep(.01)
                self.assertTrue(waiting, "Writer must actually wait on the shared advisory lock")
                self.assertEqual(org_store.settings(db)["budget"],0)
            pending.result(timeout=5)
        with w.org_database() as db:
            self.assertEqual(org_store.settings(db)["budget"],7)

    def test_notification_and_receipt_commit_together(self):
        w = self.workspace()
        topic = cloud_updates._topic(w.record_namespace)
        target = cloud_updates._target(w.record_namespace, None, "work")
        with self.pool.listener() as listener:
            listener.execute(sql.SQL("LISTEN {}").format(sql.Identifier(topic)))
            with self.assertRaisesRegex(RuntimeError, "abort"):
                with self.pool.connection() as pg:
                    with w.org_database(write=True) as db:
                        db.execute("INSERT INTO org_receipts VALUES(%s,%s,%s,%s)",("r","d","{}",100))
                        cloud_updates.publish(pg,w.record_namespace,"work",{})
                    raise RuntimeError("abort")
            self.assertEqual(list(listener.notifies(timeout=.05,stop_after=1)),[])
            with w.org_database() as db:
                self.assertIsNone(db.execute("SELECT 1 FROM org_receipts").fetchone())
            with self.pool.connection() as pg:
                with w.org_database(write=True) as db:
                    db.execute("INSERT INTO org_receipts VALUES(%s,%s,%s,%s)",("r","d","{}",100))
                    cloud_updates.publish(pg,w.record_namespace,"work",{})
            notifications=list(listener.notifies(timeout=2,stop_after=1))
            self.assertEqual([n.payload for n in notifications],[target])
            with w.org_database() as db:
                self.assertEqual(db.execute("SELECT response FROM org_receipts").fetchone()[0],"{}")
