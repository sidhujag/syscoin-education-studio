"""Owner cleanup excludes active conversations, including similar text."""
from unittest import TestCase

from studio import org_chat, org_chat_cleanup as cleanup
from studio import org_store as store
from tests import historical_workspace_fixture as scripted


class InboxNoise(TestCase):
    def setUp(self):
        self.f=f=scripted.History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.title="Studio inbox readiness and member choice"
        self.body="Ask each report if they want an individual inbox."

    def seed(self,db):
        f=self.f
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
            self.assertFalse(db.table_exists("org_agenda"))
            before=[list(map(tuple,db.execute(sql))) for sql in (
                "SELECT * FROM org_chat_log",
                "SELECT * FROM org_members","SELECT * FROM org_events",
                "SELECT * FROM org_notes")]
            p=cleanup.preview(db,f.now+3)
            self.assertFalse({"items","reminders","digest"} & p.keys())
            self.assertEqual(p["deleted"],[])
            with self.assertRaises(ValueError):
                cleanup.move(db,f.now+4,dict(digest="reviewed",selected=["message:"+str(parent)]))
            after=[list(map(tuple,db.execute(sql))) for sql in (
                "SELECT * FROM org_chat_log",
                "SELECT * FROM org_members","SELECT * FROM org_events",
                "SELECT * FROM org_notes")]
            self.assertEqual(before,after)
            self.assertEqual(len(org_chat.history(db,f.now+5,"group:"+str(group))["items"]),1)
            self.assertEqual(len(org_chat.history(db,f.now+5,"group:"+str(other))["items"]),1)
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE id=%s",(keep,)).fetchone()[0],1)
