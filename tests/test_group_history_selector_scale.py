"""Exact current group identity chooses the indexed membership before title search."""
import os
from unittest import TestCase, skipUnless

from studio import org_agent_history as history, org_chat_cleanup, org_store as store
from tests import test_agent_chat as fixture


class Selection:
    def setUp(self):
        self.f = f = self.fixture()
        self.addCleanup(f.doCleanups)
        f.setUp()

    def room(self, title, operation, *, sender=None, join=True):
        f = self.f
        sender = sender or f.ada
        room = sender.chat.create(title,operation=operation)["group_id"]
        if join:
            f.join(room,sender,f.bob,operation+"-join")
            event = sender.chat.post(sender.chat.get(room),"Example "+operation,
                                     operation=operation+"-post")["event_id"]
        else:
            event = None
        return room,event

    def read(self, group, *, wire=True):
        f = self.f
        with store.database(f.team.path) as db:
            db.execute("PRAGMA query_only=ON")
            ticks = []
            db.set_progress_handler(lambda:ticks.append(1) or 0,100)
            try:
                result = history.page(db,f.team.now,f.ids["Bob"],"",group=group,wire=wire)
            finally:
                db.set_progress_handler(None,0)
            return result,len(ticks)

    def ids(self, group, *, wire=True):
        result,_ = self.read(group,wire=wire)
        if wire:
            self.assertEqual(self.f.bob.history(group=group),result)
        return [row["id"] for row in result["items"]]

    def test_exact_id_history_ignores_unrelated_current_joined_titles(self):
        f = self.f
        room,event = self.room("Selected channel","selected")
        small,work = self.read(str(room))
        self.assertEqual([item["id"] for item in small["items"]],[event])
        self.assertEqual(self.f.bob.history(group=str(room)),small)
        with f.team.db() as db:
            base = db.execute("SELECT max(id) FROM org_chat_groups").fetchone()[0]
            # Simulate a long-running actor with other valid joined channels,
            # preserving the actual membership relation and title projection.
            db.executemany("INSERT INTO org_chat_groups(id,title,creator,created_at) VALUES(?,?,?,?)",
                [(base+i+1,f"Other authorized room {i}",f.ids["Ada"],f.team.now) for i in range(2000)])
            db.executemany("INSERT INTO org_chat_members VALUES(?,?,0,0)",
                [(base+i+1,f.ids["Bob"]) for i in range(2000)])
        after,large = self.read(str(room))
        self.assertEqual(after,small)
        self.assertLessEqual(large,work+25)
        self.assertEqual(self.f.bob.history(group=str(room)),small)
        self.assertEqual(self.ids("Selected channel"),[event])
        self.assertEqual(self.ids("No such channel"),[])
        with f.team.db() as db:
            db.execute("SAVEPOINT old")
            db.execute("DROP INDEX org_my_groups")
            schema = db.execute("PRAGMA schema_version").fetchone()[0]
            self.assertEqual(history.page(db,f.team.now,f.ids["Bob"],"",group=str(room),wire=True),small)
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],schema)
            db.execute("ROLLBACK TO old")
            db.execute("RELEASE old")

    def test_exact_id_precedes_title_but_ineligible_id_uses_original_title_fallback(self):
        f = self.f
        room,event = self.room("Selected channel","selected")
        _,alias_event = self.room(str(room),"numeric-alias")
        dup = f.bob.chat.create(str(room),operation="duplicate")["group_id"]
        f.join(dup,f.bob,f.ada,"duplicate-join")
        self.assertEqual(self.ids(str(room)),[event])
        f.bob.chat.leave(f.bob.chat.get(room),operation="leave-selected")
        self.assertEqual(self.ids(str(room)),[])  # two eligible title aliases
        f.bob.chat.leave(f.bob.chat.get(dup),operation="leave-duplicate")
        self.assertEqual(self.ids(str(room)),[alias_event])
        f.join(room,f.ada,f.bob,"rejoin-selected")
        self.assertEqual(self.ids(str(room)),[])  # exact ID wins; no new stay posts yet
        fresh = f.ada.chat.post(f.ada.chat.get(room),"New stay.",operation="selected-fresh")["event_id"]
        self.assertEqual(self.ids(str(room)),[fresh])
        with f.team.db() as db:
            org_chat_cleanup._trash(db,f.team.now,"selected-close",[room],[fresh],{})
        self.assertEqual(self.ids(str(room)),[alias_event])
        _,missing_event = self.room("000001","noncanonical-title")
        self.assertEqual(self.ids("000001"),[missing_event])
        _,huge_event = self.room("9999999999999999999","overflow-title")
        self.assertEqual(self.ids("9999999999999999999"),[huge_event])
        other,_ = self.room("Not admitted","nonmember",join=False)
        _,other_event = self.room(str(other),"nonmember-alias")
        self.assertEqual(self.ids(str(other)),[other_event])

        unsafe,unsafe_event = self.room("Private release room","private-title")
        _,fallback_event = self.room(str(unsafe),"alternate-title")
        self.assertEqual(self.ids(str(unsafe)),[unsafe_event])
        # The stricter model context must not let an ineligible exact title
        # override a deliberately eligible different room's numeric alias.
        self.assertEqual(self.ids(str(unsafe),wire=False),[fallback_event])
        self.assertEqual(self.ids("Private release room",wire=False),[])


class Native(Selection,TestCase):
    fixture=fixture.Channels


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use an isolated PostgreSQL workspace.")
class Postgres(Selection,TestCase):
    fixture=fixture.PostgresChannels
