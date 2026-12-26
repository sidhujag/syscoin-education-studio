"""The retired inbox-poll cleanup cannot select current agent conversations."""
from unittest import TestCase

from studio import org_chat, org_chat_cleanup as cleanup
from studio import org_store as store
from tests import historical_workspace_fixture as scripted
from tests.native_signed_checks import unvalidated_fks


class InboxNoise(TestCase):
    def setUp(self):
        self.f=f=scripted.History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.update("UPDATE org_control SET started_at=%s",f.now)
        self.title="Studio inbox readiness and member choice"
        self.body="Ask each report if they want an individual inbox."

    def seed(self,db):
        f=self.f
        for delta,title in ((-15,"Friday inbox coverage"),(1,self.title)):
            db.execute("""INSERT INTO org_agenda(member_id,title,due_at,repeat_minutes)
                VALUES('coordinator',%s,%s,1440)""",(title,f.now+delta+5400))
        def poll(actor):
            group=org_chat.change(db,f.now+1,dict(action="create_group",title=self.title,
                            members=["community","engineering"]),actor=actor)["group_id"]
            org_chat.post(db,f.now+1,dict(group_id=group,revision=1,body=self.body),actor=actor,opening=True)
            return group
        group,other=poll("coordinator"),poll("owner")
        parent=store.event(db,f.now+1,"coordinator","handoff",self.title,self.body,
                           peer="community",notify=True)
        child=store.event(db,f.now+2,"community","handoff","Answer","I will ask.",
                          peer="coordinator",notify=True,reply_to=parent)
        keep=store.event(db,f.now+2,"community","handoff","Work","Please check the figures.",
                         peer="coordinator",notify=True)
        return group,other,parent,child,keep

    def test_current_group_and_dm_text_never_selects_members_or_private_cues(self):
        f=self.f
        with store.database(f.path,write=True) as db:
            group,other,parent,child,keep=self.seed(db)
            # Preserve all state: no old semantic classifier is offered even
            # when the organization is stopped and text looks like its poll.
            before=[list(map(tuple,db.execute(sql))) for sql in (
                "SELECT * FROM org_chat_log","SELECT * FROM org_agenda",
                "SELECT * FROM org_minds","SELECT * FROM org_events",
                "SELECT * FROM org_notes")]
            p=cleanup.preview(db,f.now+3)
            self.assertFalse({"items","reminders","digest"} & p.keys())
            self.assertEqual(p["deleted"],[])
            with self.assertRaises(ValueError):
                cleanup.move(db,f.now+4,dict(digest="reviewed",selected=["message:"+str(parent)]))
            after=[list(map(tuple,db.execute(sql))) for sql in (
                "SELECT * FROM org_chat_log","SELECT * FROM org_agenda",
                "SELECT * FROM org_minds","SELECT * FROM org_events",
                "SELECT * FROM org_notes")]
            self.assertEqual(before,after)
            self.assertEqual(len(org_chat.history(db,f.now+5,"group:"+str(group))["items"]),1)
            self.assertEqual(len(org_chat.history(db,f.now+5,"group:"+str(other))["items"]),1)
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE id=%s",(keep,)).fetchone()[0],1)

    def test_saved_historical_trash_restores_its_exact_records_without_waking_work(self):
        f=self.f
        with store.database(f.path,write=True) as db:
            group,other,parent,child,keep=self.seed(db)
            row=dict(db.execute("SELECT * FROM org_agenda WHERE title=%s",(self.title,)).fetchone())
            who=store.member(db,"coordinator")
            note=store.remember(db,f.now+1,"coordinator","personal",who,"lesson","Old reflection",self.body,"Personal reflection")
            db.execute("UPDATE org_minds SET focus='' WHERE id='coordinator'")
            db.execute("UPDATE org_notes SET withdrawn_at=%s WHERE id=%s",(f.now+4,note))
            db.execute("DELETE FROM org_agenda WHERE id=%s",(row["id"],))
            db.execute("UPDATE org_minds SET next_at=%s",(f.now+store.DAY,))
            event=db.execute("SELECT event_id FROM org_chat_log WHERE thread=%s",("group:"+str(group),)).fetchone()[0]
            # Explicit historical fixture for records from the old release;
            # the current API cannot create this batch from live content.
            cleanup._trash(db,f.now+4,"historical",[group],[event,parent,child],dict(
                agenda=[row],minds=[["coordinator","focus",self.title]],notes=[note],progress=[parent],outlooks=[]))
            batch,=cleanup.preview(db,f.now+5)["deleted"]
            self.assertEqual((batch["id"],batch["first_message"]),("historical",event))
            self.assertEqual(cleanup.suppressed(db,"progress"),[parent])
            with self.assertRaises(ValueError):
                org_chat.history(db,f.now+5,"group:"+str(group))
        f.restart()
        with store.database(f.path,write=True) as db:
            before=[tuple(r) for r in db.execute("SELECT id,next_at FROM org_minds ORDER BY id")]
            self.assertEqual(cleanup.move(db,f.now+6,dict(restore="historical")),{"restored":True})
            self.assertEqual(cleanup.preview(db,f.now+7)["deleted"],[])
            self.assertEqual(cleanup.suppressed(db,"progress"),[])
            self.assertEqual(len(org_chat.history(db,f.now+7,"group:"+str(group))["items"]),1)
            self.assertEqual(len(org_chat.history(db,f.now+7,"group:"+str(other))["items"]),1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_agenda").fetchone()[0],2)
            self.assertEqual(dict(db.execute("SELECT * FROM org_agenda WHERE id=%s",(row["id"],)).fetchone()),row)
            self.assertEqual(store.member(db,"coordinator")["focus"],self.title)
            self.assertIsNone(db.execute("SELECT withdrawn_at FROM org_notes WHERE id=%s",(note,)).fetchone()[0])
            self.assertEqual(before,[tuple(r) for r in db.execute("SELECT id,next_at FROM org_minds ORDER BY id")])
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE id=%s",(parent,)).fetchone()[0],0)
            self.assertFalse(unvalidated_fks(db))
