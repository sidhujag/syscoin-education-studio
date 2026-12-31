"""Archived no-reply group removal via the same owner and Trash paths as Studio."""
import json
from unittest import TestCase

from studio import org_chat, org_chat_cleanup as cleanup, org_groups, org_store as store
from tests import test_org_groups as fixture
from tests.native_signed_checks import unvalidated_fks


class EmptyArchives(TestCase):
    def setUp(self):
        self.rooms=fixture.Groups()
        self.addCleanup(self.rooms.doCleanups)
        self.rooms.setUp()
        self.f=self.rooms.f
        self.db=self.rooms.db

    def archive(self,g):
        self.rooms.decide(g,"owner","archive_group")

    def empty(self,**options):
        g=self.rooms.room(**options)
        self.archive(g)
        return g

    def info(self):
        with self.db() as db:
            return cleanup.preview(db,self.f.now)

    def submit(self,**data):
        with self.db(True) as db:
            return cleanup.move(db,self.f.now,data)

    def listed(self,kind):
        with self.db() as db:
            return {r["thread"] for r in org_chat.index(db,self.f.now,kind=kind)["items"]}

    def test_subset_lost_receipt_restore_and_later_followup(self):
        one=self.empty()
        two=self.empty(title="Another",body="For reference only. I'll be away.")
        panel=self.info()["empty_archives"]
        self.assertNotIn("stopped",panel)
        self.assertEqual(panel["total"],2)
        request=dict(archives=panel["digest"],selected=[panel["rows"][0]["key"]])
        result=self.submit(**request)
        self.assertEqual(result["count"],1)
        self.f.restart()
        self.assertEqual(self.submit(**request),result)
        self.assertEqual(self.listed("archived"),{f"group:{two}"})
        with self.assertRaises(store.Conflict):
            self.rooms.page(one)
        receipts=self.info()["deleted"]
        self.assertEqual([(r["rooms"],r["posts"]) for r in receipts],[(1,1)])
        self.submit(restore=result["deleted"])
        self.assertTrue(self.rooms.status(one)["archived"])
        with self.assertRaises(store.Conflict):
            self.submit(**request)
        self.assertFalse(self.info()["deleted"])
        self.f.owner_action("group_message",group_id=one,revision=2,body="I need a follow-up here.")
        self.assertFalse(self.rooms.status(one)["archived"])
        self.assertEqual(self.info()["empty_archives"]["total"],1)
        self.assertFalse(self.f.sent)

    def test_all_pages_unchanged_or_nothing(self):
        with self.db(True) as db:
            for i in range(147):
                actor="community-spanish"
                g=org_chat.change(db,self.f.now,dict(action="create_group",title=f"Room {i}",
                    members=[actor,"spanish-examples"]),actor=actor)["group_id"]
                org_chat.post(db,self.f.now,dict(group_id=g,revision=1,
                    body=f"For reference only. Example {i}."),actor=actor,opening=True,passive=True)
            for record in org_groups.groups(db,self.f.now).values():
                org_groups._record(db,self.f.now,record,"owner","archived")
        panel=self.info()["empty_archives"]
        self.assertEqual((panel["total"],len(panel["rows"])),(147,128))
        req=dict(archives=panel["digest"],all=True)
        self.f.owner_action("group_message",group_id=g,revision=1,body="Do not delete this one.")
        with self.assertRaises(store.Conflict):
            self.submit(**req)
        self.assertFalse(self.info()["deleted"])
        fresh=self.info()["empty_archives"]
        self.assertEqual(fresh["total"],146)
        req=dict(archives=fresh["digest"],all=True)
        result=self.submit(**req)
        self.assertEqual(result["count"],146)
        self.f.restart()
        self.assertEqual(self.submit(**req),result)
        self.assertNotIn("empty_archives",self.info())
        self.assertFalse(self.listed("archived"))
        self.assertIn(f"group:{g}",self.listed("group"))
        self.submit(restore=result["deleted"])
        self.assertEqual(self.info()["empty_archives"]["total"],146)
        self.assertFalse(self.f.sent)

    def test_owner_work_and_pending_are_never_empty(self):
        good=self.empty()
        self.empty(title="Owner group",body="No action needed.",owner=True)
        self.empty(title="Question",body="@Kiko Can you check this?",passive=False)
        self.empty(title="Alert",body="For reference only. @owner here is the outline.")
        work=self.empty(title="Attached",body="For reference only. See the brief.")
        cited=self.empty(title="Evidence",body="For reference only. See source.")
        related=self.empty(title="Relayed",body="For reference only. Announcement.")
        delivery=self.empty(title="Delivered",body="For reference only. Pending delivery.")
        both=self.rooms.room(title="Both",body="For reference only. Example.")
        self.f.owner_action("group_message",group_id=both,revision=1,body="Thanks.")
        self.archive(both)
        self.rooms.room(title="Active",body="For reference only. Further question.")
        with self.db(True) as db:
            events={i:r["last"] for i,r in org_groups.groups(db,self.f.now).items()}
            db.execute("UPDATE org_events SET work_id=1 WHERE id=%s",(events[work],))
            db.execute("UPDATE org_events SET sources='[1]' WHERE id=%s",(events[cited],))
            db.execute("INSERT INTO org_delivery VALUES(%s,0,'review')",(events[delivery],))
            store.event(db,self.f.now,"community-spanish","handoff","Shared","One thought.",
                        peer="spanish-examples",reply_to=events[related])
        before=self.info()["empty_archives"]
        self.assertEqual([r["group_id"] for r in before["rows"]],[good])
        self.submit(archives=before["digest"],all=True)
        self.assertEqual(len(self.listed("archived")),8)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_delivery")[0],1)

    def test_archive_only_has_no_effect_on_other_cleanup_or_wakes(self):
        g=self.empty()
        self.f.now+=3601
        self.assertIn(f"group:{g}",self.listed("stale"))
        def facts():
            with self.db() as db:
                return {t:[tuple(r) for r in db.execute("SELECT * FROM "+t)] for t in
                        ("org_members","org_notes","org_control","org_events")}
        before=facts()
        result=self.submit(archives=self.info()["empty_archives"]["digest"],all=True)
        self.assertFalse(self.listed("stale"))
        self.assertEqual(facts(),before)
        self.submit(restore=result["deleted"])
        self.assertEqual(facts(),before)

    def test_requires_exact_choices_and_an_unchanged_preview(self):
        first=self.empty()
        panel=self.info()["empty_archives"]
        token=panel["rows"][0]["key"]
        for values in ({"all":1},{"all":False},{"all":True,"selected":[token]},
                       {"selected":[]},{"selected":[token,token]},{"selected":[False]}):
            with self.assertRaises(ValueError):
                self.submit(archives=panel["digest"],**values)
        with self.assertRaises(store.Conflict):
            self.submit(archives=panel["digest"],selected=["missing"])
        self.empty(title="New",body="For reference only. New addition.")
        with self.assertRaises(store.Conflict):
            self.submit(archives=panel["digest"],all=True)
        self.assertTrue(self.rooms.status(first)["archived"])
        self.assertFalse(self.info()["deleted"])

    def test_no_post_archive(self):
        with self.db(True) as db:
            g=org_chat.change(db,self.f.now,dict(action="create_group",title="Abandoned",
                members=["community-spanish","spanish-examples"]),actor="community-spanish")["group_id"]
        self.archive(g)
        result=self.submit(archives=self.info()["empty_archives"]["digest"],all=True)
        self.assertEqual(self.info()["deleted"][0]["posts"],0)
        self.submit(restore=result["deleted"])
        self.assertTrue(self.rooms.status(g)["archived"])

    def test_prior_restore_contract_keeps_the_original_post_and_archive_decision(self):
        group=self.empty()
        panel=self.info()["empty_archives"]
        reply=self.submit(archives=panel["digest"],all=True)
        self.f.restart()
        with self.db() as db:
            # Existing restore handlers strip exactly one "trash:" prefix.
            event=db.execute("""SELECT event_id FROM org_chat_log
                WHERE thread=%s""",(f"trash:group:{group}",)).fetchone()[0]
            record=db.execute("""SELECT a.after_event FROM org_group_actions a JOIN org_chat_groups g
                ON a.room=g.id AND a.revision=g.revision
                WHERE g.id=%s AND a.action='archived'""",(group,)).fetchone()
            self.assertEqual(record[0],event)
        self.submit(restore=reply["deleted"])
        self.f.restart()
        with self.db() as db:
            current=org_groups.groups(db,self.f.now)[group]
            self.assertEqual((current["last"],current["count"],current["archived"]),(event,1,True))

    def test_current_trash_rolls_back_and_restores_only_the_reviewed_conversation(self):
        group=self.empty()
        title="How many people have a connected inbox?"
        actor="community-spanish"
        self.f.now+=13
        active=self.rooms.room(title="Check",body=title)
        with self.db(True) as db:
            who=store.member(db,actor)
            note=store.remember(db,self.f.now,actor,"personal",who,"lesson","Channel review",title,"Personal reflection")
            db.execute("UPDATE org_notes SET withdrawn_at=%s WHERE id=%s",(self.f.now,note))
            direct=store.event(db,self.f.now,actor,"handoff","Review",title,peer="community",notify=True)
            event=db.execute("SELECT event_id FROM org_chat_log WHERE thread=%s",("group:"+str(group),)).fetchone()[0]
            members=list(map(tuple,db.execute("""SELECT member_id,joined_after FROM org_chat_members
                WHERE group_id=%s ORDER BY member_id""",(group,))))
        preview=self.info()
        self.assertFalse({"items","reminders","digest"}&preview.keys())
        batch=self.submit(archives=preview["empty_archives"]["digest"],all=True)["deleted"]
        with self.db() as db:
            receipt=json.loads(db.execute("SELECT originals FROM org_chat_trash WHERE id=%s",(batch,)).fetchone()[0])
            self.assertEqual(set(receipt),{"archives","messages","members"})
            self.assertEqual((receipt["archives"],receipt["messages"]),([group],[event]))
            self.assertEqual(sorted((r[1],r[2]) for r in receipt["members"]),members)
            self.assertFalse(db.table_exists("org_agenda"))
        with self.assertRaises(InterruptedError),self.db(True) as db:
            self.assertEqual(cleanup.move(db,self.f.now,dict(restore=batch)),{"restored":True})
            raise InterruptedError
        self.f.restart()
        second=self.info()
        self.assertFalse({"items","reminders","digest"}&second.keys())
        self.assertEqual([(r["id"],r["first_message"]) for r in second["deleted"]],[(batch,event)])
        with self.assertRaises(ValueError):
            self.submit(digest="reviewed",selected=["group:"+str(active)])
        with self.db() as db:
            before=list(map(tuple,db.execute("SELECT id,unread FROM org_events ORDER BY id")))
        self.assertEqual(self.submit(restore=batch),{"restored":True})
        self.f.restart()
        self.assertTrue(self.rooms.status(group)["archived"])
        self.assertFalse(self.info()["deleted"])
        self.assertEqual(len(self.rooms.page(active)["items"]),1)
        with self.db() as db:
            self.assertEqual(list(map(tuple,db.execute("""SELECT member_id,joined_after FROM org_chat_members
                WHERE group_id=%s ORDER BY member_id""",(group,)))),members)
            self.assertEqual(db.execute("SELECT withdrawn_at FROM org_notes WHERE id=%s",(note,)).fetchone()[0],self.f.now)
            self.assertEqual(list(map(tuple,db.execute("SELECT id,unread FROM org_events ORDER BY id"))),before)
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE id=%s",(direct,)).fetchone()[0],1)
            self.assertFalse(db.execute("SELECT 1 FROM org_delivery WHERE event_id=%s",(event,)).fetchone())
            self.assertFalse(db.table_exists("org_agenda"))
            self.assertFalse(unvalidated_fks(db))


class SignedLinkedArchives(TestCase):
    def test_signed_passive_archive_link_changes_preview_without_retiring_work(self):
        from studio import org_task_threads as links, org_worklog
        from tests import test_agent_chat
        from tests.borrowed_fixture import setup_fixture
        from tests.test_peer_records import need

        f=setup_fixture(self,test_agent_chat.Channels())
        task=f.ada.work.publish(need(),grant=f.ada.work.sync()["grant"],operation="archive-linked-work")["id"]
        key=f"peer:{task}"
        rooms={}
        for label in ("reference","neighbor"):
            room=f.ada.chat.create(f"Local {label}",operation=f"archive-room-{label}")["group_id"]
            f.join(room,f.ada,f.bob,f"archive-member-{label}")
            event=f.ada.chat.post(f.ada.chat.get(room),f"Synthetic {label} report.",
                                  operation=f"archive-post-{label}")["event_id"]
            f.owner_group(room,"archive_group")
            rooms[label]=(room,event)
        linked,event=rooms["reference"]
        other,_=rooms["neighbor"]
        thread=f"group:{linked}"

        def panel():
            with f.team.db() as db:
                return cleanup.preview(db,f.team.now)["empty_archives"]

        def choose(data):
            with f.team.db() as db:
                return cleanup.move(db,f.team.now,data)

        def change(adding,operation):
            with f.team.db() as db:
                view=org_worklog.View(db,f.team.now,"owner")
                card=view.card(key)
                return view.change(dict(key=key,thread=thread,event=event,stamp=card["stamp"],
                                        link=adding,operation=operation))

        def current():
            with f.team.db() as db:
                return ([item["id"] for item in links.linked(db,f.team.now,"owner",key)["items"]],
                        links.keys(db,f.team.now,"owner",thread,[event]))

        first=panel()
        self.assertNotIn("stopped",first)
        self.assertEqual({row["group_id"] for row in first["rows"]},{linked,other})
        old_key=next(row["key"] for row in first["rows"] if row["group_id"]==linked)
        self.assertTrue(change(True,"archive-link-current")["linked"])
        self.assertEqual(current(),([event],{event:[key]}))
        fresh=panel()
        # On the old implementation reproduce the actual destructive
        # selection (in this disposable synthetic workspace only).
        if linked in {row["group_id"] for row in fresh["rows"]}:
            self.assertEqual(fresh["digest"],first["digest"])
            moved=choose(dict(archives=first["digest"],selected=[old_key]))
            self.assertEqual(moved["count"],1)
            self.assertEqual(current(),([],{}))
            with f.team.db() as db:
                self.assertEqual(db.execute("SELECT thread FROM org_chat_log WHERE event_id=%s",(event,)).fetchone()[0],
                                 "trash:"+thread)
            self.fail("Linked archive entered Trash and exact task source disappeared.")
        self.assertEqual([row["group_id"] for row in fresh["rows"]],[other])
        self.assertNotEqual(fresh["digest"],first["digest"])
        for data in (dict(archives=first["digest"],all=True),
                     dict(archives=first["digest"],selected=[old_key]),
                     dict(archives=fresh["digest"],selected=[old_key])):
            with self.assertRaises(store.Conflict):
                choose(data)
        self.assertEqual(current(),([event],{event:[key]}))
        # The genuine unrelated archive is still removable, independently.
        moved=choose(dict(archives=fresh["digest"],all=True))
        self.assertEqual(moved["count"],1)
        self.assertEqual(current(),([event],{event:[key]}))
        self.assertEqual(choose(dict(restore=moved["deleted"])),{"restored":True})
        self.assertEqual([row["group_id"] for row in panel()["rows"]],[other])
        self.assertFalse(change(False,"archive-unlink-current")["linked"])
        self.assertEqual(current(),([],{}))
        self.assertEqual({row["group_id"] for row in panel()["rows"]},{linked,other})
