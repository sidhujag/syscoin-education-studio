"""Group status and reply scheduling seek open routes, not settled invitations."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
import os

from studio import org_chat as chat, org_discussions, org_groups, org_knowledge
from studio import org_replies as replies, org_store as store
from tests import seeded_roster


NOW = 1800000000
NEW = "org_chat_open_routes"
OLD = "org_chat_pending"


def indexes(db):
    return {r[1] for r in db.execute("PRAGMA index_list(org_chat_routes)")}


def old_image(db):
    db.execute("DROP INDEX IF EXISTS " + NEW)
    db.execute("""CREATE INDEX IF NOT EXISTS org_chat_pending ON org_chat_routes(member,event)
                  WHERE answer IS NULL OR report IS NULL""")


def seed(db):
    room, other = [chat.change(db, NOW, dict(action="create_group", title=title,
                   members=["engineering", "marketing"]))["group_id"] for title in ("Review", "Other")]

    def post(group, member, body):
        event = chat.post(db, NOW, dict(group_id=group, revision=1, body=body), answer=True)["event_id"]
        replies._save(db, event, member, group, None)
        return event

    opening = post(room, "engineering", "Review the build.")
    origin = post(room, "marketing", "Check the other team's result.")
    foreign = post(other, "engineering", "Separate request.")
    acknowledged = post(room, "engineering", "Ordinary invitation.")
    replies.acknowledge(db, acknowledged, "engineering")

    def returned(question):
        event = store.event(db, NOW, "marketing", "handoff", "Check", "Please check.", peer="engineering")
        replies._save(db, event, "engineering", None, question)
        answer = store.event(db, NOW, "engineering", "handoff", "Reply", "Checked.", peer="marketing")
        db.execute("UPDATE org_chat_routes SET answer=? WHERE event=? AND member='engineering'", (answer, event))
        return event

    check = returned(dict(event=origin))
    note = org_knowledge.remember(db, sector="marketing", member_id="marketing", kind="note",
                                 title="Historical voice request", body="Check the build.",
                                 source="Historical call", now=NOW)
    voice = returned(dict(note=note))
    reported = returned(dict(event=origin))
    db.execute("UPDATE org_chat_routes SET report=answer WHERE event=?", (reported,))
    return room, opening, origin, foreign, check, voice, note


def history(db, room, count=12000):
    start = db.execute("SELECT max(id) FROM org_events").fetchone()[0]
    # Materialize the same ordinary settled state produced by acknowledge().
    # Answer is the original event; no private question, voice, or report.
    db.executemany("""INSERT INTO org_events(member_id,kind,title,body,created_at)
        VALUES('owner','group','','Previously acknowledged',?)""", ((NOW,) for _ in range(count)))
    db.execute("""INSERT INTO org_chat_log(event_id,thread)
        SELECT id,? FROM org_events WHERE id>? ORDER BY id""", (f"group:{room}", start))
    db.execute("""INSERT INTO org_chat_routes(event,member,room,answer)
        SELECT id,'engineering',?,id FROM org_events WHERE id>?""", (room, start))


def read(db, room):
    return tuple([[dict(r) for r in replies.pending(db, NOW, **options)] for options in (
        {}, dict(owner_only=True), dict(actor="marketing"), dict(actor="engineering"),
        dict(group_status=True, include_waiting=True, rooms=[room]))])


def steps(db, room):
    ticks = []
    db.set_progress_handler(lambda: ticks.append(1), 100)
    try:
        rows = read(db, room)
    finally:
        db.set_progress_handler(None, 0)
    return rows, len(ticks)


class ReplyQueueScale(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "workspace.sqlite"
        seeded_roster.init(self.path, NOW)

    def test_active_queue_skips_settled_history_and_keeps_exact_scope(self):
        with store.database(self.path, write=True) as db:
            self.assertFalse(replies._installed(db))
            room, opening, origin, foreign, check, voice, note = seed(db)
            self.assertIn(NEW, indexes(db))
            self.assertNotIn(OLD, indexes(db))
            small, work = steps(db, room)
            self.assertEqual([[r["event"] for r in rows] for rows in small], [
                [opening, origin, foreign, check, voice],
                [opening, origin, foreign, check],
                [origin, check, voice],
                [opening, foreign],
                [opening, origin, check],
            ])
            history(db, room)
            old_image(db)
        # Old images remain readable without a schema edit.
        with store.database(self.path) as db:
            db.execute("PRAGMA query_only=ON")
            before, old_work = steps(db, room)
            status = org_groups.groups(db, NOW)
            self.assertEqual(before, small)
            self.assertNotIn(NEW, indexes(db))
        with store.database(self.path, write=True) as db:
            version = db.execute("PRAGMA schema_version").fetchone()[0]
            db.execute("SAVEPOINT upgrade")
            org_discussions.upgrade(db)
            self.assertIn(NEW, indexes(db))
            db.execute("ROLLBACK TO upgrade")
            db.execute("RELEASE upgrade")
            self.assertNotIn(NEW, indexes(db))
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0], version)
            org_discussions.upgrade(db)
            version = db.execute("PRAGMA schema_version").fetchone()[0]
            org_discussions.upgrade(db)
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0], version)
            self.assertIn(OLD, indexes(db))
        with store.database(self.path) as db:
            db.execute("PRAGMA query_only=ON")
            after, new_work = steps(db, room)
            self.assertEqual(after, before)
            self.assertEqual(org_groups.groups(db, NOW), status)
            self.assertLess(new_work, work+100)
            self.assertGreater(old_work, new_work+2000)
        # Transitions keep the active index current without erasing receipts.
        with store.database(self.path, write=True) as db:
            replies.acknowledge(db, opening, "engineering")
            db.execute("UPDATE org_chat_routes SET report=answer WHERE event=?", (check,))
            db.execute("UPDATE org_notes SET withdrawn_at=? WHERE id=?", (NOW+1, note))
            self.assertEqual([r["event"] for r in replies.pending(db, NOW+1)], [origin, foreign])
            self.assertEqual(db.execute("SELECT count(*) FROM org_chat_routes").fetchone()[0], 12007)


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires a disposable PostgreSQL workspace")
class HostedReplyQueue(TestCase):
    @seeded_roster.workspace()
    def test_cold_read_and_transactional_upgrade(self):
        from studio import pg_workspace
        from tests.pg_fixture import pg_pool

        with pg_pool() as pool:
            def workspace():
                return pg_workspace.Workspace(pool, Path(__file__).resolve().parents[1] / "sources")

            with workspace().org_database(write=True) as db:
                room, *_ = seed(db)
                history(db, room, 4000)
                old_image(db)

            def revision():
                with pool.connection() as pg:
                    return pg.execute("SELECT revision,digest FROM studio_workspace").fetchone()

            prior = revision()
            with workspace().org_database() as db:
                before, old_work = steps(db, room)
                self.assertNotIn(NEW, indexes(db))
            self.assertEqual(revision(), prior)
            with self.assertRaisesRegex(RuntimeError, "abort"):
                with workspace().org_database(write=True) as db:
                    self.assertIn(NEW, indexes(db))
                    raise RuntimeError("abort")
            self.assertEqual(revision(), prior)
            with workspace().org_database(write=True) as db:
                self.assertIn(NEW, indexes(db))
            upgraded = revision()
            self.assertEqual(upgraded[0], prior[0]+1)
            for write in (False, True):
                with workspace().org_database(write=write) as db:
                    self.assertIn(NEW, indexes(db))
                    self.assertIn(OLD, indexes(db))
                    after, new_work = steps(db, room)
                    self.assertEqual(after, before)
                    self.assertLess(new_work, old_work-500)
            self.assertEqual(revision(), upgraded)
