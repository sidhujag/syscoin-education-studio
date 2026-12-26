"""Task links seek their exact event relationships, not settled route history."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from studio import org_discussions, org_replies, org_store as store, org_task_threads as threads
from tests import seeded_roster
from tests.native_pg_metrics import measure_reads
from tests.native_pg_fixture import reopen_workspace,SOURCES
from tests.native_signed_checks import advance_identity,assert_read_only


NOW = 1800000000
N = 12000
INDEXES = ("org_event_reply", "org_chat_route_question", "org_chat_route_answer", "org_chat_route_report")


def indexes(db):
    return {row[0] for row in db.execute("SELECT relname FROM pg_class WHERE relnamespace=current_schema()::regnamespace AND relkind='i'")} & set(INDEXES)


class LinkChecks:
    def fixture(self, db):
        base = db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
        db.execute("""INSERT INTO org_events(id,member_id,kind,title,body,created_at,reply_to)
            SELECT %s::bigint+i,'coordinator','handoff','Recorded route','Answer',%s,
                CASE WHEN i BETWEEN %s+1 AND %s THEN %s::bigint+i-%s END
            FROM generate_series(1,%s) AS n(i)""",
            (base,NOW,2*N,3*N,base,2*N,4*N+1))
        advance_identity(db,"org_events")
        pending = base+4*N+1
        org_replies._save(db, pending, "coordinator", None, None)
        # The first routed post has all reverse keys, without a second
        # deployment or a write from some unrelated feature.
        self.assertEqual(indexes(db), set(INDEXES))
        db.execute("""INSERT INTO org_chat_routes(event,member,question,answer,report)
            SELECT %s::bigint+i,'coordinator',%s::bigint+i,%s::bigint+i,%s::bigint+i
            FROM generate_series(1,%s) AS n(i)""",
            (base,base+N,base+2*N,base+3*N,N))
        # Multiple members may share one event, and unresolved routes can
        # have NULL directions. Preserve the union, not just the first match.
        org_replies._save(db, base+1, "engineering", None, {"event": base+N+2})
        db.execute("""UPDATE org_chat_routes SET answer=%s,
            report=NULL WHERE event=%s AND member='engineering'""", (base+2*N+1, base+1))
        ids = {base+1, base+N+2, base+2*N+3, base+3*N+4, pending, pending+99}
        return base, pending, ids

    @staticmethod
    def read(db, ids, *, page):
        with measure_reads() as work:
            rows = threads._adjacent(db, threads._tables(db), ids, page=page)
        assert_read_only(work.statements)
        return dict(rows),work.blocks

    def test_settled_links_are_indexed_on_first_write_and_after_legacy_reopen(self):
        with store.database(self.path, write=True) as db:
            base, pending, ids = self.fixture(db)
            # Model an existing deployment that has only the pending indexes.
            db.execute("SET CONSTRAINTS ALL IMMEDIATE")
            for index in INDEXES:
                db.execute(f"DROP INDEX {index}")
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertFalse(indexes(db))
            old_page, old_page_work = self.read(db, ids, page=True)
            old_detail, old_detail_work = self.read(db, ids, page=False)
            self.assertFalse(indexes(db))
        self.assertEqual(old_page[base+1],
            {base+1, base+N+1, base+N+2, base+2*N+1, base+3*N+1})
        self.assertEqual(old_page[pending], {pending})
        self.assertNotIn(pending+99, old_detail)
        self.assertGreater(old_page_work, 200)
        self.assertGreater(old_detail_work, 200)

        # Roll back an upgrade just as an aborted workspace edit must do.
        with self.assertRaisesRegex(RuntimeError, "abort"):
            with store.database(self.path, write=True) as db:
                org_discussions.upgrade(db)
                self.assertEqual(indexes(db), set(INDEXES))
                raise RuntimeError("abort")
        with store.database(self.path) as db:
            self.assertFalse(indexes(db))

        self.reopen_writer()
        with store.database(self.path,write=True) as db:
            # An ordinary native writer never performs a lazy repair.
            self.assertFalse(indexes(db))
        with store.database(self.path,write=True) as db:
            # Explicit synthetic repair tests the native installer only.
            org_discussions.upgrade(db)
        self.reopen_writer()
        with store.database(self.path) as db:
            self.assertEqual(indexes(db), set(INDEXES))
            new_page, page_work = self.read(db, ids, page=True)
            new_detail, detail_work = self.read(db, ids, page=False)
        self.assertEqual((new_page, new_detail), (old_page, old_detail))
        self.assertLess(page_work*10, old_page_work)
        self.assertLess(detail_work*10, old_detail_work)


class NativeLinks(LinkChecks, TestCase):
    def setUp(self):
        self.path=seeded_roster.init(self,NOW)

    def reopen_writer(self):
        from studio import pg_workspace
        self.path=pg_workspace.Workspace(self.path.pool,SOURCES)


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable loopback PostgreSQL")
class PostgresLinks(NativeLinks):
    def reopen_writer(self):
        previous=self.path
        self.path=reopen_workspace(self,previous)
        previous.pool.close()
