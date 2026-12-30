"""Native media preview withdrawal/read fencing, no providers or user data."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic, sleep
from unittest import TestCase
from uuid import uuid4

from studio import cloud_media, org_arrival_media, org_store
from studio.agent_store import digest
from tests.native_pg_fixture import native_workspace


class MediaFence(TestCase):
    def setUp(self):
        self.workspace = self.enterContext(native_workspace("founder"))
        with self.workspace.org_database(write=True) as db:
            self.event = org_store.event(db,100,"owner","message","Fixture","Synthetic preview")
        self.asset = uuid4()
        self.preview = b"\xff\xd8\xffsynthetic-private-preview\xff\xd9"
        with self.workspace.pool.connection() as pg:
            pg.execute("""INSERT INTO studio_media(id,mime,size,preview,event_id,position)
                            VALUES(%s,'image/jpeg',4096,%s,%s,0)""",
                       (self.asset,self.preview,self.event))
        self.remove = dict(id=str(self.asset),event_id=self.event,confirm=True)

    def await_advisory(self, label, blocked):
        # Witness genuine server lock wait, never assume that a timed sleep
        # means a concurrent operation tried to reach the fenced byte read.
        until = monotonic() + 5
        while monotonic() < until:
            with self.workspace.pool.connection() as pg:
                waiting = pg.execute("""SELECT 1 FROM pg_stat_activity
                    WHERE application_name=%s AND wait_event_type='Lock' AND wait_event='advisory'""",
                    (label,)).fetchone()
            if waiting:
                self.assertFalse(blocked.done())
                return
            self.assertFalse(blocked.done(), "Operation finished without waiting for the media fence")
            sleep(.01)
        self.fail("The actual PostgreSQL advisory lock wait was not observed")

    def assert_retired_preview(self, reader, db, rows):
        # Removal keeps the exact event/slot reservation as a tombstone.
        # It cannot return the previous preview or masquerade as a live file.
        self.assertEqual([(event,slot,mime,size,bytes(preview)) for event,slot,mime,size,preview in rows],
                         [(self.event,0,"image/jpeg",0,b"")])
        for history in (False,True):
            item = {"id":self.event}
            view = org_arrival_media.Previews(reader, {"event":self.event,"preview":0})
            view._bind(db,{self.event:item},{self.event},enabled=True,history=history)
            self.assertIsNone(view.preview)
            expected = {"id":self.event}
            if history:
                expected["media_revision"] = digest([0])
            self.assertEqual(item,expected)

    def test_read_fence_waits_for_existing_preview_then_removal_retires_it(self):
        read_ready, release = Event(), Event()
        def read():
            with self.workspace.org_database(current_media=True) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                self.assertEqual(db.execute("SHOW transaction_isolation").fetchone()[0],"read committed")
                rows=org_arrival_media._rows(self.workspace,[self.event])
                read_ready.set()
                self.assertTrue(release.wait(10))
                return rows
        def remove():
            with self.workspace.pool.connection() as pg:
                pg.execute("SET LOCAL application_name='fixture-media-remove'")
                return cloud_media.remove(pg,self.remove)
        with ThreadPoolExecutor(max_workers=2) as workers:
            first=workers.submit(read)
            try:
                self.assertTrue(read_ready.wait(5))
                later=workers.submit(remove)
                self.await_advisory("fixture-media-remove",later)
            finally:
                release.set()
            self.assertEqual(bytes(first.result(timeout=5)[0][-1]),self.preview)
            self.assertEqual(later.result(timeout=5),{"ok":True})
        with self.workspace.org_database(current_media=True) as db:
            self.assert_retired_preview(self.workspace,db,org_arrival_media._rows(self.workspace,[self.event]))

    def test_read_after_waiting_for_retirement_does_not_recover_old_snapshot(self):
        self._read_after_waiting_for_retirement(self.workspace)

    def test_repeatable_read_default_cannot_recover_removed_preview(self):
        from psycopg.conninfo import make_conninfo
        from studio import pg_workspace
        from studio.pg_store import Pool
        with self.workspace.pool.connection() as pg:
            schema, = pg.execute("SELECT current_schema()").fetchone()
        # A genuine new PostgreSQL session defaults to repeatable read.
        dsn = make_conninfo(self.workspace.pool.fixture_dsn,
                            options=f"-csearch_path={schema} -cdefault_transaction_isolation=repeatable\\ read")
        pool = Pool(dsn,shared=True)
        self.addCleanup(pool.close)
        reader = pg_workspace.Workspace(pool)
        with pool.connection() as pg:
            self.assertEqual(pg.execute("SHOW default_transaction_isolation").fetchone()[0],"repeatable read")
        with reader.org_database() as db:
            self.assertEqual(db.execute("SHOW transaction_isolation").fetchone()[0],"repeatable read")
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
        self._read_after_waiting_for_retirement(reader)

    def _read_after_waiting_for_retirement(self, reader):
        removed, release = Event(), Event()
        def remove():
            with self.workspace.pool.connection() as pg:
                result=cloud_media.remove(pg,self.remove)
                removed.set()
                self.assertTrue(release.wait(10))
                return result
        def read():
            with reader.org_database(current_media=True) as db:
                # An earlier unrelated query deliberately establishes the
                # reader before it can enter the actual attachment fence.
                db.execute("SELECT 1")
                db.execute("SET LOCAL application_name='fixture-media-read'")
                rows=org_arrival_media._rows(reader,[self.event])
                self.assert_retired_preview(reader,db,rows)
                isolation=db.execute("SHOW transaction_isolation").fetchone()[0]
                read_only=db.execute("SHOW transaction_read_only").fetchone()[0]
                return rows,isolation,read_only
        with ThreadPoolExecutor(max_workers=2) as workers:
            first=workers.submit(remove)
            try:
                self.assertTrue(removed.wait(5))
                later=workers.submit(read)
                self.await_advisory("fixture-media-read",later)
            finally:
                release.set()
            self.assertEqual(first.result(timeout=5),{"ok":True})
            rows,isolation,read_only=later.result(timeout=5)
            self.assertEqual(rows,[(self.event,0,"image/jpeg",0,b"")])
            self.assertEqual(isolation,"read committed")
            self.assertEqual(read_only,"on")
