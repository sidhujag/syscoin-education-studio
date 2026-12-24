"""The owner rail preserves the existing index's ordering and title authority."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import sqlite3

from studio import org_chat as chat, org_conversations as rail, org_store as store
from tests import test_empty_archives, test_org_group_sources
from tests import seeded_roster


class Conversations(TestCase):
    now = 1800000000

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "workspace.sqlite"
        seeded_roster.init(self.path, self.now)

    def room(self, db, title):
        return chat.change(db, self.now, dict(action="create_group", title=title,
                           members=["engineering","marketing"]))["group_id"]

    def test_ties_empty_and_posted_rooms_match_index_across_pages(self):
        with store.database(self.path, write=True) as db:
            self.assertEqual(rail.page(db), dict(channels=[], before=None, recent=[]))
            for i in range(158):
                room = self.room(db, f"Room {i}")
                if i % 3:
                    chat.post(db, self.now + i % 2, dict(group_id=room, revision=1, body="Private words"),
                              actor="engineering", answer=True)
        with store.database(self.path) as db:
            rows = [r for page in (1,2) for r in chat.index(db, self.now, kind="group", page=page)["items"]]
            expected = [dict(id=r["id"], title=r["title"], updated_at=r["created_at"]) for r in rows]
            result = rail.page(db)
            seen = list(result["channels"])
            while result["before"]:
                self.assertEqual(len(result["channels"]), 48)
                result = rail.page(db, before=result["before"])
                seen.extend(result["channels"])
                self.assertLessEqual(len(seen), len(expected))
            self.assertEqual(seen, expected)
            self.assertEqual(len(seen), 158)

    def test_search_matches_visible_normalized_titles_and_cursor_survives_new_activity(self):
        with store.database(self.path, write=True) as db:
            for i in range(49):
                self.room(db, f"Straße · Café {i}")
            for i in range(60):
                self.room(db, f"Unrelated {i}")
            first = rail.page(db, search="STRASSE · Cafe\u0301")
            self.assertEqual(len(first["channels"]), 48)
            self.assertTrue(first["before"])
            self.room(db, "Strasse · Cafe newcomer")
        with store.database(self.path) as db:
            last = rail.page(db, before=first["before"], search="  straße  ·  Cafe ")
            self.assertEqual([r["title"] for r in last["channels"]], ["Straße · Café 0"])
            self.assertIsNone(last["before"])
            for invalid in (True, 0, [], "x"*999, "_"*34, first["before"][:-1],
                            first["before"][:-1]+"!", first["before"]):
                with self.assertRaises(ValueError):
                    rail.page(db, before=invalid, search="Unrelated")
            for invalid in (None, True, {}, "x"*129):
                with self.assertRaises(ValueError):
                    rail.page(db, search=invalid)

    def test_recent_active_contacts_only_without_private_text(self):
        with store.database(self.path, write=True) as db:
            for i in range(55):
                actor = f"helper-{i}"
                db.execute("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,created_at) VALUES(?,'coordinator','studio','staff',?,
                    'Research','Global','','',?)""",(actor, actor, self.now))
                store.event(db, self.now, actor, "owner", "Private report", "private@example.invalid")
            db.execute("UPDATE org_members SET active=0,retired_at=? WHERE id='helper-54'", (self.now,))
            store.event(db, self.now, "owner", "message", "Private", "private@example.invalid", peer="marketing")
            store.event(db, self.now, "engineering", "handoff", "Pair", "Private", peer="marketing")
            store.event(db, self.now-1, "coordinator", "owner", "Earlier", "Private")
            expected = ["marketing", *[f"helper-{i}" for i in range(53,6,-1)]]
            self.assertEqual(rail.page(db, search="private"),
                             dict(channels=[], before=None, recent=expected))

    def test_history_size_does_not_drive_navigation_work(self):
        with store.database(self.path, write=True) as db:
            self.room(db, "Engineering")
            db.executemany("""INSERT INTO org_events(member_id,kind,title,body,created_at)
                   VALUES('engineering',?,'Report','Never preview this',?)""",
                   (("group" if i%2 else "owner", self.now+i) for i in range(10000)))
            db.execute("""INSERT INTO org_chat_log(event_id,thread)
                   SELECT id,CASE WHEN kind='group' THEN 'group:1' ELSE 'dm:engineering' END
                   FROM org_events WHERE member_id='engineering' ORDER BY id""")
        with store.database(self.path) as db:
            steps = []
            reads = set()
            def authorize(action, table, column, *_):
                if action == sqlite3.SQLITE_READ:
                    reads.add((table, column))
                return sqlite3.SQLITE_OK
            db.set_authorizer(authorize)
            db.set_progress_handler(lambda: steps.append(1), 100)
            try:
                self.assertEqual(rail.page(db), dict(before=None, recent=["engineering"],
                    channels=[dict(id=1, title="Engineering", updated_at=self.now+9999)]))
            finally:
                db.set_progress_handler(None, 0)
                db.set_authorizer(None)
            self.assertLess(len(steps), 200)
            self.assertTrue(reads.isdisjoint({("org_events","body"), ("org_events","title"),
                                             ("org_members","personality"), ("org_people","address")}))

    def test_dirty_summary_uses_current_event_times_until_upgrade(self):
        with store.database(self.path, write=True) as db:
            room = self.room(db, "Clock")
            for i in range(2):
                chat.post(db, self.now+i, dict(group_id=room, revision=1, body=f"Post {i}"),
                          actor="engineering", answer=True)
            db.execute("UPDATE org_events SET created_at=? WHERE body='Post 0'", (self.now+5,))
            self.assertEqual(rail.page(db)["channels"][0]["updated_at"], self.now+5)
        seeded_roster.init(self.path, self.now+10)
        with store.database(self.path) as db:
            self.assertEqual(rail.page(db)["channels"][0]["updated_at"], self.now+5)


class NavigationVisibility(TestCase):
    def test_archive_restore_conclusion_new_message_and_trash(self):
        f = test_empty_archives.EmptyArchives()
        self.addCleanup(f.doCleanups)
        f.setUp()
        def listed():
            with f.db() as db:
                return [r["id"] for r in rail.page(db)["channels"]]
        room = f.rooms.room()
        f.rooms.decide(room, "community-spanish")
        f.rooms.decide(room, "spanish-examples")
        self.assertTrue(f.rooms.status(room)["concluded"])
        self.assertEqual(listed(), [room])
        f.archive(room)
        self.assertEqual(listed(), [])
        f.rooms.decide(room, "owner", "restore_group")
        self.assertEqual(listed(), [room])
        f.archive(room)
        f.f.stop()
        panel = f.info()["empty_archives"]
        deleted = f.submit(archives=panel["digest"], all=True)["deleted"]
        self.assertEqual(listed(), [])
        f.submit(restore=deleted)
        self.assertEqual(listed(), [])
        f.f.owner_action("group_message", group_id=room, revision=2, body="Reopen here.")
        self.assertEqual(listed(), [room])

    def test_source_withdrawal_masks_title_before_search(self):
        f = test_org_group_sources.GroupSources()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.launch(test_org_group_sources.room())
        with store.database(f.f.path) as db:
            self.assertEqual(len(rail.page(db, search="Result")["channels"]), 1)
        f.correct()
        with store.database(f.f.path) as db:
            self.assertEqual(rail.page(db, search="Result")["channels"], [])
            item, = rail.page(db, search="source on hold")["channels"]
            self.assertEqual(item["title"], "Group #1 · source on hold")
