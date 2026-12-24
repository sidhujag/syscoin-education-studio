"""Keep overview and DM reads independent of unrelated chat history."""
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from studio import cloud_briefing, cloud_view, org_chat, org_discussions, org_store as store
from tests import seeded_roster


class ViewIndexes(TestCase):
    now = 1800000000
    indexes = ("org_activity_member", "org_activity_feed", "org_chat_returned", "org_chat_question")

    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "workspace.sqlite"
        seeded_roster.init(self.path, self.now)
        with store.database(self.path, write=True) as db:
            self.shared = store.event(db, self.now-1, "engineering", "progress", "Started")
            # A progress report may instead be a private answer.
            private = store.event(db, self.now, "engineering", "progress", "Private")
            db.execute("INSERT INTO org_chat_log VALUES(?, 'dm:engineering', 1)", (private,))
            ask = store.event(db, self.now, "owner", "message", "", "Update?", peer="engineering")
            reply = store.event(db, self.now, "engineering", "owner", "", "Sent.")
            db.execute("INSERT INTO org_chat_answers VALUES(?,?)", (reply, ask))
            self.before = store.event(db, self.now, "engineering", "returned", "", "Try later.", reply_to=reply)
            org_chat.seen(db, dict(thread="dm:engineering", through=reply))

    def read(self):
        with store.database(self.path) as db:
            swarm = SimpleNamespace(db_path=SimpleNamespace(org_database=lambda write=False: nullcontext(db)))
            steps = []
            db.set_progress_handler(lambda: steps.append(1), 100)
            try:
                data = cloud_view.snapshot(swarm, self.now, owner=True)
                page = cloud_briefing.conversation(swarm, "dm:engineering", self.before)
            finally:
                db.set_progress_handler(None, 0)
        self.assertEqual([r["id"] for r in data["activity"]], [self.shared])
        member = next(m for m in data["members"] if m["id"] == "engineering")
        self.assertEqual(member["last_at"], self.now-1)
        self.assertIn("Try later.", page["items"][-1]["body"])
        return (data, page), len(steps)

    def test_old_page_and_last_shared_update_skip_later_private_exchanges(self):
        original, small = self.read()
        with store.database(self.path, write=True) as db:
            db.executemany("""INSERT INTO org_events(member_id,peer_id,kind,title,body,created_at)
                VALUES(?,?,?,'','More',?)""",
                ((actor, peer, kind, self.now) for _ in range(5000)
                 for actor, peer, kind in (("owner", "engineering", "message"), ("engineering", None, "owner"))))
            db.execute("""INSERT INTO org_chat_log(event_id,thread)
                SELECT id,'dm:engineering' FROM org_events WHERE id>?""", (self.before,))
            db.execute("""INSERT INTO org_chat_answers SELECT id,id-1 FROM org_events
                WHERE kind='owner' AND id>?""", (self.before,))
            last = db.execute("SELECT max(event_id) FROM org_chat_log").fetchone()[0]
            org_chat.seen(db, dict(thread="dm:engineering", through=last))
        after, large = self.read()
        self.assertEqual(after, original)
        self.assertLess(large, small+100)

    def test_upgrade_existing_workspace_is_transactional_and_repeatable(self):
        with store.database(self.path, write=True) as db:
            for name in self.indexes:
                db.execute("DROP INDEX " + name)
        original, _ = self.read()
        with store.database(self.path, write=True) as db:
            def schema():
                return db.execute("PRAGMA schema_version").fetchone()[0]
            before = schema()
            db.execute("SAVEPOINT first_write")
            org_discussions.upgrade(db)
            self.assertGreater(schema(), before)
            db.execute("ROLLBACK TO first_write")
            self.assertEqual(schema(), before)
            org_discussions.upgrade(db)
            version = schema()
            org_discussions.upgrade(db)
            self.assertEqual(schema(), version)
        self.assertEqual(self.read()[0], original)
        seeded_roster.init(self.path, self.now)
        self.assertEqual(self.read()[0], original)
