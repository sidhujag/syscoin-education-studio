"""An archive is reversible. A conclusion requires current, explicit agreement."""
import json
from unittest import TestCase

from studio import org_brain, org_chat, org_chat_cleanup, org_groups, org_replies, org_store as store
from studio import model, organization
from tests import test_org_runtime as scripted


class Groups(TestCase):
    def setUp(self):
        self.f = scripted.OrganizationRuntime()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def db(self, write=False):
        return store.database(self.f.path,write=write)

    def room(self,title="Examples",body="For reference only. Ready to ship.",owner=False):
        with self.db(True) as db:
            g=org_chat.change(db,self.f.now,dict(action="create_group",title=title,
                members=["community-spanish","spanish-examples"]),actor="owner" if owner else "community-spanish")["group_id"]
            org_chat.post(db,self.f.now,dict(group_id=g,revision=1,body=body),
                          actor="owner" if owner else "community-spanish",opening=True)
            return g

    def page(self,g):
        with self.db() as db:
            return org_chat.history(db,self.f.now,"group:"+str(g))

    def status(self,g):
        return self.page(g)["group"]["status"]

    def packet(self,actor):
        with self.db() as db:
            return org_brain.prepare(db,store.member(db,actor),[],self.f.now)[:2]

    def decide(self,g,actor,action="conclude_group",packet=None,**more):
        if actor=="owner":
            return self.f.owner_action(action,group_id=g,checkpoint=self.status(g)["checkpoint"])
        mail=dict(action=action,group_id=g,**more)
        if packet is None:
            packet,schema=self.packet(actor)
            self.assertTrue(model._matches(mail,schema["properties"]["messages"]["items"]))
        with self.db(True) as db:
            return org_chat.dispatch(db,self.f.now,store.member(db,actor),mail,packet)

    def test_lone_opening_bulk_is_atomic_and_preserves_routes_and_owner_attention(self):
        g,h=self.room(),self.room("More", "For reference only. Already checked.")
        self.room("Owner question","Where did that go?",owner=True)
        self.room("Needs a reply","@Kiko Who should help?")
        self.room("Owner mention","¿@owner, listo?")
        with self.db() as db:
            self.assertEqual(org_chat_cleanup.preview(db,self.f.now)["quiet"],[])
        self.f.now+=3600
        with self.db() as db:
            rows=org_chat_cleanup.preview(db,self.f.now)["quiet"]
            self.assertEqual([r["group_id"] for r in rows],[g,h])
            pending=org_replies.pending(db,self.f.now)
            inbox=org_chat.inbox(db,self.f.now)
        self.f.owner_action("group_message",group_id=h,revision=1,body="Follow up.")
        with self.assertRaises(store.Conflict):
            self.f.owner_action("archive_quiet",selected=[r["key"] for r in rows])
        self.assertFalse(self.status(g)["archived"])
        data=dict(action="archive_quiet",selected=[rows[0]["key"]],request_id="shelve",
                  version=self.f.one("SELECT version FROM org_control")[0])
        for _ in range(2):
            self.assertEqual(organization.act(self.f.swarm,data,now=self.f.now)["archived"],1)
            self.f.restart()
        with self.db() as db:
            def listed(kind):
                return {r["thread"] for r in org_chat.index(db,self.f.now,kind=kind)["items"]}
            self.assertNotIn("group:1",listed("group"))
            self.assertIn("group:1",listed("stale"))
            self.assertEqual(listed("archived"),{"group:1"})
            self.assertTrue(all(r in org_replies.pending(db,self.f.now) for r in pending))
            self.assertEqual(inbox,org_chat.inbox(db,self.f.now))
        self.assertEqual(len(self.page(g)["items"]),1)
        self.assertEqual(self.f.usage()["calls"],0)
        self.decide(g,"owner","restore_group")
        with self.db() as db:
            self.assertFalse(org_groups.quiet(db,self.f.now))

    def test_receipts_reset_only_on_new_posts_or_membership_change(self):
        g=self.room()
        self.f.now+=7200
        self.assertTrue(self.status(g)["stale"])
        before=self.packet("spanish-examples")[0]
        self.decide(g,"community-spanish")
        self.assertEqual(self.status(g)["agreed"],1)
        self.assertFalse(self.status(g)["concluded"])
        self.decide(g,"spanish-examples",packet=before)
        self.assertTrue(self.status(g)["concluded"])
        self.assertFalse(self.status(g)["stale"])
        self.assertEqual(self.page(g)["group"]["changes"][-1]["action"],"concluded")
        self.decide(g,"spanish-examples","archive_group")
        self.f.restart()
        self.assertTrue(self.status(g)["archived"])
        self.f.owner_action("group_message",group_id=g,revision=1,body="Hold on. What changed?")
        self.assertFalse(self.status(g)["archived"])
        self.assertFalse(self.status(g)["concluded"])
        self.assertEqual(self.status(g)["agreed"],0)
        with self.assertRaises(store.Conflict):
            self.decide(g,"spanish-examples",packet=before)
        self.assertEqual(len(self.page(g)["items"]),2)
        self.f.owner_action("remove_group",group_id=g,revision=1,members=["spanish-examples","community-spanish"])
        self.assertTrue(self.status(g)["concluded"])
        self.assertIn("Everyone left",self.status(g)["reason"])
        self.f.owner_action("add_group",group_id=g,revision=2,members=["engineering"])
        self.assertFalse(self.status(g)["concluded"])

    def test_pending_reply_seen_by_review_without_message_text_or_new_turn(self):
        f=self.f
        f.update("UPDATE org_minds SET next_at=?,review_at=?",f.now+86400,f.now)
        g=f.owner_action("create_group",title="Sensitive launch",members=["spanish-examples","engineering"])["group_id"]
        first=f.owner_action("group_message",group_id=g,revision=1,body="@Kiko Can you check turquoise?")["event_id"]
        self.assertFalse(self.status(g)["stale"])
        f.now+=3600
        f.restart()
        self.assertEqual(self.status(g)["waiting"],["spanish-examples"])
        self.assertFalse(self.status(g)["can_agree"])
        lead="community-spanish"
        packet=self.packet(lead)[0]
        self.assertIn("group_review",packet)
        self.assertNotIn("turquoise",json.dumps(packet))
        self.assertNotIn("Sensitive launch",json.dumps(packet))
        self.assertNotIn("group_review",self.packet("marketing")[0])
        self.decide(g,lead,"check_group",member_id="spanish-examples")
        self.assertEqual(len(self.page(g)["items"]),1)
        self.assertEqual(self.page(g)["group"]["changes"][-1]["action"],"checked")
        self.assertEqual(f.usage()["calls"],0)
        f.restart()
        with self.assertRaises(store.Conflict):
            self.decide(g,lead,"check_group",packet=packet,member_id="spanish-examples")
        self.decide(g,"owner","archive_group")
        with self.db() as db:
            self.assertEqual(org_replies.pending(db,f.now)[0]["event"],first)
        f.update("UPDATE org_minds SET review_at=0")
        self.assertTrue(f.tick(group_reply="Verified."))
        self.assertEqual(f.sent[0]["group_chats"][0]["status"]["update_requested_by"],lead)
        self.assertFalse(self.status(g)["archived"])
        self.assertFalse(self.status(g)["stale"])
        self.assertTrue(self.status(g)["can_agree"])
        self.decide(g,"engineering")
        self.decide(g,"spanish-examples")
        self.assertFalse(self.status(g)["concluded"])
        self.decide(g,"owner")
        self.assertTrue(self.status(g)["concluded"])

    def test_private_check_keeps_the_room_open_without_exposing_or_dispatching_the_child(self):
        f=self.f
        f.update("UPDATE org_minds SET next_at=?",f.now+86400)
        g=f.owner_action("create_group",title="Build",members=["engineering","developers"])["group_id"]
        f.owner_action("group_message",group_id=g,revision=1,body="@Mika Please confirm the build.")
        self.assertTrue(f.tick(group_reply="I'm checking.",messages=[
            dict(scripted.mail("engineering-team","Private build identifier?"),needs_reply=True)]))
        f.restart()
        with self.db() as db:
            self.assertFalse(org_replies.pending(db,f.now))
        self.assertEqual(self.status(g)["waiting"],["engineering"])
        self.assertIn("follow-up",self.status(g)["reason"])
        self.assertNotIn("Private build",json.dumps(self.page(g)))
        self.assertFalse(self.status(g)["can_agree"])
        self.assertTrue(f.tick(after=5,messages=[scripted.mail("engineering","Build confirmed.")]))
        self.assertEqual(self.status(g)["waiting"],["engineering"])
        self.assertTrue(f.tick(after=5,messages=[dict(action="group_message",group_id=g,body="Build ready.")]))
        self.assertFalse(self.status(g)["waiting"])
        self.assertTrue(self.status(g)["can_agree"])

    def test_stale_reply_can_be_checked_on_an_ordinary_manager_turn(self):
        f=self.f
        lead="community-spanish"
        g=f.owner_action("create_group",title="Review",members=["spanish-examples","engineering"])["group_id"]
        f.owner_action("group_message",group_id=g,revision=1,body="@Kiko Can you review the guide?")
        f.now+=3601
        f.update("UPDATE org_minds SET next_at=?,review_at=?",f.now+86400,f.now+172800)
        f.ask(lead,"Does anyone need help?")
        self.assertTrue(f.tick(messages=[dict(action="check_group",group_id=g,member_id="spanish-examples")]))
        self.assertFalse(f.sent[-1]["review_due"])
        self.assertEqual(f.sent[-1]["team_check"][0]["reason"],"outstanding group reply")
        self.assertEqual(self.page(g)["group"]["changes"][-1]["action"],"checked")
        self.assertEqual(self.packet("spanish-examples")[0]["group_chats"][0]["status"]["update_requested_by"],lead)
        self.assertNotIn("group_review",self.packet(lead)[0])

    def test_stale_review_is_not_reused_after_assignment_or_a_late_objection(self):
        f=self.f
        g=self.room()
        packet=self.packet("spanish-examples")[0]
        state=self.status(g)
        with self.db(True) as db:
            org_chat.post(db,f.now,dict(group_id=g,revision=1,body="Recheck the total."),actor="community-spanish")
        with self.assertRaises(store.Conflict):
            self.decide(g,"spanish-examples",packet=packet)
        with self.assertRaises(store.Conflict):
            f.owner_action("archive_group",group_id=g,checkpoint=state["checkpoint"])
        self.assertFalse(self.status(g)["concluded"])

    def test_related_notices_share_one_thread_only_with_an_unchanged_audience(self):
        f=self.f
        f.update("UPDATE org_minds SET next_at=?",f.now+86400)
        def send(i,people=None,question=False):
            f.ask("coordinator","Give the leads a short update.")
            self.assertTrue(f.tick(after=5,messages=[dict(action="create_group",title="Report "+str(i),
                  body="Can you respond?" if question else f"Report {i}. No reply needed.",
                  teams=[],members=people or ["marketing","engineering"])]))
        send(1)
        f.restart()
        send(2,["engineering","marketing"])
        self.assertEqual(len(f.rows("SELECT id FROM org_chat_groups")),1)
        self.assertEqual(self.page(1)["items"][1]["subject"],"Report 2")
        self.assertEqual(self.packet("marketing")[0]["group_chats"][0]["posts"][1]["subject"],"Report 2")
        with self.db() as db:
            posts=org_chat._posts(db,"group:1",0,None,5,"marketing",True,0,title="Report 1")
            self.assertNotIn("subject",posts[1])
        send(3,["engineering","community"])
        self.decide(1,"owner","archive_group")
        send(4)
        self.assertTrue(self.status(1)["archived"])
        self.assertEqual(len(f.rows("SELECT id FROM org_chat_groups")),3)
        send(5,question=True)
        self.assertEqual(len(f.rows("SELECT id FROM org_chat_groups")),4)
        self.assertTrue(self.status(4)["waiting"])
