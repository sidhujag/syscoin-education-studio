"""The owner rail preserves the existing index's ordering and title authority."""
from unittest import TestCase
from unittest.mock import patch
import re

from studio import org_chat as chat, org_conversations as rail, org_store as store
from tests import test_empty_archives, test_org_group_sources
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace
from tests.native_signed_checks import measured,assert_read_only


class Conversations(TestCase):
    now = 1800000000

    def setUp(self):
        self.path=seeded_roster.init(self,self.now)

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
            def page(before=None):
                returned = []
                execute = type(db).execute
                def observe(scope, query, params=None):
                    result = execute(scope, query, params)
                    if isinstance(query, str) and query.startswith("WITH heads AS ("):
                        returned.append(result.rowcount)
                    return result
                with patch.object(type(db), "execute", observe):
                    result = rail.page(db, before=before)
                # The native client cursor receives only this page and one
                # lookahead, rather than all unseen channel heads.
                self.assertEqual(returned, [len(result["channels"])+int(bool(result["before"]))])
                return result
            result = page()
            seen = list(result["channels"])
            while result["before"]:
                self.assertEqual(len(result["channels"]), 48)
                result = page(result["before"])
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
                    personality,interests,created_at) VALUES(%s,'coordinator','studio','staff',%s,
                    'Research','Global','','',%s)""",(actor, actor, self.now))
                store.event(db, self.now, actor, "owner", "Private report", "private@example.invalid")
            db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id='helper-54'", (self.now,))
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
                   VALUES('engineering',%s,'Report','Never preview this',%s)""",
                   (("group" if i%2 else "owner", self.now+i) for i in range(10000)))
            db.execute("""INSERT INTO org_chat_log(event_id,thread)
                   SELECT id,CASE WHEN kind='group' THEN 'group:1' ELSE 'dm:engineering' END
                   FROM org_events WHERE member_id='engineering' ORDER BY id""")
        with store.database(self.path) as db:
            work,queries=[],[]
            with measured(db,work=work,sql=queries):
                self.assertEqual(rail.page(db),dict(before=None,recent=["engineering"],
                    channels=[dict(id=1,title="Engineering",updated_at=self.now+9999)]))
            assert_read_only(queries)
            self.assertLess(sum(work),200)
            for query in queries:
                self.assertIsNone(re.search(r"\b(?:e|org_events)\.(?:body|title)\b|\b(?:m|org_members)\.personality\b|\borg_people\.address\b|SELECT\s+\*\s+FROM\s+org_events",query,re.I),query)

    def test_navigation_time_tracks_exact_group_links_and_rollbacks(self):
        from studio import org_discussions
        with store.database(self.path, write=True) as db:
            room, other = self.room(db,"Clock"), self.room(db,"Other")
            a,b = (chat.post(db,self.now+i,dict(group_id=room,revision=1,body=f"Post {i}"),
                           actor="engineering",answer=True)["event_id"] for i in range(2))
            direct=store.event(db,self.now,"owner","message","Private","Private",peer="marketing")
            def exact():
                self.assertEqual(db.execute("""SELECT count(*) FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
                    WHERE l.nav_stamp IS DISTINCT FROM
                    (CASE WHEN starts_with(l.thread,'group:') THEN e.created_at END)""").fetchone()[0],0)
                return {r["id"]:r["updated_at"] for r in rail.page(db)["channels"]}
            self.assertIsNone(db.execute("SELECT nav_stamp FROM org_chat_log WHERE event_id=%s",(direct,)).fetchone()[0])
            self.assertEqual(exact(),{room:self.now+1,other:self.now})
            # Correct the earlier ID upward, then the latest time downward.
            db.execute("UPDATE org_events SET created_at=%s WHERE id=%s",(self.now+9,a))
            self.assertFalse(org_discussions.indexed(db))
            self.assertEqual(exact()[room],self.now+9)
            db.execute("UPDATE org_events SET created_at=%s WHERE id=%s",(self.now,a))
            self.assertEqual(exact()[room],self.now+1)
            db.execute("SAVEPOINT undo_nav")
            db.execute("UPDATE org_chat_log SET thread=%s WHERE event_id=%s",(f"group:{other}",b))
            self.assertEqual(exact(),{room:self.now,other:self.now+1})
            db.execute("ROLLBACK TO undo_nav")
            db.execute("RELEASE undo_nav")
            self.assertEqual(exact(),{room:self.now+1,other:self.now})
            db.execute("UPDATE org_chat_log SET thread='trash:'||thread WHERE event_id=%s",(b,))
            self.assertEqual(exact()[room],self.now)
            db.execute("UPDATE org_events SET created_at=%s WHERE id=%s",(self.now+11,b))
            self.assertEqual(exact()[room],self.now)
            db.execute("UPDATE org_chat_log SET thread=substr(thread,7) WHERE event_id=%s",(b,))
            self.assertEqual(exact()[room],self.now+11)
        # The real next writer starts after deferred revision publication.
        with store.database(self.path, write=True) as db:
            org_discussions.upgrade(db)
            self.assertTrue(org_discussions.indexed(db))
            replacement=store.event(db,self.now,"engineering","group","Clock","Replacement")
            db.execute("UPDATE org_chat_log SET event_id=%s WHERE event_id=%s",(replacement,b))
            self.assertFalse(org_discussions.indexed(db))
            self.assertEqual(exact()[room],self.now)
            db.execute("DELETE FROM org_chat_log WHERE event_id=%s",(replacement,))
            self.assertEqual(exact()[room],self.now)
        cold=reopen_workspace(self,self.path)
        with store.database(cold) as db:
            self.assertEqual({r["id"]:r["updated_at"] for r in rail.page(db)["channels"]},
                             {room:self.now,other:self.now})
            self.assertEqual(db.execute("""SELECT count(*) FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
                WHERE l.nav_stamp IS DISTINCT FROM (CASE WHEN starts_with(l.thread,'group:') THEN e.created_at END)""").fetchone()[0],0)

    def test_dirty_summary_uses_current_event_times_until_upgrade(self):
        with store.database(self.path, write=True) as db:
            room = self.room(db, "Clock")
            for i in range(2):
                chat.post(db, self.now+i, dict(group_id=room, revision=1, body=f"Post {i}"),
                          actor="engineering", answer=True)
            db.execute("UPDATE org_events SET created_at=%s WHERE body='Post 0'", (self.now+5,))
            self.assertEqual(rail.page(db)["channels"][0]["updated_at"], self.now+5)
        cold=reopen_workspace(self,self.path)
        with store.database(cold) as db:
            self.assertEqual(rail.page(db)["channels"][0]["updated_at"],self.now+5)
        from studio import org_discussions
        with store.database(cold,write=True) as db:
            org_discussions.upgrade(db)
        with store.database(cold) as db:
            self.assertEqual(rail.page(db)["channels"][0]["updated_at"],self.now+5)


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
            self.assertEqual(rail.page(db)["channels"], [item])
