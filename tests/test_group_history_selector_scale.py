"""Exact current group identity chooses the indexed membership before title search."""
from unittest import TestCase

from studio import org_agent_history as history, org_chat_cleanup, org_store as store
from tests import test_agent_chat as fixture
from tests.native_signed_checks import advance_identity, measured, schema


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
            ticks = []
            with measured(db,work=ticks):
                result = history.page(db,f.team.now,f.ids["Bob"],"",group=group,wire=wire)
            return result,sum(ticks)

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
            db.executemany("INSERT INTO org_chat_groups(id,title,creator,created_at) VALUES(%s,%s,%s,%s)",
                [(base+i+1,f"Other authorized room {i}",f.ids["Ada"],f.team.now) for i in range(2000)])
            advance_identity(db,"org_chat_groups")
            db.executemany("INSERT INTO org_chat_members VALUES(%s,%s,0,0)",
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
            before_schema = schema(db)
            self.assertEqual(history.page(db,f.team.now,f.ids["Bob"],"",group=str(room),wire=True),small)
            self.assertEqual(schema(db),before_schema)
            db.execute("ROLLBACK TO old")
            db.execute("RELEASE old")

    def test_broad_history_skips_empty_current_membership_intervals(self):
        f = self.f
        actor = f.ids["Bob"]
        room, first = self.room("Selected channel", "broad-first")
        second = f.ada.chat.post(f.ada.chat.get(room), "Second observation.",
                                 operation="broad-second")["event_id"]
        old_room, previous = self.room("Earlier stay", "broad-previous")
        f.bob.chat.leave(f.bob.chat.get(old_room), operation="broad-leave")
        f.join(old_room, f.ada, f.bob, "broad-rejoin")
        hidden_room, hidden = self.room("Unjoined room", "broad-hidden", join=False)
        f.join(hidden_room, f.ada, f.cam, "broad-hidden-cam")
        hidden = f.ada.chat.post(f.ada.chat.get(hidden_room), "Hidden observation.",
                                 operation="broad-never-joined")["event_id"]

        def sample():
            with store.database(f.team.path) as db:
                who = db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",
                                 (actor,)).fetchone()
                reads = (
                    lambda: history.page(db, f.team.now, actor, "", wire=True),
                    lambda: history.page(db, f.team.now, actor, "", before=second, wire=True),
                    lambda: history.events(db, f.team.now, who, dict(after=0, limit=20)),
                    lambda: history.events(db, f.team.now, who, dict(after=first, limit=20)),
                    lambda: history.events(db, f.team.now, who, dict(after=hidden, limit=20)),
                )
                result = []
                for read in reads:
                    sql = []
                    with measured(db, sql=sql):
                        value = read()
                    result.append((value, sum("%(stream_thread)s" in q for q in sql)))
                return result

        baseline = sample()
        self.assertEqual([r["id"] for r in baseline[0][0]["items"] if r["kind"] == "group"], [second, first])
        self.assertEqual([r["id"] for r in baseline[1][0]["items"] if r["kind"] == "group"], [first])
        self.assertTrue({first, second}.issubset({r["id"] for r in baseline[2][0]["events"]}))
        self.assertNotIn(first, {r["id"] for r in baseline[3][0]["events"]})
        for result, _ in baseline:
            self.assertFalse({previous, hidden}.intersection(r["id"] for r in result.get("items", result.get("events", []))))
        self.assertEqual(f.bob.history(), baseline[0][0])
        self.assertEqual(f.bob.events(after=0), baseline[2][0])

        with f.team.db() as db:
            base = db.execute("SELECT max(id) FROM org_chat_groups").fetchone()[0]
            db.executemany("INSERT INTO org_chat_groups(id,title,creator,created_at) VALUES(%s,%s,%s,%s)",
                [(base+i+1, f"Empty current room {i}", f.ids["Ada"], f.team.now) for i in range(2000)])
            advance_identity(db, "org_chat_groups")
            db.executemany("INSERT INTO org_chat_members VALUES(%s,%s,0,0)",
                           [(base+i+1, actor) for i in range(2000)])
        large = sample()
        self.assertEqual([r for r,_ in large], [r for r,_ in baseline])
        self.assertEqual([n for _,n in large], [n for _,n in baseline])
        print("BROAD_CURRENT_GROUP_STREAMS", [n for _,n in baseline], [n for _,n in large], flush=True)
        self.assertEqual(f.bob.history(), baseline[0][0])
        self.assertEqual(f.bob.events(after=0), baseline[2][0])

    def test_exact_group_source_rejects_noncanonical_thread_spelling(self):
        f=self.f
        room,event=self.room("Canonical room","canonical")
        with f.team.db() as db:
            app=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed' ORDER BY id DESC LIMIT 1",
                           (f.ids["Ada"],)).fetchone()
            original=history.own_post(db,f.team.now,app,event,"group")
            self.assertEqual(original["id"],event)
            for thread in ("group:0"+str(room),"group:+"+str(room),"group: "+str(room),"group:99999999999999999999"):
                with self.subTest(thread=thread):
                    db.execute("SAVEPOINT malformed")
                    try:
                        db.execute("UPDATE org_chat_log SET thread=%s WHERE event_id=%s",(thread,event))
                        self.assertIsNone(history.own_post(db,f.team.now,app,event,"group"))
                    finally:
                        db.execute("ROLLBACK TO malformed")
                        db.execute("RELEASE malformed")
            self.assertEqual(history.own_post(db,f.team.now,app,event,"group"),original)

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
