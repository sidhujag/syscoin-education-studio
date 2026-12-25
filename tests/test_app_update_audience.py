"""Only current destinations need card projection in an Apps update poll."""
from unittest import TestCase
from unittest.mock import patch

from studio import org_app_chat as chat
from tests import test_app_forms as forms


class UpdateAudience(TestCase):
    def setUp(self):
        self.fixture = forms.Forms()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.f = self.fixture.f
        self.worker = self.fixture.worker()
        self.actor = self.f.room.t.member
        self.human = self.f.room.actor
        self.subscribe(self.fixture.app)
        self.foreign = self.f.room.t.owner("create_group", title="Coordinator only",
                                          members=["coordinator"])["group_id"]
        self.foreign_group = dict(thread=f"group:{self.foreign}", root=0)
        self.foreign_dm = dict(thread="owner:coordinator", root=0)

    def subscribe(self, app):
        item = next(p for p in self.worker.catalog()["items"] if p["id"] == app["app"])
        self.worker.preferences(item, enabled=True, subscribed=True)
        item = next(p for p in self.f.api(dict(action="catalog"), "guest")["items"]
                    if p["id"] == app["app"])
        # Use the exact offered preference witness on catalog versions that
        # advertise one, rather than assuming a later grant is unchanged.
        proof = {k: item[k] for k in ("preference_stamp",) if k in item}
        self.f.api(dict(action="preferences", enabled=True, subscribed=True, **app, **proof), "guest")

    def publish(self, destination, request, app=None):
        data = dict(self.fixture.preview, destination=destination, **(app or {}))
        preview = self.f.api(data)
        return self.f.api(dict(data, action="share", mode="form", stamp=preview["stamp"],
                               request_id=request))["item"]["event"]

    def read(self, after=0):
        original, card = chat._page, chat._View.card
        self.projected = {}
        self.work = {}

        def measure(view, data):
            db = view.db
            changes = db.total_changes
            schema = db.execute("PRAGMA schema_version").fetchone()[0]
            examined, ticks, statements = [], [], []

            def project(obj, row, **kw):
                examined.append(row["event"])
                return card(obj, row, **kw)

            db.set_trace_callback(statements.append)
            db.set_progress_handler(lambda: ticks.append(1) or 0, 100)
            try:
                with patch.object(chat._View, "card", project):
                    result = original(view, data)
            finally:
                db.set_progress_handler(None, 0)
                db.set_trace_callback(None)
            self.assertEqual(db.total_changes, changes)
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0], schema)
            self.projected[view.actor] = examined
            self.work[view.actor] = (len(ticks), len(statements))
            return result

        with patch.object(chat, "_page", measure):
            return self.worker.updates(after=after), self.f.api(dict(action="updates", after=after), "guest")

    def ids(self, result):
        return [r["event"] for r in result["items"]]

    def test_current_stays_skip_repeated_hidden_updates_without_advancing_cursor(self):
        # No card store yet, and reading must not create one.
        for page in self.read():
            self.assertEqual(page, dict(items=[], after=0, more=False))
        with self.f.p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_app_cards'").fetchone())
        owner, = self.f.api(dict(action="catalog"))["items"]
        proof = {k: owner[k] for k in ("preference_stamp",) if k in owner}
        self.f.api(dict(action="preferences", subscribed=True, **self.fixture.app, **proof))

        first = self.publish(self.f.dest, "audience-share-first")
        worker, human = self.read()
        self.assertEqual(self.ids(worker), [first])
        self.assertEqual(self.ids(human), [first])
        after = worker["after"]
        self.assertEqual(human["after"], after)
        hidden = []
        for n in range(96):
            hidden.append(self.publish(self.foreign_dm if n % 2 else self.foreign_group,
                                       f"audience-hidden-{n:03d}"))
            if n in (23, 95):
                for page in self.read(after):
                    self.assertEqual(page, dict(items=[], after=after, more=False))
                self.assertEqual(self.projected, {self.actor: [], self.human: []})
        for page in self.read(after):
            self.assertEqual(page, dict(items=[], after=after, more=False))
        self.assertEqual(self.projected, {self.actor: [], self.human: []})
        print("APP_UPDATE_AUDIENCE", self.work, flush=True)
        owner_page = self.f.api(dict(action="updates", after=after))
        self.assertEqual(self.ids(owner_page), hidden[:12])
        self.assertTrue(owner_page["more"])

        # Older restored schemas need no write or optional membership index.
        with self.f.p.db() as db:
            db.execute("DROP INDEX org_my_groups")
            db.execute("DROP INDEX org_people_access")
        for page in self.read(after):
            self.assertEqual(page, dict(items=[], after=after, more=False))
        self.assertEqual(self.projected, {self.actor: [], self.human: []})
        with self.f.p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name IN ('org_my_groups','org_people_access')").fetchone())

        direct = self.publish(dict(thread="owner:" + self.actor, root=0), "audience-own-dm-01")
        visible = self.publish(self.f.dest, "audience-visible")
        worker, human = self.read(after)
        self.assertEqual(self.ids(worker), [direct, visible])
        self.assertEqual(self.ids(human), [visible])
        self.assertEqual(self.projected, {self.actor: [direct, visible], self.human: [visible]})

        # New membership cannot expose the earlier shared cards. A later
        # authorized post can appear, but a held post must still stay hidden.
        self.f.room.t.owner("add_group", group_id=self.foreign, revision=1, members=[self.actor])
        self.f.room.add(self.foreign, 2)
        fresh = self.publish(self.foreign_group, "audience-new-stay")
        with self.f.p.db() as db:
            db.execute("INSERT INTO org_held_events VALUES(?,?)", (visible, self.f.p.now + 60))
        worker, human = self.read(after)
        self.assertEqual(self.ids(worker), [direct, fresh])
        self.assertEqual(self.ids(human), [fresh])
        with self.f.p.db() as db:
            db.execute("DELETE FROM org_held_events WHERE event_id=?", (visible,))
        worker, human = self.read(after)
        self.assertEqual(self.ids(worker), [direct, visible, fresh])
        self.assertEqual(self.ids(human), [visible, fresh])
        dense_after = worker["after"]
        self.assertEqual(human["after"], dense_after)
        ids = [self.publish(self.f.dest, f"audience-dense-{n:03d}") for n in range(16)]
        worker, human = self.read(dense_after)
        for page in (worker, human):
            self.assertEqual(self.ids(page), ids[:12])
            self.assertTrue(page["more"])
        self.assertEqual(self.projected, {self.actor: ids[:13], self.human: ids[:13]})
        worker, human = self.read(worker["after"])
        for page in (worker, human):
            self.assertEqual(self.ids(page), ids[12:])
            self.assertFalse(page["more"])

        self.f.room.t.owner("remove_group", group_id=self.foreign, revision=3, members=[self.actor])
        self.f.room.change(self.foreign, 4, action="remove", id=self.human)
        for page in self.read(after):
            self.assertNotIn(fresh, self.ids(page))
        self.f.room.t.owner("add_group", group_id=self.foreign, revision=5, members=[self.actor])
        self.f.room.add(self.foreign, 6)
        rejoined = self.publish(self.foreign_group, "audience-rejoined")
        for page in self.read(worker["after"]):
            self.assertEqual(self.ids(page), [rejoined])
        self.f.discovery.assert_not_called()
        self.f.transport.assert_not_called()

    def test_different_follow_floors_keep_only_allowed_destinations(self):
        first = self.publish(self.f.dest, "audience-floor-first")
        self.publish(self.foreign_group, "audience-floor-hidden")
        # A second real installation follows only from this later cursor.
        other = dict(self.f.entry, id="other", name="Other finder", access=dict(self.f.entry["access"]))
        self.f.install(other)
        profile = next(p for p in self.f.api(dict(action="catalog"))["items"] if p["id"] == "other")
        target = dict(app=profile["id"], revision=profile["revision"])
        proof = {k: profile[k] for k in ("preference_stamp",) if k in profile}
        self.f.api(dict(action="preferences", enabled=True, **target, **proof))
        self.publish(self.f.dest, "audience-other-before-follow", target)
        self.subscribe(target)
        self.publish(self.foreign_dm, "audience-other-hidden", target)
        next_item = self.publish(self.f.dest, "audience-other-visible", target)
        for page in self.read():
            self.assertEqual(self.ids(page), [first, next_item])
            self.assertFalse(page["more"])
        self.assertEqual(self.projected, {self.actor: [first, next_item], self.human: [first, next_item]})
        self.f.discovery.assert_not_called()
        self.f.transport.assert_not_called()

    def test_sparse_update_seeks_one_room_without_materializing_all_current_stays(self):
        first = self.publish(self.f.dest, "audience-sparse-first")
        baseline = self.read()
        small = self.work.copy()
        self.assertTrue(all(self.ids(page) == [first] for page in baseline))
        # A long-lived workspace can have many still-joined, quiet rooms.
        # Seed valid current channel/membership rows using the same placed
        # actor, owner and verified participant; no extra post or app permission.
        with self.f.p.db() as db:
            start = db.execute("SELECT max(id) FROM org_chat_groups").fetchone()[0]
            floor = db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            rooms = range(start+1, start+12001)
            db.executemany("""INSERT INTO org_chat_groups(id,title,creator,created_at,revision)
                VALUES(?,?,'owner',?,2)""", ((room, f"Quiet channel {room}", self.f.p.now) for room in rooms))
            db.executemany("""INSERT INTO org_chat_members(group_id,member_id,joined_after,seen)
                VALUES(?,?,?,?)""", ((room, actor, floor, floor) for room in rooms
                                     for actor in ("coordinator", self.actor)))
            db.executemany("INSERT INTO org_people_channels VALUES(?,?,?)",
                           ((room, self.human, floor) for room in rooms))

        def bounded():
            self.assertEqual(self.read(), baseline)
            self.assertEqual(self.projected, {self.actor: [first], self.human: [first]})
            for actor in (self.actor, self.human):
                # Count real SQLite work, allowing small planner overhead,
                # not the linear cost of rebuilding the membership directory.
                self.assertLess(self.work[actor][0], small[actor][0]+100)

        bounded()
        with self.f.p.db() as db:
            db.execute("ANALYZE")
        bounded()
        with self.f.p.db() as db:
            db.execute("DROP INDEX org_my_groups")
            db.execute("DROP INDEX org_people_access")
        bounded()

        # A restored, noncanonical thread label must never gain authority
        # simply because its suffix casts to a currently joined room ID.
        # Existing publication writers do not produce these aliases.
        after = baseline[0]["after"]
        with self.f.p.db() as db:
            card = dict(db.execute("SELECT * FROM org_app_cards WHERE event=?", (first,)).fetchone())
            event = dict(db.execute("SELECT * FROM org_events WHERE id=?", (first,)).fetchone())
            event_fields = [key for key in event if key != "id"]
            card_fields = [key for key in card if key != "event"]
            room = self.f.room.room
            for i, alias in enumerate((f"group:0{room}", f"group:{room}tail", f"GROUP:{room}", f"group:{room}.0"), 1):
                copied = db.execute(f"INSERT INTO org_events({','.join(event_fields)}) VALUES({','.join('?' for _ in event_fields)})",
                                    tuple(event[key] for key in event_fields)).lastrowid
                db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(?,?)", (copied, alias))
                altered = dict(card, thread=alias, seq=after+i)
                db.execute(f"INSERT INTO org_app_cards(event,{','.join(card_fields)}) VALUES(?,{','.join('?' for _ in card_fields)})",
                           (copied, *(altered[key] for key in card_fields)))
        for page in self.read(after):
            self.assertEqual(page, dict(items=[], after=after, more=False))
        self.assertEqual(self.projected, {self.actor: [], self.human: []})
        self.f.discovery.assert_not_called()
        self.f.transport.assert_not_called()
