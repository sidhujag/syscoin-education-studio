"""Native PostgreSQL full workspace transaction and bootstrap regressions."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import patch

from psycopg import errors, sql

from studio import cloud_updates, org_roster, org_store, pg_workspace
from tests.pg_fixture import pg_pool



class NativeWorkspace(TestCase):
    def setUp(self):
        self.pool = self.enterContext(pg_pool())
        self.bootstrap = self.enterContext(patch.object(pg_workspace, "_bootstrap", wraps=pg_workspace._bootstrap))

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

    def test_read_snapshot_does_not_block_actual_writer(self):
        w=self.workspace()
        def write():
            with w.org_database(write=True) as db:
                db.execute("UPDATE org_control SET budget=7")
        with ThreadPoolExecutor(max_workers=1) as worker:
            with w.org_database() as db:
                self.assertEqual(org_store.settings(db)["budget"],0)
                self.assertEqual(db.execute("SHOW transaction_isolation").fetchone()[0],"repeatable read")
                worker.submit(write).result(timeout=5)
                self.assertEqual(org_store.settings(db)["budget"],0)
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

    def test_cold_native_reader_across_multiple_commits_and_rollback(self):
        from tests.native_pg_fixture import reopen_workspace
        w=self.workspace()
        cold=reopen_workspace(self,w)
        with w.org_database(write=True) as db:
            db.execute("UPDATE org_control SET budget=11")
            db.execute("INSERT INTO org_receipts VALUES(%s,%s,%s,%s)",("one","d1","{}",100))
        with self.assertRaises(InterruptedError):
            with w.org_database(write=True) as db:
                db.execute("UPDATE org_control SET budget=99")
                db.execute("INSERT INTO org_receipts VALUES(%s,%s,%s,%s)",("aborted","d2","{}",101))
                raise InterruptedError
        self.assertEqual(cold.revision(),2)
        for budget,key in ((12,"two"),(13,"three")):
            with w.org_database(write=True) as db:
                db.execute("UPDATE org_control SET budget=%s",(budget,))
                db.execute("INSERT INTO org_receipts VALUES(%s,%s,%s,%s)",(key,key,"{}",102))
        self.assertEqual(w.revision(),4)
        for reader in (cold,reopen_workspace(self,w)):
            with reader.org_database() as db:
                self.assertEqual(org_store.settings(db)["budget"],13)
                self.assertEqual(list(map(tuple,db.execute(
                    "SELECT request_id,digest FROM org_receipts ORDER BY request_id"))),
                    [("one","d1"),("three","three"),("two","two")])
            self.assertEqual(reader.revision(),4)

    def test_current_revision_poll_reads_only_one_native_revision(self):
        import psycopg
        w=self.workspace()
        execute=psycopg.Connection.execute
        queries=[]
        def observed(pg,query,*args,**kw):
            queries.append(str(query))
            return execute(pg,query,*args,**kw)
        with patch.object(psycopg.Connection,"execute",observed):
            self.assertEqual(w.revision(),1)
        semantic=[q for q in queries if "studio_workspace" in q]
        self.assertEqual(len(semantic),1)
        self.assertIn("revision",semantic[0])
        self.assertFalse(any("org_" in q or "studio_block" in q or
                             q.lstrip().upper().startswith(("INSERT","UPDATE","DELETE","CREATE","ALTER","DROP"))
                             for q in queries),queries)

    def test_independent_pools_keep_both_nonoverlapping_native_commits(self):
        from tests.native_pg_fixture import reopen_workspace
        w=self.workspace()
        other=reopen_workspace(self,w)
        ready=Barrier(2)
        def write(args):
            site,key=args
            ready.wait(10)
            with site.org_database(write=True) as db:
                db.execute("INSERT INTO org_receipts VALUES(%s,%s,%s,%s)",(key,key,"{}",100))
        with ThreadPoolExecutor(max_workers=2) as workers:
            list(workers.map(write,((w,"first"),(other,"second"))))
        cold=reopen_workspace(self,w)
        self.assertEqual(cold.revision(),3)
        with cold.org_database() as db:
            self.assertEqual(list(map(tuple,db.execute("SELECT request_id,digest FROM org_receipts ORDER BY request_id"))),
                             [("first","first"),("second","second")])
            self.assertFalse(db.table_exists("studio_block"))
