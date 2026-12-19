"""Owner conversations seek one head per thread and count only its unread tail."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from studio import org_chat as chat, org_groups, org_store as store


class ChatScale(TestCase):
    now = 1800000000

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "workspace.sqlite"
        store.init(self.path, self.now)

    def test_read_prefix_does_not_increase_query_work_after_reopen(self):
        with store.database(self.path, write=True) as db:
            db.executemany("""INSERT INTO org_events(member_id,kind,title,body,created_at)
                     VALUES('coordinator','owner','Update',?,?)""",
                     ((str(i), self.now) for i in range(10000)))
            db.execute("""INSERT INTO org_chat_log(event_id,thread)
                SELECT id,'dm:coordinator' FROM org_events WHERE kind='owner'""")
            through = db.execute("SELECT max(event_id) FROM org_chat_log").fetchone()[0]
            chat.seen(db, dict(thread="dm:coordinator", through=through))
            newest = store.event(db, self.now, "coordinator", "owner", "Update", "Ready")
        with store.database(self.path) as db:
            # Count VM work, independent of CPU speed or a concurrent test run.
            steps = []
            db.set_progress_handler(lambda: steps.append(1), 100)
            try:
                self.assertEqual(chat.unseen(db), 1)
                self.assertEqual(chat.inbox(db, self.now)["unread"], 1)
                item, = chat.index(db, self.now)["items"]
                self.assertEqual((item["last"], item["unread"]), (newest, 1))
            finally:
                db.set_progress_handler(None, 0)
            self.assertLess(len(steps), 200)

    def test_independent_cursors_held_sources_and_legacy_rows(self):
        with store.database(self.path, write=True) as db:
            self.assertFalse(chat.index(db, self.now)["items"])
            self.assertFalse(chat.inbox(db, self.now)["latest"])
            self.assertEqual(chat.unseen(db), 0)
            old = store.event(db, self.now, "engineering", "owner", "", "Read")
            first = store.event(db, self.now, "marketing", "owner", "", "Private")
            latest = store.event(db, self.now, "engineering", "owner", "", "Held")
            chat.seen(db, dict(thread="dm:engineering", through=old))
            inferred = store.event(db, self.now, "marketing", "progress", "", "Earlier work")
            db.execute("INSERT INTO org_chat_log VALUES(?, 'dm:marketing', 1)", (inferred,))
            pair = store.event(db, self.now, "marketing", "handoff", "", "Plan", peer="engineering")
            with mock.patch.object(chat, "_held", side_effect=lambda db, now, ids: {latest}.intersection(ids)):
                self.assertEqual(chat.unseen(db), 3)
                inbox = chat.inbox(db, self.now)
                self.assertEqual([r["id"] for r in inbox["latest"]], [first])
                items = chat.index(db, self.now)["items"]
                self.assertEqual([(r["last"], r["unread"]) for r in items],
                                 [(pair, 1), (inferred, 2), (latest, 0)])
                self.assertEqual(items[-1]["preview"], "Source on hold")
            self.assertEqual([r["id"] for r in chat.inbox(db, self.now)["latest"]], [latest, first])

    def test_archived_mentions_replies_and_trash(self):
        with store.database(self.path, write=True) as db:
            room = chat.change(db, self.now, dict(action="create_group", title="Review",
                               members=["engineering", "marketing"]))["group_id"]
            data = dict(group_id=room, revision=1)
            opening = chat.post(db, self.now, dict(data, body="First."))["event_id"]
            for text in ("mail@owner.example", "@owner-visible", "@owner, ready."):
                chat.post(db, self.now, dict(data, body=text), actor="engineering", answer=True)
            reply = chat.post(db, self.now, dict(data, body="Reviewed.", reply_to=opening),
                              actor="marketing", answer=True)["event_id"]
            trash = store.event(db, self.now, "marketing", "group", "", "@owner")
            db.execute("INSERT INTO org_chat_log VALUES(?, 'trash:1', 0)", (trash,))
            checkpoint = org_groups.groups(db, self.now, [room])[room]["status"]["checkpoint"]
            org_groups.owner(db, self.now, dict(action="archive_group", group_id=room, checkpoint=checkpoint))
        with store.database(self.path) as db:
            self.assertEqual(chat.index(db, self.now)["items"], [])
            archived, = chat.index(db, self.now, kind="archived")["items"]
            self.assertEqual((archived["last"], archived["unread"]), (reply, 4))
            activity, = chat.inbox(db, self.now)["latest"]
            self.assertEqual(activity["title"], "Review")
            self.assertEqual((activity["id"], activity["kind"], activity["count"]), (reply, "reply", 2))
            self.assertEqual(chat.unseen(db), 4)

    def test_inbox_and_thread_pages_keep_order_when_clocks_tie(self):
        with store.database(self.path, write=True) as db:
            for i in range(130):
                actor = "sender-"+str(i)
                store.event(db, self.now, actor, "owner", "Report", str(i))
        with store.database(self.path) as db:
            page = chat.index(db, self.now, page=1)
            last = chat.index(db, self.now, page=2)
            self.assertTrue(page["more"])
            self.assertFalse(last["more"])
            self.assertEqual([r["preview"] for r in page["items"]+last["items"]],
                             list(map(str, reversed(range(130)))))
            inbox = chat.inbox(db, self.now)
            self.assertEqual(inbox["unread"], 130)
            self.assertEqual([r["id"] for r in inbox["latest"]], [r["last"] for r in page["items"][:64]])
        with store.database(self.path, write=True) as db:
            # Reading a pair changes the SQL access path, never owner attention.
            pair = store.event(db, self.now, "engineering", "handoff", "", "Done", peer="marketing")
            chat.seen(db, dict(thread=chat.pair("engineering", "marketing"), through=pair))
            self.assertEqual(chat.inbox(db, self.now), inbox)
            self.assertEqual(chat.unseen(db), 130)
