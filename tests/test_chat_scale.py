"""Owner conversations seek one head per thread and count only its unread tail."""
from contextlib import contextmanager
from unittest import TestCase, mock

from studio import org_chat as chat, org_groups, org_store as store
from studio import pg_org
from tests.native_pg_fixture import native_workspace, reopen_workspace
from tests.native_signed_checks import measured
from tests.native_pg_metrics import measure_reads


@contextmanager
def projected_text(values):
    """Observe actual strings decoded into native PostgreSQL result rows."""
    row_factory=pg_org.row_factory
    def captured(cursor):
        make=row_factory(cursor)
        def row(cells):
            values.extend(cell for cell in cells if isinstance(cell,str))
            return make(cells)
        return row
    with mock.patch.object(pg_org,"row_factory",captured):
        yield


class ChatScale(TestCase):
    now = 1800000000

    def setUp(self):
        self.path=self.enterContext(native_workspace("demo",now=self.now))

    def test_read_prefix_does_not_increase_query_work_after_reopen(self):
        with store.database(self.path, write=True) as db:
            db.executemany("""INSERT INTO org_events(member_id,kind,title,body,created_at)
                     VALUES('coordinator','owner','Update',%s,%s)""",
                     ((str(i), self.now) for i in range(10000)))
            db.execute("""INSERT INTO org_chat_log(event_id,thread)
                SELECT id,'dm:coordinator' FROM org_events WHERE kind='owner'""")
            through = db.execute("SELECT max(event_id) FROM org_chat_log").fetchone()[0]
            chat.seen(db, dict(thread="dm:coordinator", through=through))
            newest = store.event(db, self.now, "coordinator", "owner", "Update", "Ready")
        previous=self.path
        self.path=reopen_workspace(self,previous)
        previous.pool.close()
        for maintenance in (None, "ANALYZE org_chat_log", "ANALYZE org_events,org_chat_seen"):
            with self.subTest(maintenance=maintenance):
                if maintenance:
                    with store.database(self.path, write=True) as db:
                        db.execute(maintenance)
                with store.database(self.path) as db:
                    # Fresh planner statistics must not turn an unrelated parent lookup
                    # into a scan of the already-read DM history.
                    work=[]
                    with measured(db,work=work):
                        self.assertEqual(chat.inbox(db, self.now), dict(unread=1, latest=[
                            dict(thread="dm:coordinator", id=newest, sender="coordinator", count=1, kind="dm")]))
                        item, = chat.index(db, self.now)["items"]
                        self.assertEqual((item["last"], item["unread"], item["preview"]), (newest, 1, "Ready"))
                    self.assertLess(sum(work), 200)
                    self.assertEqual(db.execute("SELECT through FROM org_chat_seen WHERE thread=%s",
                                                ("dm:coordinator",)).fetchone()[0], through)

    def test_owner_attention_skips_unrelated_pair_and_trash_keys(self):
        with store.database(self.path,write=True) as db:
            earlier=store.event(db,self.now,"engineering","owner","Update","Read")
            chat.seen(db,dict(thread="dm:engineering",through=earlier))
            direct=store.event(db,self.now,"engineering","owner","Update","Current")
            room=chat.change(db,self.now,dict(action="create_group",title="Review",
                members=["engineering","marketing"]))["group_id"]
            data=dict(group_id=room,revision=1)
            root=chat.post(db,self.now,dict(data,body="Check."))["event_id"]
            mention=chat.post(db,self.now,dict(data,body="¿@owner, ready?"),actor="engineering",answer=True)["event_id"]
            reply=chat.post(db,self.now,dict(data,body="Reviewed.",reply_to=root),actor="marketing",answer=True)["event_id"]
        def attention():
            with store.database(self.path) as db,measure_reads() as work:
                result=chat.inbox(db,self.now)
            return result,work.blocks
        before,small=attention()
        self.assertEqual(before,dict(unread=3,latest=[
            dict(thread=f"group:{room}",id=reply,sender="marketing",count=2,kind="reply",title="Review"),
            dict(thread="dm:engineering",id=direct,sender="engineering",count=1,kind="dm")]))
        with store.database(self.path,write=True) as db:
            # Synthetic former members and their distinct historical pair
            # threads, half of which have been moved to Trash.
            db.execute("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                personality,interests,created_at,active,retired_at)
                SELECT 'former-'||lpad(i::text,4,'0'),'coordinator','studio','staff','Former '||i,
                    'Archived reviewer','Global','','',%s,0,%s FROM generate_series(1,80) i""",
                (self.now-100,self.now-100))
            db.execute("""WITH archived AS (
                INSERT INTO org_events(member_id,peer_id,kind,title,body,created_at)
                SELECT 'former-'||lpad(i::text,4,'0'),'former-'||lpad(j::text,4,'0'),
                    'handoff','Archive','@owner archived',%s
                FROM generate_series(1,80) i CROSS JOIN generate_series(1,80) j WHERE i<j
                RETURNING id,member_id,peer_id)
                INSERT INTO org_chat_log(event_id,thread,inferred)
                SELECT id,(CASE WHEN id%%2=0 THEN 'trash:' ELSE '' END)||'pair:'||member_id||':'||peer_id,0
                FROM archived""",(self.now-100,))
            db.execute("ANALYZE org_chat_log,org_events,org_members,org_chat_seen")
        previous=self.path
        self.path=reopen_workspace(self,previous)
        previous.pool.close()
        with store.database(self.path) as db:
            self.assertEqual(db.execute("""SELECT count(DISTINCT thread) FROM org_chat_log
                WHERE starts_with(thread,'pair:') OR starts_with(thread,'trash:')""").fetchone()[0],3160)
        after,large=attention()
        self.assertEqual(after,before)
        self.assertLessEqual(large,small+100,(small,large))
        with store.database(self.path,write=True) as db:
            chat.seen(db,dict(thread=f"group:{room}",through=mention))
            current=chat.inbox(db,self.now)
            self.assertEqual(current["unread"],2)
            self.assertEqual(current["latest"][0],dict(before["latest"][0],count=1))
        current,_=attention()
        self.assertEqual(current["unread"],2)

    def test_independent_cursors_and_inferred_rows(self):
        with store.database(self.path, write=True) as db:
            self.assertFalse(chat.index(db, self.now)["items"])
            self.assertEqual(chat.inbox(db, self.now),dict(unread=0,latest=[]))
            old = store.event(db, self.now, "engineering", "owner", "", "Read")
            first = store.event(db, self.now, "marketing", "owner", "", "Private")
            latest = store.event(db, self.now, "engineering", "owner", "", "Current reply")
            chat.seen(db, dict(thread="dm:engineering", through=old))
            inferred = store.event(db, self.now, "marketing", "progress", "", "Earlier work")
            db.execute("INSERT INTO org_chat_log VALUES(%s, 'dm:marketing', 1)", (inferred,))
            pair = store.event(db, self.now, "marketing", "handoff", "", "Plan", peer="engineering")
            inbox=chat.inbox(db,self.now)
            self.assertEqual(inbox["unread"],2)
            self.assertEqual([r["id"] for r in inbox["latest"]], [latest, first])
            items=chat.index(db,self.now)["items"]
            self.assertEqual([(r["last"], r["unread"]) for r in items],
                             [(pair,1),(inferred,2),(latest,1)])
            # Thread counters include the inferred DM row; owner attention does not.
            self.assertEqual(sum(r["unread"] for r in items if r["thread"].startswith("dm:")),3)
            self.assertEqual(items[-1]["preview"],"Current reply")
            chat.seen(db,dict(thread="dm:engineering",through=latest))
            items=chat.index(db,self.now)["items"]
            self.assertEqual([(r["last"], r["unread"]) for r in items],
                             [(pair,1),(inferred,2),(latest,0)])
            self.assertEqual([r["id"] for r in chat.inbox(db,self.now)["latest"]],[first])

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
            db.execute("INSERT INTO org_chat_log VALUES(%s, 'trash:1', 0)", (trash,))
            checkpoint = org_groups.groups(db, self.now, [room])[room]["status"]["checkpoint"]
            org_groups.owner(db, self.now, dict(action="archive_group", group_id=room, checkpoint=checkpoint))
        with store.database(self.path) as db:
            self.assertEqual(chat.index(db, self.now)["items"], [])
            archived, = chat.index(db, self.now, kind="archived")["items"]
            self.assertEqual((archived["last"], archived["unread"]), (reply, 4))
            inbox=chat.inbox(db,self.now)
            self.assertEqual(inbox["unread"],2)
            activity, = inbox["latest"]
            self.assertEqual(activity["title"], "Review")
            self.assertEqual((activity["id"], activity["kind"], activity["count"]), (reply, "reply", 2))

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
            # The retained Direct index counts all unread thread rows across both pages.
            direct_rows=[row for page in (1,2) for row in chat.index(db,self.now,kind="dm",page=page)["items"]]
            self.assertEqual(sum(row["unread"] for row in direct_rows),130)

        # That same-time handoff displaces the last DM onto the next page
        # of All, while the Direct filter still places it on the first page.
        with store.database(self.path) as db:
            target = page["items"][-1]
            moved = chat.index(db, self.now, thread=target["thread"])
            direct = chat.index(db, self.now, kind="dm", page=2, thread=target["thread"])
            self.assertEqual((moved["page"], moved["items"][0]), (2, target))
            self.assertEqual((direct["page"], direct["items"][-1]), (1, target))

    def test_history_previews_only_project_the_selected_page(self):
        with store.database(self.path, write=True) as db:
            for i in range(300):
                actor=f"former-{i}"
                db.execute("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,created_at,active,retired_at)
                    VALUES(%s,'coordinator','studio','staff',%s,'Research','Global','','',%s,0,%s)""",
                    (actor,actor,self.now-1,self.now))
                store.event(db,self.now,actor,"owner","Report",f"Historical preview {i} · "+"é🙂"*100)
            room=chat.change(db,self.now,dict(action="create_group",title="Empty discussion",
                              members=["engineering","marketing"]))["group_id"]
            db.execute("INSERT INTO org_chat_seen SELECT thread,event_id FROM org_chat_log")
        with store.database(self.path) as db:
            projected=[]
            with projected_text(projected):
                first=chat.index(db,self.now,kind="dm")
                self.assertTrue(first["more"])
                expected=[(f"Historical preview {i} · "+"é🙂"*100)[:140] for i in range(299,171,-1)]
                self.assertEqual([item["preview"] for item in first["items"]],expected)
                self.assertCountEqual([v for v in projected if v.startswith("Historical preview ")],expected)
                projected.clear()
                self.assertEqual(chat.index(db,self.now,kind="group")["items"],
                    [dict(id=room,title="Empty discussion",revision=1,created_at=self.now,
                          stale=False,archived=False,concluded=False,thread=f"group:{room}",last=0,unread=0,preview="")])
                self.assertFalse(any(v.startswith("Historical preview ") for v in projected))
                self.assertEqual(chat.index(db,self.now,kind="dm",page=4)["items"],[])
                self.assertFalse(any(v.startswith("Historical preview ") for v in projected))

    def test_inbox_counts_all_replies_without_loading_bodies_or_older_room_titles(self):
        heads = []
        with store.database(self.path, write=True) as db:
            for i in range(70):
                title = f"Review {i}"
                room = chat.change(db, self.now, dict(action="create_group", title=title,
                                   members=["engineering", "marketing"]))["group_id"]
                group = dict(group_id=room, revision=1)
                root = chat.post(db, self.now, dict(group, body="Check this."), answer=True)["event_id"]
                for actor in ("marketing", "engineering"):
                    answer = chat.post(db, self.now, dict(group, body="Lengthy answer " + "x"*1000,
                                       reply_to=root), actor=actor, answer=True)
                heads.append((answer["event_id"], title))
        with store.database(self.path) as db:
            # Observe actual decoded native result strings. PostgreSQL can
            # still check the body for possible owner mentions internally.
            projected=[]
            with projected_text(projected):
                inbox = chat.inbox(db, self.now)
            self.assertEqual(inbox["unread"], 140)
            self.assertEqual([(r["id"], r["title"]) for r in inbox["latest"]], heads[::-1][:64])
            self.assertTrue(all(r["count"] == 2 and r["sender"] == "engineering" for r in inbox["latest"]))
            self.assertFalse(any(t.startswith("Lengthy answer") for t in projected))
            self.assertEqual(sum(t.startswith("Review ") for t in projected), 64)

    def test_owner_parent_in_another_room_is_not_a_reply(self):
        from studio import org_people, org_people_chat
        with store.database(self.path, write=True) as db:
            first, second = [chat.change(db, self.now, dict(action="create_group", title=title,
                                          members=["rpc"]))["group_id"] for title in ("First", "Second")]
            guest = org_people.change(db, self.now, dict(action="add", group_id=first, revision=1,
                                      email="sam@example.org", name="Sam Dale"), owner="owner@example.org")
            group = dict(group_id=first, revision=guest["revision"])
            root = chat.post(db, self.now, dict(group, body="Check."), answer=True)["event_id"]
            reply = org_people_chat.post(db, self.now, guest["id"], dict(group, reply_to=root,
                                         request_id="reply", body="@Owner, checked."))["event_id"]
            # Old log links can point outside the room. Only a genuine tag
            # in the visible message can attract attention in that case.
            for body in ("@Owner, checked.", "No mention.", "mail@owner.example"):
                event = store.event(db, self.now, "rpc", "group", "", body, reply_to=root)
                db.execute("INSERT INTO org_chat_log VALUES(%s,%s,0)", (event, f"group:{second}"))
                if body.startswith("@Owner"):
                    mention = event
            store.retire(db, self.now, store.member(db, "rpc"), "Finished.", False, owner=True)
        with store.database(self.path, write=True) as db:
            inbox = chat.inbox(db, self.now)
            self.assertEqual(inbox["unread"], 2)
            self.assertEqual([(r["id"], r["sender"], r["kind"]) for r in inbox["latest"]],
                             [(mention, "rpc", "mention"), (reply, guest["id"], "reply")])
            chat.seen(db, dict(thread=f"group:{second}", through=mention))
            self.assertEqual(chat.inbox(db, self.now), dict(unread=1, latest=inbox["latest"][1:]))
