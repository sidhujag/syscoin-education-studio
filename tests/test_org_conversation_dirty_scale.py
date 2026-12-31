"""Dirty channel metadata must only revisit those rooms' original posts."""
from contextlib import contextmanager
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud, org_chat, org_discussions, org_store as store
from tests import test_agent_chat
from tests.native_signed_checks import measured, relations, schema, assert_read_only


def _owner(path):
    # Real owner authorization and dispatch; only the fixture session is
    # synthetic. No external identity service or live message transport.
    service = cloud.Service.__new__(cloud.Service)
    service.swarm = SimpleNamespace(db_path=path)
    people = {role: SimpleNamespace(role=role) for role in ("owner", "viewer")}
    service.pool = path.pool

    def confirm(session, expected, pg, *, fresh):
        return (people.get(session) is expected is people["owner"] and not fresh
                and service.pool.local.connection is pg and pg.info.transaction_status.name == "INTRANS")

    service.identity = SimpleNamespace(validate=people.get, confirm_owner_commit=confirm)
    return service


def _read(service, data=None):
    ticks = []
    database = store.database

    @contextmanager
    def counted(path, write=False):
        with database(path, write=write) as db:
            assert not write
            before=schema(db)
            sql=[]
            with measured(db,work=ticks,sql=sql,streams=True):
                yield db
            assert_read_only(sql)
            assert schema(db)==before

    with patch.object(store, "database", counted):
        reply = service.handle("conversations", data or {}, "owner", None, "")
    assert reply.status_code == 200
    return reply.body, sum(ticks)


class DirtyNavigation(TestCase):
    def exercise(self, *, analyze):
        cls = test_agent_chat.Channels
        fixture = cls("test_archive_survives_departures_and_restore_requires_fresh_audience")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        team = fixture.team
        service = _owner(team.path)
        for session, status in (("anonymous", 401), ("viewer", 403)):
            self.assertEqual(service.handle("conversations", {}, session, None, "").status_code, status)

        def room(title, operation):
            ident = fixture.ada.chat.create(title, operation=operation)["group_id"]
            fixture.join(ident, fixture.ada, fixture.bob, operation + "-join")
            post = fixture.ada.chat.post(fixture.ada.chat.get(ident), "For reference only.",
                                         operation=operation + "-post")["event_id"]
            return ident, post

        active, event = room("Active reports", "rail-active")
        _, other_event = room("Another current channel", "rail-other")
        archives = [room(f"Archived note {i}", f"rail-archive-{i}")[0] for i in (1, 2)]
        for ident in archives:
            fixture.owner_group(ident, "archive_group")

        def cleanup(data):
            reply = service.handle("cleanup", data, "owner", None, "")
            self.assertEqual(reply.status_code, 200, reply.body)
            return json.loads(reply.body)

        with team.db() as db:
            others = [org_chat.change(db, team.now-30, dict(action="create_group", title=f"Other channel {i}",
                                members=[fixture.ids["Ada"], fixture.ids["Bob"]]))["group_id"] for i in range(50)]
            row = dict(db.execute("SELECT * FROM org_events WHERE id=%s", (event,)).fetchone())
            fields = [k for k in row if k != "id"]
            base = db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            # Ordinary retained group post shapes, in ID order. Each event's
            # timestamp is older than the real latest current post time.
            db.executemany(f"INSERT INTO org_events({','.join(fields)}) VALUES({','.join('%s' for _ in fields)})",
                (tuple(dict(row, body=f"Retained report {i}", created_at=team.now-i-1)[k] for k in fields)
                 for i in range(12000)))
            db.execute("INSERT INTO org_chat_log(event_id,thread) SELECT id,%s FROM org_events WHERE id>%s ORDER BY id",
                       (f"group:{active}", base))

        # Each planner image starts with clean room indexes. Restore and
        # Trash leave current invalidations in place across all later reads.
        if analyze:
            with team.db() as db:
                db.execute("ANALYZE")
        with store.database(team.path) as db:
            self.assertTrue(org_discussions.indexed(db))
        expected = _read(service)
        first = json.loads(expected[0])
        self.assertTrue(first["before"])
        cursor = dict(before=first["before"])
        search = dict(search="ACTIVE")
        expected_next = _read(service, cursor)
        expected_search = _read(service, search)
        self.assertEqual([r["id"] for r in json.loads(expected_search[0])["channels"]], [active])

        def dirty(ident):
            with store.database(team.path) as db:
                self.assertCountEqual([r[0] for r in db.execute(
                    "SELECT thread FROM org_discussion_rooms WHERE dirty=1")],
                    [f"group:{ident}"])

        def unchanged():
            for data, (packet, clean) in (({}, expected), (cursor, expected_next), (search, expected_search)):
                value, work = _read(service, data)
                self.assertEqual(value, packet)
                self.assertLess(work, clean + 50)

        ident = archives[0]
        panel = cleanup({})["empty_archives"]
        key, = [r["key"] for r in panel["rows"] if r["group_id"] == ident]
        receipt = cleanup(dict(archives=panel["digest"], selected=[key]))
        self.assertEqual(receipt["count"], 1)
        dirty(ident)
        unchanged()
        dirty(ident)  # No read-time repair.
        self.assertEqual(cleanup(dict(restore=receipt["deleted"])), {"restored": True})
        dirty(ident)
        unchanged()


        # A retained clock correction can dirty a busy active room. Its
        # original timestamp, not the stale index or latest ID's timestamp,
        # still determines order, including across subsequent corrections.
        with team.db() as db:
            db.execute("UPDATE org_events SET created_at=%s WHERE id=%s", (team.now+5, event))
        corrected, dense = _read(service)
        top = json.loads(corrected)["channels"][0]
        self.assertEqual((top["id"], top["updated_at"]), (active, team.now+5))
        self.assertLess(dense, 1500)
        corrected_next = dict(before=json.loads(corrected)["before"])
        later = _read(service, corrected_next)[0]
        corrected_search = _read(service, search)[0]
        self.assertEqual(_read(service)[0], corrected)
        self.assertEqual(_read(service, corrected_next)[0], later)
        self.assertEqual(_read(service, search)[0], corrected_search)
        with team.db() as db:
            events = [event, other_event] + [org_chat.post(db, team.now, dict(
                group_id=ident, revision=1, body="Retained channel note."), passive=True)["event_id"] for ident in others]
            db.execute("ANALYZE")
        first = _read(service)
        pages = ({}, dict(before=json.loads(first[0])["before"]), search)
        indexed = [first, *(_read(service, data) for data in pages[1:])]
        with team.db() as db:
            # Change ancestry metadata without changing the visible packet.
            db.executemany("UPDATE org_events SET created_at=created_at WHERE id=%s", ((key,) for key in events))
            db.execute("ANALYZE")
        with store.database(team.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_discussion_rooms WHERE dirty=1").fetchone()[0],
                             len(events)+1)
            self.assertIn("org_chat_history",relations(db,"i"))
        for data, (packet, _) in zip(pages, indexed):
            current, work = _read(service, data)
            self.assertEqual(current, packet)
            self.assertLess(work,1500)

    def test_dirty_archive_does_not_scan_current_room_history(self):
        self.exercise(analyze=False)

    def test_dirty_archive_after_analyze(self):
        self.exercise(analyze=True)
