"""Group status and reply scheduling seek open routes, not settled invitations."""
from unittest import TestCase, skipUnless
import os

from studio import org_chat as chat, org_discussions, org_groups, org_knowledge
from studio import org_replies as replies, org_store as store
from tests.native_pg_fixture import native_workspace, reopen_workspace
from tests.native_signed_checks import measured, relations, schema, stored_text


NOW = 1800000000
NEW = "org_chat_open_routes"
OLD = "org_chat_pending"


def indexes(db):
    return set(relations(db,"i"))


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
        db.execute("UPDATE org_chat_routes SET answer=%s WHERE event=%s AND member='engineering'", (answer, event))
        return event

    check = returned(dict(event=origin))
    note = org_knowledge.remember(db, sector="marketing", member_id="marketing", kind="note",
                                 title="Historical voice request", body="Check the build.",
                                 source="Historical call", now=NOW)
    voice = returned(dict(note=note))
    reported = returned(dict(event=origin))
    db.execute("UPDATE org_chat_routes SET report=answer WHERE event=%s", (reported,))
    return room, opening, origin, foreign, check, voice, note


def history(db, room, count=12000):
    start = db.execute("SELECT max(id) FROM org_events").fetchone()[0]
    # Materialize the same ordinary settled state produced by acknowledge().
    # Answer is the original event; no private question, voice, or report.
    db.executemany("""INSERT INTO org_events(member_id,kind,title,body,created_at)
        VALUES('owner','group','','Previously acknowledged',%s)""", ((NOW,) for _ in range(count)))
    db.execute("""INSERT INTO org_chat_log(event_id,thread)
        SELECT id,%s FROM org_events WHERE id>%s ORDER BY id""", (f"group:{room}", start))
    db.execute("""INSERT INTO org_chat_routes(event,member,room,answer)
        SELECT id,'engineering',%s,id FROM org_events WHERE id>%s""", (room, start))


def read(db, room):
    return tuple([[dict(r) for r in replies.pending(db, NOW, **options)] for options in (
        {}, dict(owner_only=True), dict(actor="marketing"), dict(actor="engineering"),
        dict(group_status=True, include_waiting=True, rooms=[room]))])


def steps(db, room):
    work=[]
    with measured(db,work=work):
        rows=read(db,room)
    return rows,sum(work)


class ReplyQueueScale(TestCase):
    def setUp(self):
        self.path=self.enterContext(native_workspace("demo",now=NOW))

    def test_active_queue_skips_settled_history_and_keeps_exact_scope(self):
        with store.database(self.path, write=True) as db:
            self.assertTrue(replies._installed(db))
            self.assertEqual(db.execute("SELECT count(*) FROM org_chat_routes").fetchone()[0],0)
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
        # Commit only the synthetic seed before deliberately changing the
        # optional test index. The native deferred row triggers must finish.
        with store.database(self.path, write=True) as db:
            old_image(db)
        # Old images remain readable without a schema edit.
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            before, old_work = steps(db, room)
            status = org_groups.groups(db, NOW)
            self.assertEqual(before, small)
            self.assertNotIn(NEW, indexes(db))
            self.assertIn(OLD, indexes(db))
        with store.database(self.path, write=True) as db:
            version=schema(db)
            db.execute("SAVEPOINT upgrade")
            org_discussions.upgrade(db)
            self.assertIn(NEW, indexes(db))
            self.assertNotIn(OLD, indexes(db))
            db.execute("ROLLBACK TO upgrade")
            db.execute("RELEASE upgrade")
            self.assertNotIn(NEW, indexes(db))
            self.assertIn(OLD, indexes(db))
            self.assertEqual(schema(db),version)
            org_discussions.upgrade(db)
            version=schema(db)
            org_discussions.upgrade(db)
            self.assertEqual(schema(db),version)
            self.assertNotIn(OLD, indexes(db))
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            after, new_work = steps(db, room)
            self.assertEqual(after, before)
            self.assertEqual(org_groups.groups(db, NOW), status)
            self.assertLess(new_work, work+100)
            self.assertGreater(old_work, new_work+2000)
        # Transitions keep the active index current without erasing receipts.
        with store.database(self.path, write=True) as db:
            replies.acknowledge(db, opening, "engineering")
            db.execute("UPDATE org_chat_routes SET report=answer WHERE event=%s", (check,))
            db.execute("UPDATE org_notes SET withdrawn_at=%s WHERE id=%s", (NOW+1, note))
            self.assertEqual([r["event"] for r in replies.pending(db, NOW+1)], [origin, foreign])
            self.assertEqual(db.execute("SELECT count(*) FROM org_chat_routes").fetchone()[0], 12007)


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires a disposable PostgreSQL workspace")
class HostedReplyQueue(TestCase):
    def test_cold_read_and_transactional_upgrade(self):
        initial=self.enterContext(native_workspace("demo",now=NOW))
        with initial.org_database(write=True) as db:
            room,*_=seed(db)
            history(db,room,4000)
        with initial.org_database(write=True) as db:
            old_image(db)
        current=reopen_workspace(self,initial)

        def state(workspace):
            revision=workspace.revision()
            with workspace.org_database() as db:
                return revision,schema(db),sorted(stored_text(db).splitlines())

        prior=state(current)
        with current.org_database() as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            before,old_work=steps(db,room)
            self.assertNotIn(NEW,indexes(db))
            self.assertIn(OLD,indexes(db))
        self.assertEqual(state(current),prior)
        # Ordinary native writers don't run unrelated DDL. Explicit repair
        # operates transactionally on this deliberately indexless fixture.
        with self.assertRaisesRegex(RuntimeError,"abort"):
            with current.org_database(write=True) as db:
                org_discussions.upgrade(db)
                self.assertIn(NEW,indexes(db))
                self.assertNotIn(OLD,indexes(db))
                raise RuntimeError("abort")
        self.assertEqual(state(current),prior)
        with current.org_database(write=True) as db:
            org_discussions.upgrade(db)
            self.assertIn(NEW,indexes(db))
            self.assertNotIn(OLD,indexes(db))
        cold=reopen_workspace(self,current)
        upgraded=state(cold)
        # Native revisions describe committed coordination rows, not DDL.
        self.assertEqual(upgraded[0],prior[0])
        self.assertEqual(upgraded[2],prior[2])
        self.assertIn((NEW,"i"),upgraded[1])
        self.assertNotIn((OLD,"i"),upgraded[1])
        for write in (False,True):
            with cold.org_database(write=write) as db:
                self.assertIn(NEW,indexes(db))
                self.assertNotIn(OLD,indexes(db))
                after,new_work=steps(db,room)
                self.assertEqual(after,before)
                self.assertLess(new_work,old_work-500)
        self.assertEqual(state(cold),upgraded)
