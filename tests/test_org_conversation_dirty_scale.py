"""Dirty channel metadata must only revisit those rooms' original posts."""
from contextlib import contextmanager
import json
import os
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import cloud, org_chat, org_discussions, org_store as store
from tests import test_agent_chat, test_org_group_sources


def _owner(path):
    # Real owner authorization and dispatch; only the fixture session is
    # synthetic. No external identity service or live message transport.
    service = cloud.Service.__new__(cloud.Service)
    service.swarm = SimpleNamespace(db_path=path)
    people = {role: SimpleNamespace(role=role) for role in ("owner", "viewer")}
    service.identity = SimpleNamespace(validate=lambda session: people.get(session))
    return service


def _read(service, data=None):
    ticks = []
    database = store.database

    @contextmanager
    def counted(path, write=False):
        with database(path, write=write) as db:
            assert not write
            changes = db.total_changes
            schema = db.execute("PRAGMA schema_version").fetchone()[0]
            db.set_progress_handler(lambda: ticks.append(1) or 0, 100)
            try:
                yield db
            finally:
                db.set_progress_handler(None, 0)
                assert db.total_changes == changes
                assert db.execute("PRAGMA schema_version").fetchone()[0] == schema

    with patch.object(store, "database", counted):
        reply = service.handle("conversations", data or {}, "owner", None, "")
    assert reply.status_code == 200
    return reply.body, len(ticks)


class DirtyNavigation(TestCase):
    def exercise(self, postgres):
        cls = test_agent_chat.PostgresChannels if postgres else test_agent_chat.Channels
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
            row = dict(db.execute("SELECT * FROM org_events WHERE id=?", (event,)).fetchone())
            fields = [k for k in row if k != "id"]
            base = db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            # Ordinary retained group post shapes, in ID order. Each event's
            # timestamp is older than the real latest current post time.
            db.executemany(f"INSERT INTO org_events({','.join(fields)}) VALUES({','.join('?' for _ in fields)})",
                (tuple(dict(row, body=f"Retained report {i}", created_at=team.now-i-1)[k] for k in fields)
                 for i in range(12000)))
            db.execute("INSERT INTO org_chat_log(event_id,thread) SELECT id,? FROM org_events WHERE id>? ORDER BY id",
                       (f"group:{active}", base))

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
                self.assertEqual([r[0] for r in db.execute(
                    "SELECT thread FROM org_discussion_rooms WHERE dirty=1")], [f"group:{ident}"])

        def unchanged():
            for data, (packet, clean) in (({}, expected), (cursor, expected_next), (search, expected_search)):
                value, work = _read(service, data)
                self.assertEqual(value, packet)
                self.assertLess(work, clean + 50)

        # First stale planner image, then mature ANALYZE, using real owner
        # Trash/Restore transactions. Each leaves only that archive dirty.
        for i, ident in enumerate(archives):
            if i:
                with team.db() as db:
                    org_discussions.upgrade(db)
                    db.execute("ANALYZE")
                    self.assertTrue(org_discussions.indexed(db))
                # ANALYZE can change the clean plan too. Keep the same gate
                # against a clean read of this exact planner image.
                refreshed = [_read(service, data) for data in ({}, cursor, search)]
                self.assertEqual([value for value, _ in refreshed],
                                 [value for value, _ in (expected, expected_next, expected_search)])
                expected, expected_next, expected_search = refreshed
            panel = cleanup({})["empty_archives"]
            key, = [r["key"] for r in panel["rows"] if r["group_id"] == ident]
            receipt = cleanup(dict(archives=panel["digest"], selected=[key]))
            self.assertEqual(receipt["count"], 1)
            dirty(ident)
            unchanged()
            dirty(ident)  # No read-time repair or migration.
            self.assertEqual(cleanup(dict(restore=receipt["deleted"])), {"restored": True})
            dirty(ident)
            unchanged()

        # A retained clock correction can dirty a busy active room. Its
        # original timestamp, not the stale index or latest ID's timestamp,
        # still determines order, and old indexless reads agree exactly.
        with team.db() as db:
            db.execute("UPDATE org_events SET created_at=? WHERE id=?", (team.now+5, event))
        corrected, dense = _read(service)
        top = json.loads(corrected)["channels"][0]
        self.assertEqual((top["id"], top["updated_at"]), (active, team.now+5))
        self.assertLess(dense, 1500)
        corrected_next = dict(before=json.loads(corrected)["before"])
        later = _read(service, corrected_next)[0]
        corrected_search = _read(service, search)[0]
        def drop_heads():
            with team.db() as db:
                for name, in db.execute("""SELECT name FROM sqlite_master WHERE type='trigger'
                                            AND name LIKE 'org_discussion_%'""").fetchall():
                    db.execute(f"DROP TRIGGER {name}")
                db.execute("DROP TABLE org_discussion_rooms")
                db.execute("DROP TABLE org_discussion_posts")

        drop_heads()
        self.assertEqual(_read(service)[0], corrected)
        self.assertEqual(_read(service, corrected_next)[0], later)
        self.assertEqual(_read(service, search)[0], corrected_search)
        with store.database(team.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_discussion_rooms'").fetchone())
        with team.db() as db:
            org_discussions.upgrade(db)
            # An older restored image can retain discussion heads while
            # missing the thread history index. Dirty many genuine rooms,
            # rather than multiplying whole-log scans for each such room.
            events = [event, other_event] + [org_chat.post(db, team.now, dict(
                group_id=ident, revision=1, body="Retained channel note."), passive=True)["event_id"] for ident in others]
            db.executemany("UPDATE org_events SET created_at=created_at+1 WHERE id=?", ((key,) for key in events))
            db.execute("DROP INDEX org_chat_history")
            db.execute("ANALYZE")
        with store.database(team.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_discussion_rooms WHERE dirty=1").fetchone()[0], 52)
            self.assertFalse(db.execute("SELECT 1 FROM pragma_index_list('org_chat_log') WHERE name='org_chat_history'").fetchone())
        indexless = _read(service)
        pages = ({}, dict(before=json.loads(indexless[0])["before"]), search)
        indexless_pages = [indexless, *(_read(service, data) for data in pages[1:])]
        drop_heads()
        for data, (packet, work) in zip(pages, indexless_pages):
            grouped, baseline = _read(service, data)
            self.assertEqual(grouped, packet)
            self.assertLess(work, baseline + 50)

    def test_dirty_archive_does_not_scan_current_room_history(self):
        self.exercise(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
    def test_dirty_archive_does_not_scan_current_room_history_postgres(self):
        self.exercise(True)

    def source(self, postgres):
        fixture = test_org_group_sources.GroupSources()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.launch(test_org_group_sources.room())
        path = fixture.f.path
        if postgres:
            from studio import pg_workspace
            from tests.pg_fixture import pg_pool
            pool = self.enterContext(pg_pool())
            with patch.object(pg_workspace, "_initial_image", return_value=path.read_bytes()):
                path = pg_workspace.Workspace(pool, None)
        service = _owner(path)
        self.assertEqual(len(json.loads(_read(service, dict(search="Result"))[0])["channels"]), 1)
        from studio import org_knowledge
        with store.database(path, write=True) as db:
            org_knowledge.supersede(db, fixture.source, now=fixture.f.now+1, title="Correction",
                                    body="Red v12 failed verification.", source="Second trial")
            db.execute("""UPDATE org_events SET created_at=created_at+1
                WHERE id IN (SELECT event FROM org_group_titles WHERE room=1)""")
        with store.database(path) as db:
            self.assertFalse(org_discussions.indexed(db))
        self.assertEqual(json.loads(_read(service, dict(search="Result"))[0])["channels"], [])
        item, = json.loads(_read(service, dict(search="source on hold"))[0])["channels"]
        self.assertEqual(item["title"], "Group #1 · source on hold")

    def test_dirty_retained_source_title_still_masked(self):
        self.source(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
    def test_dirty_retained_source_title_still_masked_postgres(self):
        self.source(True)
