"""Archived no-reply group removal via the same owner and Trash paths as Studio."""
from unittest import TestCase

from studio import org_chat, org_chat_cleanup as cleanup, org_groups, org_store as store
from tests import test_org_groups as fixture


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
        self.f.stop()
        panel=self.info()["empty_archives"]
        self.assertTrue(panel["stopped"])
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
                    body=f"For reference only. Example {i}."),actor=actor,opening=True)
            for record in org_groups.groups(db,self.f.now).values():
                org_groups._record(db,self.f.now,record,"owner","archived")
        self.f.stop()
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
        self.empty(title="Question",body="@Kiko Can you check this?")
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
            db.execute("UPDATE org_events SET work_id=1 WHERE id=?",(events[work],))
            db.execute("UPDATE org_events SET sources='[1]' WHERE id=?",(events[cited],))
            db.execute("INSERT INTO org_delivery VALUES(?,0,'review')",(events[delivery],))
            store.event(db,self.f.now,"community-spanish","handoff","Shared","One thought.",
                        peer="spanish-examples",reply_to=events[related])
        self.f.stop()
        before=self.info()["empty_archives"]
        self.assertEqual([r["group_id"] for r in before["rows"]],[good])
        self.submit(archives=before["digest"],all=True)
        self.assertEqual(len(self.listed("archived")),8)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_delivery")[0],1)

    def test_archive_only_has_no_effect_on_other_cleanup_or_wakes(self):
        g=self.empty()
        self.f.now+=3601
        self.f.stop()
        self.assertIn(f"group:{g}",self.listed("stale"))
        def facts():
            with self.db() as db:
                return {t:[tuple(r) for r in db.execute("SELECT * FROM "+t)] for t in
                        ("org_minds","org_notes","org_turns","org_agenda","org_control","org_events")}
        before=facts()
        result=self.submit(archives=self.info()["empty_archives"]["digest"],all=True)
        self.assertFalse(self.listed("stale"))
        self.assertEqual(facts(),before)
        self.submit(restore=result["deleted"])
        self.assertEqual(facts(),before)

    def test_requires_stopped_exact_choices_and_an_unchanged_preview(self):
        self.f.update("UPDATE org_control SET enabled=1") # Explicit archived active control state; no hosted executor.
        first=self.empty()
        panel=self.info()["empty_archives"]
        self.assertFalse(panel["stopped"])
        with self.assertRaises(store.Conflict):
            self.submit(archives=panel["digest"],all=True)
        self.f.stop()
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
        self.f.stop()
        result=self.submit(archives=self.info()["empty_archives"]["digest"],all=True)
        self.assertEqual(self.info()["deleted"][0]["posts"],0)
        self.submit(restore=result["deleted"])
        self.assertTrue(self.rooms.status(g)["archived"])

    def test_prior_restore_contract_keeps_the_original_post_and_archive_decision(self):
        group=self.empty()
        self.f.stop()
        panel=self.info()["empty_archives"]
        reply=self.submit(archives=panel["digest"],all=True)
        self.f.restart()
        with self.db() as db:
            # Existing restore handlers strip exactly one "trash:" prefix.
            event=db.execute("""SELECT event_id FROM org_chat_log
                WHERE thread=?""",(f"trash:group:{group}",)).fetchone()[0]
            record=db.execute("""SELECT a.after_event FROM org_group_actions a JOIN org_chat_groups g
                ON a.room=g.id AND a.revision=g.revision
                WHERE g.id=? AND a.action='archived'""",(group,)).fetchone()
            self.assertEqual(record[0],event)
        self.submit(restore=reply["deleted"])
        self.f.restart()
        with self.db() as db:
            current=org_groups.groups(db,self.f.now)[group]
            self.assertEqual((current["last"],current["count"],current["archived"]),(event,1,True))

    def test_survey_cleanup_after_empty_archive_does_not_claim_its_reminder(self):
        from studio import org_agenda
        self.f.update("UPDATE org_control SET started_at=?", self.f.now)
        self.empty()
        title="How many people have a connected inbox?"
        actor="community-spanish"
        with self.db(True) as db:
            org_agenda.apply(db,store.member(db,actor),self.f.now,
                dict(action="new",id=0,title=title,minutes=90,repeat_minutes=0))
        self.f.now+=13
        self.rooms.room(title="Check",body=title)
        self.f.stop()
        preview=self.info()
        self.assertTrue(preview["items"])
        self.assertEqual(preview["reminders"],[])
        self.submit(archives=preview["empty_archives"]["digest"],all=True)
        self.f.restart()
        second=self.info()
        self.assertEqual(second["reminders"],[])
        self.assertEqual(preview["digest"],second["digest"])
        self.submit(digest=second["digest"],selected=[r["key"] for r in second["items"]])
        with self.db() as db:
            self.assertEqual(db.execute("SELECT title FROM org_agenda").fetchone()[0],title)
