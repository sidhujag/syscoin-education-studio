"""Private history does not rescan the retained selection ledger per note."""
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from studio import agent_recall, agent_store
from studio.agent import Agent


NOW = 1_800_000_000
N = 2400
STATES = ("queued", "shared", "withdrawing", "withdrawn", "held")


class PageBudget(TestCase):
    def test_only_bounded_current_presentation_can_extend_the_original_content_budget(self):
        def size(page):
            return len(agent_store.encode(page).encode())
        rows=[dict(id=str(i),source="personal_mail",text="Review evidence.",pending=True) for i in range(6)]
        page=dict(items=rows,truncated=False,cursor="exact-cursor")
        rows[0]["text"]+="x"*(9000-size(page))
        self.assertEqual(size(page),9000)
        self.assertTrue(agent_recall._page_fits(page))
        current=dict(page,items=[dict(row,pending=False,source_status="reclassified") for row in rows])
        self.assertEqual(size(current),9192)
        self.assertTrue(agent_recall._page_fits(current))
        for changed in (dict(rows[0],text=rows[0]["text"]+"x"),
                        dict(rows[0],text=rows[0]["text"]+"x",source_status="reclassified"),
                        dict(rows[0],source_status="unrecognized"),
                        dict(rows[0],claimed_sender="Additional attribution"),
                        dict(rows[0],pending="false")):
            with self.subTest(field=next(k for k in changed if changed[k]!=rows[0].get(k))):
                self.assertGreater(size(dict(page,items=[changed,*rows[1:]])),9000)
                self.assertFalse(agent_recall._page_fits(dict(page,items=[changed,*rows[1:]])))
        current["items"][0]["text"]+="x"
        self.assertEqual(size(current),9193)
        self.assertFalse(agent_recall._page_fits(current))
        # A larger manual results limit still cannot grow the absolute cap.
        seven=dict(page,items=[*rows,dict(rows[-1],id="7")])
        seven["items"][0]=dict(seven["items"][0],text=rows[0]["text"][:-(size(seven)-9000)])
        self.assertEqual(size(seven),9000)
        self.assertTrue(agent_recall._page_fits(seven))
        labelled=dict(seven,items=[dict(row,pending=False,source_status="reclassified") for row in seven["items"]])
        self.assertEqual(size(labelled),9224)
        self.assertFalse(agent_recall._page_fits(labelled))

    def test_exact_open_plain_content_still_has_original_byte_limit(self):
        with TemporaryDirectory() as directory:
            a=Agent.create(Path(directory)/"budget","Worker")
            key=a.remember("Original evidence.")
            selector=dict(query="",cursor="",open=[key])
            with a.store() as db:
                seed=agent_recall.model_page(db,a,selector)
            padding=9000-len(agent_store.encode(seed).encode())
            content="Original evidence."+("Evidence. "*((padding+9)//10))[:padding]
            full=a.remember(content)
            excess=a.remember(content+"x")
            with a.store() as db:
                selector["open"]=[full]
                page,pin=agent_recall.capture_page(db,a,selector)
                self.assertEqual(len(agent_store.encode(page).encode()),9000)
                self.assertEqual(agent_recall.restore_page(db,a,selector,pin),page)
                selector["open"]=[excess]
                self.assertEqual(agent_recall.model_page(db,a,selector),dict(items=[],truncated=True))


class HistoryScale:
    def seed(self):
        with self.agent.store(write=True) as db:
            db.executemany("INSERT INTO memories VALUES(?,?,?,?)", (
                (f"note-{i}", f"Build review {i}: " + ("Amber compiler failed." if i % 7 == 0 else "Cedar documentation ready."),
                 "personal", NOW + i // 2) for i in range(N)))
            db.executemany("INSERT INTO selected VALUES(?,?,?,?,?,?,?,?,?,?)", (
                (f"operation-{i}", "memory", f"note-{i * 2}", 0, agent_store.digest([i]), "fixture", 1,
                 STATES[i % len(STATES)], "", NOW + i // 2) for i in range(N // 2)))
            # Any earlier withdrawal for this note must win even if another
            # operation is queued on a different workspace.
            db.execute("INSERT INTO selected VALUES(?,?,?,?,?,?,?,?,?,?)", (
                "second-workspace", "memory", "note-0", 0, agent_store.digest([0]), "other-fixture", 1,
                "withdrawn", "", NOW))

    @staticmethod
    def eligible(i):
        return bool(i and (i % 2 or STATES[(i // 2) % len(STATES)] not in ("withdrawing", "withdrawn")))

    def read(self, query, *, cursor=""):
        with self.agent.store() as db:
            db.execute("PRAGMA query_only=ON")
            ticks = []
            db.set_progress_handler(lambda: ticks.append(1) or 0, 100)
            try:
                page = agent_recall.page(db, query, limit=10, agent=self.agent, cursor=cursor)
            finally:
                db.set_progress_handler(None, 0)
            return page, len(ticks)

    def test_history_pages_stay_bounded_with_retained_selections(self):
        self.seed()
        for query, match in (("", lambda i: True), ("Amber compiler", lambda i: i % 7 == 0),
                             ("Cedar", lambda i: i % 7 != 0), ("Unrelated", lambda i: False)):
            with self.subTest(query=query):
                eligible = [f"note-{i}" for i in reversed(range(N)) if self.eligible(i) and match(i)]
                page, work = self.read(query)
                self.assertEqual([row["id"] for row in page["items"]], eligible[:10])
                self.assertEqual(self.agent.history(query)["personal"], page)
                self.assertLess(work, 3000)  # old correlated scan exceeds 150k callbacks
                if len(eligible) > 10:
                    next_page, work = self.read(query, cursor=page["cursor"])
                    self.assertEqual([row["id"] for row in next_page["items"]], eligible[10:20])
                    self.assertLess(work, 3000)
                else:
                    self.assertFalse(page["truncated"])
        with self.agent.store() as db:
            db.execute("PRAGMA query_only=ON")
            for i in (0, 2, 4, 6, 8, N - 1):
                self.assertEqual(bool(agent_recall.open_local_record(db, f"note-{i}")), self.eligible(i))
            selector = dict(query="Amber compiler", cursor="", open=[])
            page, pin = agent_recall.capture_page(db, self.agent, selector)
            self.assertEqual(agent_recall.restore_page(db, self.agent, selector, pin), page)
            key = page["items"][0]["id"]
        with self.agent.store(write=True) as db:
            db.execute("INSERT INTO selected VALUES(?,?,?,?,?,?,?,?,?,?)", (
                "withdraw-after-page", "memory", key, 0, agent_store.digest(key), "fixture", 1,
                "withdrawing", "", NOW))
        with self.agent.store() as db:
            with self.assertRaises(ValueError):
                agent_recall.restore_page(db, self.agent, selector, pin)
            self.assertIsNone(agent_recall.open_local_record(db, key))

    def test_portable_notes_keep_selection_visibility_and_nonnull_refs(self):
        self.seed()
        archive = self.root / "personal.json"
        before, _ = self.read("Amber compiler")
        with self.agent.store(write=True) as db:
            ref = next(row for row in db.execute("PRAGMA table_info(selected)") if row["name"] == "ref")
            self.assertTrue(ref["notnull"])
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO selected VALUES(?,?,?,?,?,?,?,?,?,?)", (
                    "invalid", "memory", None, 0, agent_store.digest([]), "fixture", 1,
                    "withdrawn", "", NOW))
        self.agent.export(archive)
        clone = Agent.restore(self.root / "restored", archive)
        self.assertEqual(clone.history("Amber compiler")["personal"], before)
        with clone.store() as db:
            self.assertIsNone(agent_recall.open_local_record(db, "note-0"))
            self.assertIsNone(agent_recall.open_local_record(db, "note-4"))
            self.assertIsNotNone(agent_recall.open_local_record(db, "note-2"))


class SQLiteHistory(HistoryScale, TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.agent = Agent.create(self.root / "worker", "Memory review")


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use a disposable PostgreSQL server")
class PostgresHistory(HistoryScale, TestCase):
    def setUp(self):
        from studio.agent_postgres import Postgres
        from tests.pg_fixture import pg_pool
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.pool = self.enterContext(pg_pool())
        self.agent = Agent.create(Postgres(self.pool, "worker", os.urandom(32)), "Memory review")
