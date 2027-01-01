"""Private history does not rescan the retained selection ledger per note."""
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase

from tests.agent_fixture import operator_directory
from studio import agent_recall, agent_store
from studio.agent import Agent


NOW = 1_800_000_000
N = 2400
STATES = ("queued", "shared", "withdrawing", "withdrawn", "held")


class HistoryScale:
    def seed(self):
        with self.agent.store(write=True) as db:
            db.executemany("INSERT INTO memories(id,text,provenance,created) VALUES(?,?,?,?)", (
                (f"note-{i}", f"Build review {i}: " + ("Amber compiler failed." if i % 7 == 0 else "Cedar documentation ready."),
                 "personal", NOW + i // 2) for i in range(N)))
            db.executemany("INSERT INTO selected VALUES(?,?,?,?,?,?,?,?,?)", (
                (f"operation-{i}", "memory", f"note-{i * 2}", agent_store.digest([i]), "fixture", 1,
                 STATES[i % len(STATES)], "", NOW + i // 2) for i in range(N // 2)))
            # Any earlier withdrawal for this note must win even if another
            # operation is queued on a different workspace.
            db.execute("INSERT INTO selected VALUES(?,?,?,?,?,?,?,?,?)", (
                "second-workspace", "memory", "note-0", agent_store.digest([0]), "other-fixture", 1,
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
            db.execute("INSERT INTO selected VALUES(?,?,?,?,?,?,?,?,?)", (
                "withdraw-after-page", "memory", key, agent_store.digest(key), "fixture", 1,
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
                db.execute("INSERT INTO selected VALUES(?,?,?,?,?,?,?,?,?)", (
                    "invalid", "memory", None, agent_store.digest([]), "fixture", 1,
                    "withdrawn", "", NOW))
        self.agent.export(archive)
        clone = Agent.restore(self.root / "restored", archive)
        with self.assertRaisesRegex(ValueError, "Reopen"):
            clone.history("Amber compiler", cursor=before["cursor"])
        restored = clone.history("Amber compiler")["personal"]
        for _ in range(2):
            original_cursor = before.pop("cursor")
            restored_cursor = restored.pop("cursor")
            self.assertEqual(restored, before)
            before, _ = self.read("Amber compiler", cursor=original_cursor)
            restored = clone.history("Amber compiler", cursor=restored_cursor)["personal"]
        with clone.store() as db:
            self.assertIsNone(agent_recall.open_local_record(db, "note-0"))
            self.assertIsNone(agent_recall.open_local_record(db, "note-4"))
            self.assertIsNotNone(agent_recall.open_local_record(db, "note-2"))


class SQLiteHistory(HistoryScale, TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.agent = Agent.create(self.root / "worker", "Memory review")


class HostedHistory(HistoryScale, TestCase):
    def setUp(self):
        from studio.agent_store import Slot
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.directory = operator_directory(self)
        self.agent = Agent.create(Slot(self.directory, "worker", os.urandom(32)), "Memory review")
