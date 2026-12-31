"""Persistent chat on the seeded Studio workspace."""
import json
from unittest import TestCase

from tests import historical_brain_fixture as org_brain
from studio import model as contract, org_chat, org_store, organization
from tests import test_org_readers, historical_workspace_fixture as scripted


class Chats(TestCase):
    def setUp(self):
        self.f = scripted.History()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.serial = 0

    def send(self, action, **values):
        self.serial += 1
        version = self.f.one("SELECT version FROM org_control")[0]
        data = dict(action=action,version=version,request_id=f"chat.{self.serial}",**values)
        first = organization.act(self.f.swarm,data,now=self.f.now)
        replay = organization.act(self.f.swarm,data,now=self.f.now+1)
        self.assertEqual(first,replay)
        return first

    def page(self, thread, before=None):
        with org_store.database(self.f.path) as db:
            return org_chat.history(db,self.f.now,thread,before)

    def unseen(self):
        with org_store.database(self.f.path) as db:
            return org_chat.unseen(db)

    def items(self, thread):
        return self.page(thread)["items"]

    def context(self, actor):
        with org_store.database(self.f.path) as db:
            return org_brain.prepare(db,org_store.member(db,actor),[],self.f.now)[0]

    def test_incoming_handoff_keeps_sender_separate_from_standing_contacts(self):
        f=self.f
        before=self.context("marketing")["contacts"]
        self.assertNotIn("protocol",{c["id"] for c in before})
        with org_store.database(f.path,write=True) as db:
            event=org_store.event(db,f.now,"protocol","handoff","Review","Please review.",peer="marketing",notify=True)
        packet=self.context("marketing")
        self.assertEqual(packet["contacts"],before)
        self.assertIn((event,"protocol","Please review."),
                      [(m["id"],m["sender"],m["body"]) for m in packet["messages"]])
        f.update("UPDATE org_events SET unread=0 WHERE id=%s",event)
        after=self.context("marketing")
        self.assertNotIn(event,{m["id"] for m in after["messages"]})
        self.assertEqual(after["contacts"],before)

    def test_membership_markers_follow_messages_in_order_and_are_never_worker_posts(self):
        key=self.send("create_group",title="Releases",members=["engineering","marketing"])["group_id"]
        post=self.send("group_message",group_id=key,revision=1,body="@Mika Design review?")["event_id"]
        self.send("add_group",group_id=key,revision=1,members=["auxpow"])
        self.send("remove_group",group_id=key,revision=2,members=["marketing"])
        with org_store.database(self.f.path,write=True) as db:
            org_store.retire(db,self.f.now,org_store.member(db,"auxpow"),"Role ended.",False,owner=True)
        self.f.restart()
        with org_store.database(self.f.path) as db:
            history=org_chat.history(db,self.f.now,"group:"+str(key))
        self.assertEqual([r["id"] for r in history["items"]],[post])
        self.assertEqual([(c["action"],c["after_event"],c["members"]) for c in history["group"]["changes"]],
                         [("created",0,["engineering","marketing"]),("added",post,["auxpow"]),
                          ("removed",post,["marketing"]),("left",post,["auxpow"])])
        self.assertEqual(len(self.context("engineering")["group_chats"][0]["posts"]),1)

    def test_members_can_leave_their_own_groups_from_a_turn(self):
        group=self.send("create_group",title="Community help",members=["community","protocol","auxpow"])["group_id"]
        for actor in ("auxpow","protocol"):
            ctx=self.context(actor)
            with org_store.database(self.f.path,write=True) as db:
                who=org_store.member(db,actor)
                message=dict(action="leave_group",group_id=group)
                org_chat.dispatch(db,self.f.now,who,message,ctx)
                with self.assertRaises(ValueError):
                    org_chat.dispatch(db,self.f.now,who,message,ctx)
            self.f.restart()
            self.assertFalse(self.context(actor).get("group_chats"))
            change=self.page(f"group:{group}")["group"]["changes"][-1]
            self.assertEqual((change["action"],change["members"]),("left",[actor]))
        self.assertEqual(self.context("community")["group_chats"][0]["revision"],3)



    def test_full_name_of_absent_colleague_cannot_become_a_first_name_tag(self):
        f=self.f
        f.update("UPDATE org_members SET name='Luca Enzo' WHERE id='engineering'")
        group=self.send("create_group",title="Heads",members=["engineering","community"])["group_id"]
        with self.assertRaisesRegex(ValueError,"current member"):
            self.send("group_message",group_id=group,revision=1,body="@Luca Ferrin please review")
        self.assertEqual(self.send("group_message",group_id=group,revision=1,body="@Luca please review")["responders"],
                         ["engineering"])








    def test_group_tree_membership_cursor_and_join_boundary(self):
        self.f.stop()
        receipt = self.send("create_group",title="Launch",members=["marketing","auxpow"],teams=["engineering"])
        group_id = receipt["group_id"]
        thread = "group:"+str(group_id)
        invited = self.page(thread)["group"]["members"]
        self.assertIn("auxpow",invited)
        self.assertIn("protocol",invited)
        self.assertIn("marketing",invited)
        self.assertNotIn("developers",invited)
        self.assertEqual(len(set(invited)),receipt["added"])
        self.send("group_message",group_id=group_id,revision=1,body="First audience only.")
        self.send("add_group",group_id=group_id,revision=1,members=["developers"])
        with self.assertRaises(org_store.Conflict):
            self.send("group_message",group_id=group_id,revision=1,body="Old roster.")
        self.send("group_message",group_id=group_id,revision=2,body="All current members.")
        self.f.restart()
        dev = json.dumps(self.context("developers")["group_chats"])
        self.assertNotIn("First audience only",dev)
        self.assertIn("All current members",dev)
        self.assertNotIn("group_chats",self.context("community"))
        self.assertEqual(len(self.context("auxpow")["group_chats"][0]["posts"]),2)
        self.assertEqual(len(self.items(thread)),2)
        self.assertFalse(self.f.rows("SELECT 1 WHERE to_regclass('org_turns') IS NOT NULL"))


    def test_invalid_or_stale_manager_message_cannot_broadcast(self):
        self.send("create_group",title="Two leaders",members=["engineering","coordinator"])
        self.send("add_group",group_id=1,revision=1,members=["marketing"])
        with org_store.database(self.f.path,write=True) as db:
            with self.assertRaises(org_store.Conflict):
                org_chat.post(db,self.f.now,dict(group_id=1,revision=1,body="Do not forward"),actor="coordinator")
        self.assertFalse(self.items("group:1"))
        with org_store.database(self.f.path,write=True) as db:
            for actor in ("marketing","protocol","auxpow"):
                with self.subTest(actor=actor), self.assertRaises(ValueError):
                    org_chat.post(db,self.f.now,dict(group_id=1,revision=1,body="Will not post."),actor=actor)
            with self.assertRaises(ValueError):
                org_chat.change(db,self.f.now,dict(action="create_group",title="Invalid",teams=["engineering"]),actor="auxpow")
        self.assertFalse(self.items("group:1"))

    def test_manager_removes_a_member_and_their_whole_branch_then_reinvites_one(self):
        self.send("create_group",title="Check-in",members=["marketing","coordinator"],teams=["engineering"])
        self.send("group_message",group_id=1,revision=1,body="First question")
        self.assertIn("group_chats",self.context("auxpow"))
        self.send("remove_group",group_id=1,revision=1,members=[],teams=["engineering"])
        self.assertEqual(set(self.page("group:1")["group"]["members"]),{"coordinator","marketing"})
        self.send("group_message",group_id=1,revision=2,body="During absence")
        self.assertNotIn("group_chats",self.context("engineering"))
        self.assertNotIn("group_chats",self.context("auxpow"))
        self.send("add_group",group_id=1,revision=2,members=["engineering"])
        self.send("group_message",group_id=1,revision=3,body="Back again")
        self.f.restart()
        self.assertEqual(len(self.items("group:1")),3)
        self.assertNotIn("group_chats",self.context("auxpow"))
        chat, = self.context("engineering")["group_chats"]
        self.assertEqual([p["body"] for p in chat["posts"]],["Back again"])
        self.assertEqual(chat["earlier"],[])


    def test_stable_pagination_and_thread_validation(self):
        for i in range(44):
            self.f.ask("marketing",str(i))
        latest = self.page("dm:marketing")
        self.f.ask("marketing","newer")
        earlier = self.page("dm:marketing",latest["before"])
        self.assertEqual([m["body"] for m in earlier["items"]+latest["items"]],list(map(str,range(44))))
        with self.assertRaises(org_store.Conflict):
            self.send("chat_seen",thread="dm:coordinator",through=latest["items"][-1]["id"])
        for key in ("pair:protocol:auxpow","dm:","dm:nobody","group:-1","pair:a:b:c","group:1001"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.items(key)
