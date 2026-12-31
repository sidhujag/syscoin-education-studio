"""An archive is reversible. A conclusion requires current, explicit agreement."""
import json
from unittest import TestCase

from tests import historical_brain_fixture as org_brain
from studio.org_brain import _object, _choice
from studio import org_chat, org_chat_cleanup, org_groups, org_replies, org_store as store
from studio import model, organization
from tests import historical_workspace_fixture as scripted


class Groups(TestCase):
    def setUp(self):
        self.f = scripted.History()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def db(self, write=False):
        return store.database(self.f.path,write=write)

    def room(self,title="Examples",body="For reference only. Ready to ship.",owner=False,passive=True):
        with self.db(True) as db:
            g=org_chat.change(db,self.f.now,dict(action="create_group",title=title,
                members=["community-spanish","spanish-examples"]),actor="owner" if owner else "community-spanish")["group_id"]
            org_chat.post(db,self.f.now,dict(group_id=g,revision=1,body=body),
                          actor="owner" if owner else "community-spanish",opening=True,passive=passive and not owner)
            return g

    def page(self,g):
        with self.db() as db:
            return org_chat.history(db,self.f.now,"group:"+str(g))

    def status(self,g):
        return self.page(g)["group"]["status"]

    def packet(self,actor):
        with self.db() as db:
            # Exercise the retained current group projection itself, not
            # the retired whole hosted turn/context composer.
            who=store.member(db,actor)
            context=dict(you=dict(id=actor),contacts=[],messages=[],
                         review_due=bool(who["rank"]!="staff" and 0<who["review_at"]<=self.f.now))
            org_chat.prepare(db,who,context,now=self.f.now)
            spec=org_brain.schema(who["rank"]!="staff",{})
            org_groups.guidance(context,spec,_object,_choice)
            return context,spec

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
        self.room("Needs a reply","@Kiko Who should help?",passive=False)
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
        self.assertFalse(self.f.rows("SELECT 1 WHERE to_regclass('org_turns') IS NOT NULL"))
        self.f.request.assert_not_called()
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
        f.update("UPDATE org_minds SET review_at=%s",f.now)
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
        self.assertFalse(f.rows("SELECT 1 WHERE to_regclass('org_turns') IS NOT NULL"))
        f.request.assert_not_called()
        f.restart()
        with self.assertRaises(store.Conflict):
            self.decide(g,lead,"check_group",packet=packet,member_id="spanish-examples")
        self.decide(g,"owner","archive_group")
        with self.db() as db:
            self.assertEqual(org_replies.pending(db,f.now)[0]["event"],first)
        # Explicit current group reply receipt; no hosted responder or implicit inference.
        from studio import org_arrival_mail
        self.assertEqual(self.packet("spanish-examples")[0]["group_chats"][0]["status"]["update_requested_by"],lead)
        with self.db(True) as db:
            org_arrival_mail._deliver(db,f.now,"spanish-examples",
                dict(id=first,kind="group",group_id=g,revision=1,can_reply=True),"Verified.")
        self.assertFalse(self.status(g)["archived"])
        self.assertFalse(self.status(g)["stale"])
        self.assertTrue(self.status(g)["can_agree"])
        self.decide(g,"engineering")
        self.decide(g,"spanish-examples")
        self.assertFalse(self.status(g)["concluded"])
        self.decide(g,"owner")
        self.assertTrue(self.status(g)["concluded"])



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
