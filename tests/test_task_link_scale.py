"""Task links seek their exact event relationships, not settled route history."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from studio import org_discussions, org_replies, org_store as store, org_task_threads as threads
from tests import seeded_roster


NOW = 1800000000
N = 12000
INDEXES = ("org_event_reply", "org_chat_route_question", "org_chat_route_answer", "org_chat_route_report")


def indexes(db):
    return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='index'")} & set(INDEXES)


class LinkChecks:
    def fixture(self, db):
        base = db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
        db.execute("""WITH RECURSIVE n(i) AS (
                SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<?)
            INSERT INTO org_events(id,member_id,kind,title,body,created_at,reply_to)
            SELECT ?+i,'coordinator','handoff','Recorded route','Answer',?,
                CASE WHEN i BETWEEN ?+1 AND ? THEN ?+i-? END FROM n""",
            (4*N+1, base, NOW, 2*N, 3*N, base, 2*N))
        pending = base+4*N+1
        org_replies._save(db, pending, "coordinator", None, None)
        # The first routed post has all reverse keys, without a second
        # deployment or a write from some unrelated feature.
        self.assertEqual(indexes(db), set(INDEXES))
        db.execute("""WITH RECURSIVE n(i) AS (
                SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<?)
            INSERT INTO org_chat_routes(event,member,question,answer,report)
            SELECT ?+i,'coordinator',?+i,?+i,?+i FROM n""",
            (N, base, base+N, base+2*N, base+3*N))
        # Multiple members may share one event, and unresolved routes can
        # have NULL directions. Preserve the union, not just the first match.
        org_replies._save(db, base+1, "engineering", None, {"event": base+N+2})
        db.execute("""UPDATE org_chat_routes SET answer=?,
            report=NULL WHERE event=? AND member='engineering'""", (base+2*N+1, base+1))
        ids = {base+1, base+N+2, base+2*N+3, base+3*N+4, pending, pending+99}
        return base, pending, ids

    @staticmethod
    def read(db, ids, *, page):
        ticks = []
        db.set_progress_handler(lambda: ticks.append(1) or 0, 100)
        try:
            rows = threads._adjacent(db, threads._tables(db), ids, page=page)
        finally:
            db.set_progress_handler(None, 0)
        return dict(rows), len(ticks)

    def test_settled_links_are_indexed_on_first_write_and_after_legacy_reopen(self):
        with store.database(self.path, write=True) as db:
            base, pending, ids = self.fixture(db)
            # Model an existing deployment that has only the pending indexes.
            for index in INDEXES:
                db.execute(f"DROP INDEX {index}")
        with store.database(self.path) as db:
            db.execute("PRAGMA query_only=ON")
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
        with store.database(self.path) as db:
            self.assertEqual(indexes(db), set(INDEXES))
            new_page, page_work = self.read(db, ids, page=True)
            new_detail, detail_work = self.read(db, ids, page=False)
        self.assertEqual((new_page, new_detail), (old_page, old_detail))
        self.assertLess(page_work*10, old_page_work)
        self.assertLess(detail_work*10, old_detail_work)


class SQLiteLinks(LinkChecks, TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "workspace"
        seeded_roster.init(self.path, NOW)

    def reopen_writer(self):
        seeded_roster.init(self.path, NOW)


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable loopback PostgreSQL")
class PostgresLinks(LinkChecks, TestCase):
    def setUp(self):
        from tests.pg_fixture import pg_pool
        self.pool = self.enterContext(pg_pool())
        self.path = self.cold()

    def cold(self):
        from studio import pg_workspace
        with seeded_roster.workspace():
            return pg_workspace.Workspace(self.pool, None)

    def reopen_writer(self):
        self.path = self.cold()
        with store.database(self.path, write=True) as db:
            # Hosted writer upgrades the persisted SQLite image before any
            # caller state or notification can be committed.
            self.assertEqual(indexes(db), set(INDEXES))
        self.path = self.cold()
