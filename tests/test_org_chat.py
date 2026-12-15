"""Persistent chat, using the same local SQLite and scripted worker as the runtime tests."""
import json
from unittest import TestCase

from studio import codex_runner, org_brain, org_chat, org_store, organization
from tests import test_org_readers, test_org_runtime as scripted, test_org_standalone as standalone


class Chats(TestCase):
    def setUp(self):
        self.f = scripted.OrganizationRuntime()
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
        query = {"thread":thread}
        if before:
            query.update(before=str(before))
        return organization.read(self.f.swarm,"chat",query,now=self.f.now)

    def items(self, thread):
        return self.page(thread)["items"]

    def context(self, actor):
        with org_store.database(self.f.path) as db:
            return org_brain.prepare(db,org_store.member(db,actor),[],self.f.now)[0]

    def test_reply_ids_and_conversation_survive_concurrent_mail_retry_and_restart(self):
        messages = [self.send("message",member_id="coordinator",body=text)["event_id"]
                    for text in ("Will you join?", "Can you hear us?")]
        self.assertTrue(self.f.tick(report="I only received a calendar invite.",
                          during=lambda:self.f.ask("coordinator","What else do we need?")))
        self.f.restart()
        items = self.items("dm:coordinator")
        self.assertEqual([i["unread"] for i in items],[0,0,1,0])
        self.assertEqual(items[-1]["answers"],messages)
        self.assertFalse(items[-1]["inferred"])
        self.assertIn("calendar invite",json.dumps(self.context("coordinator")["direct_history"]))
        self.assertEqual(organization.read(self.f.swarm)["chat_unread"],1)
        self.send("chat_seen",thread="dm:coordinator",through=items[-1]["id"])
        self.assertEqual(organization.read(self.f.swarm)["chat_unread"],0)
        self.assertEqual(self.items("dm:coordinator")[2]["unread"],1)
        self.assertTrue(self.f.tick(after=5,report="We need a participant."))
        self.assertEqual(self.items("dm:coordinator")[-1]["answers"],[items[2]["id"]])
        self.assertEqual(self.f.usage()["calls"],2)

    def test_old_report_is_labeled_as_activity_without_guessing_a_reply_id(self):
        self.f.ask("coordinator","Voice today?")
        self.assertTrue(self.f.tick(after=10,report="Only a written update is ready."))
        self.assertTrue(self.f.tick(after=10,report="Somebody else's answer."))
        for table in ("origin","answers","log"):
            self.f.update("DELETE FROM org_chat_"+table)
        self.f.restart()
        self.f.restart()
        message,report = self.items("dm:coordinator")
        self.assertEqual(message["body"],"Voice today?")
        self.assertTrue(report["inferred"])
        self.assertFalse(report["answers"])
        self.assertEqual(report["body"],"Only a written update is ready.")

    def test_staff_relay_only_to_manager_and_next_turn_keeps_both_sides(self):
        with org_store.database(self.f.path,write=True) as db:
            org_store.event(db,self.f.now,"protocol","handoff","Retest","Check block 51.",peer="auxpow",notify=True)
        self.assertTrue(self.f.tick(messages=[scripted.mail("protocol","Block 51 matched."),
                                  scripted.mail("engineering","Skip my manager.")]))
        self.assertEqual([c["id"] for c in self.f.sent[-1]["contacts"]],["protocol"])
        self.f.restart()
        self.assertEqual([m["body"] for m in self.items("pair:auxpow:protocol")],
                         ["Check block 51.","Block 51 matched."])
        self.assertFalse(self.items("pair:auxpow:engineering"))
        self.assertTrue(self.f.tick(after=5,messages=[scripted.mail("auxpow","Recheck tomorrow.")]))
        self.assertIn("Check block 51.",json.dumps(self.f.sent[-1]["direct_history"]))
        self.assertIn("Block 51 matched.",json.dumps(self.context("auxpow")["direct_history"]))
        self.assertNotIn("Block 51 matched.",json.dumps(self.context("marketing")))
        first,second,third = self.items("pair:auxpow:protocol")
        self.assertEqual(second["reply_to"],first["id"])
        self.assertEqual(third["reply_to"],second["id"])

    def test_cross_team_staff_exchange_stays_in_group_and_private_messages_stay_private(self):
        self.send("create_group",title="Receipt check",members=["auxpow","wallet-dev"])
        self.f.ask("auxpow")
        first = dict(action="group_message",group_id=1,body="Which proof belongs on a receipt?")
        self.assertTrue(self.f.tick(messages=[first,scripted.mail("protocol","Private findings"),
                                              scripted.mail("wallet-dev","Private shortcut")]))
        self.assertEqual(self.f.sent[-1]["you"]["id"],"auxpow")
        self.assertEqual(self.items("pair:auxpow:protocol")[-1]["body"],"Private findings")
        self.assertFalse(self.items("pair:auxpow:wallet-dev"))
        self.f.restart()
        self.f.ask("wallet-dev")
        second = dict(action="group_message",group_id=1,body="Show the block and its ChainLock.")
        self.assertTrue(self.f.tick(after=5,messages=[second]))
        teammate = self.f.sent[-1]
        self.assertEqual(teammate["you"]["id"],"wallet-dev")
        self.assertEqual([c["id"] for c in teammate["contacts"]],["developer-products"])
        self.assertEqual(teammate["group_chats"][0]["posts"][0]["body"],first["body"])
        self.assertNotIn("Private findings",json.dumps(teammate))
        self.assertEqual([(m["member_id"],m["body"]) for m in self.items("group:1")],
                         [("auxpow",first["body"]),("wallet-dev",second["body"])])
        self.assertEqual(self.context("auxpow")["group_chats"][0]["posts"][-1]["body"],second["body"])
        self.assertNotIn("group_chats",self.context("protocol"))

    def test_staff_cannot_edit_membership_or_reply_after_leaving(self):
        self.send("create_group",title="Review",members=["auxpow","marketing"])
        self.send("create_group",title="Separate",members=["engineering","marketing"])
        with org_store.database(self.f.path,write=True) as db:
            who = org_store.member(db,"auxpow")
            context, spec, instructions = org_brain.prepare(db,who,[],self.f.now)
            message = dict(action="group_message",group_id=1,body="Review complete")
            choices = spec["properties"]["messages"]["items"]
            self.assertIn("group_message",instructions)
            self.assertTrue(codex_runner._matches(message,choices))
            for invalid in (dict(message,group_id=2),
                            dict(action="create_group",title="New",members=["protocol"],teams=[],body="Hello"),
                            dict(action="add_group",group_id=1,members=["protocol"],teams=[]),
                            dict(action="remove_group",group_id=1,members=["marketing"],teams=[])):
                with self.subTest(invalid=invalid):
                    self.assertFalse(codex_runner._matches(invalid,choices))
                    with self.assertRaises(ValueError):
                        org_chat.dispatch(db,self.f.now,who,invalid,context)
        self.f.ask("auxpow")
        self.assertTrue(self.f.tick(messages=[message],during=lambda:
            self.send("remove_group",group_id=1,revision=1,members=["auxpow"])))
        self.assertFalse(self.items("group:1"))
        with org_store.database(self.f.path,write=True) as db:
            with self.assertRaises(ValueError):
                org_chat.post(db,self.f.now,dict(message,revision=2),actor="auxpow")

    def test_community_member_can_reply_without_disclosing_private_context(self):
        self.send("create_group",title="Internal campaign",members=["spanish-glossary","auxpow"])
        self.send("group_message",group_id=1,revision=1,body="A marketing objective for staff")
        self.send("group_message",group_id=1,revision=1,body="Which word is unclear?")
        self.f.ask("spanish-glossary","What did you notice?")
        reply = dict(action="group_message",group_id=1,body="What does finality mean?")
        def provider(name, model, ctx, spec, instructions, *, before_send, **kwargs):
            self.assertEqual(ctx["you"]["id"],"spanish-glossary")
            room, = ctx["group_chats"]
            self.assertNotIn("members",room)
            self.assertNotIn("title",room)
            self.assertEqual(set(room["posts"][0]),{"id"})
            self.assertEqual(room["posts"][1]["body"],"Which word is unclear?")
            self.assertNotIn("sender",room["posts"][1])
            self.assertIn("group_message",instructions)
            choices = spec["properties"]["messages"]["items"]
            self.assertFalse(codex_runner._matches(scripted.mail("auxpow"),choices))
            self.assertTrue(codex_runner._matches(scripted.mail("community-spanish"),choices))
            before_send()
            return test_org_readers.answer(messages=[reply]), scripted.USAGE
        self.f.request.side_effect = provider
        self.assertTrue(self.f.tick())
        self.assertTrue(self.items("group:1")[-1]["simulated"])
        self.f.restart()
        posts = self.context("auxpow")["group_chats"][0]["posts"]
        self.assertEqual(posts[-1]["body"],reply["body"])
        self.assertTrue(posts[-1]["simulated"])
        own = self.context("spanish-glossary")["group_chats"][0]["posts"]
        self.assertTrue(own[-1]["own"])

    def test_group_tree_membership_cursor_and_join_boundary(self):
        self.send("stop")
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
        self.assertFalse(self.f.tick())
        self.assertEqual(self.f.usage()["calls"],0)

    def test_manager_creates_group_and_another_manager_enlarges_and_replies(self):
        create = dict(action="create_group",title="Break the tie",members=["marketing"],teams=["engineering"],
                      body="Which issue should we fix first?")
        self.assertTrue(self.f.tick(messages=[create]))
        self.f.ask("marketing")
        self.assertTrue(self.f.tick(after=5,messages=[dict(action="add_group",group_id=1,
                                                       members=["developers"],teams=[])]))
        self.assertEqual(self.f.sent[-1]["group_chats"][0]["posts"][0]["body"],create["body"])
        self.f.restart()
        self.f.ask("marketing")
        self.assertTrue(self.f.tick(after=5,messages=[dict(action="group_message",group_id=1,
                                                            body="Make the report legible.")]))
        ctx = self.f.sent[-1]["group_chats"][0]
        self.assertFalse(ctx["posts"])
        self.assertEqual(ctx["earlier"][0]["body"],create["body"])
        self.assertEqual([m["member_id"] for m in self.items("group:1")],["coordinator","marketing"])
        self.assertIn("developers",self.page("group:1")["group"]["members"])
        self.assertEqual(len(self.context("developers")["group_chats"][0]["posts"]),1)

    def test_invalid_or_stale_manager_message_cannot_broadcast(self):
        self.send("create_group",title="Two leaders",members=["engineering","coordinator"])
        self.assertTrue(self.f.tick(messages=[dict(action="group_message",group_id=1,body="Do not forward")],
            during=lambda:self.send("add_group",group_id=1,revision=1,members=["marketing"])))
        self.assertFalse(self.items("group:1"))
        with org_store.database(self.f.path,write=True) as db:
            for actor in ("marketing","protocol","auxpow"):
                with self.subTest(actor=actor), self.assertRaises(ValueError):
                    org_chat.post(db,self.f.now,dict(group_id=1,revision=1,body="Will not post."),actor=actor)
            with self.assertRaises(ValueError):
                org_chat.change(db,self.f.now,dict(action="create_group",title="Invalid",teams=["engineering"]),actor="auxpow")
        self.assertFalse(self.items("group:1"))

    def test_manager_removes_a_member_and_their_whole_branch_then_reinvites_one(self):
        create = dict(action="create_group",title="Check-in",members=["marketing"],
                      teams=["engineering"],body="First question")
        self.assertTrue(self.f.tick(messages=[create]))
        self.assertIn("group_chats",self.context("auxpow"))
        self.f.ask("marketing")
        self.assertTrue(self.f.tick(after=10,messages=[dict(action="remove_group",group_id=1,
                                                            members=[],teams=["engineering"])]))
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

    def test_remove_during_preparation_and_in_flight(self):
        self.send("create_group",title="Readiness",members=["coordinator","marketing"])
        self.send("group_message",group_id=1,revision=1,body="Please follow up")
        self.f.ask("coordinator")
        def remove(rev):
            self.send("remove_group",group_id=1,revision=rev,members=["coordinator"])
        self.assertTrue(self.f.tick(before=lambda:remove(1)))
        self.assertEqual(len(self.f.sent),0)
        self.send("add_group",group_id=1,revision=2,members=["coordinator"])
        self.send("group_message",group_id=1,revision=3,body="New window")
        self.assertTrue(self.f.tick(after=10,during=lambda:remove(3),
                          messages=[dict(action="group_message",group_id=1,body="Must stay out")]))
        self.assertEqual(len(self.f.sent),1)
        self.assertEqual(self.f.usage()["calls"],1)
        self.assertEqual([i["body"] for i in self.items("group:1")],["Please follow up","New window"])
        self.assertNotIn("group_chats",self.context("coordinator"))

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


class ChatRoute(TestCase):
    def test_private_http_read_and_write_while_stopped(self):
        f = standalone.StandaloneOrganization()
        self.addCleanup(f.doCleanups)
        f.setUp()
        url,auth = standalone.ORG,dict(bearer=f.app.owner_token)
        for page in ("/chats","/chat?thread=dm:coordinator"):
            self.assertIn(f.request(url+page)[0],(401,403))
        command = dict(action="message",version=1,member_id="coordinator",body="A private question",request_id="q")
        self.assertEqual(f.request(url,command,**auth)[0],200)
        self.assertEqual(f.request(url+"/chats",**auth)[0],200)
        status,body,_ = f.request(url+"/chat?thread=dm:coordinator",**auth)
        self.assertEqual(status,200)
        self.assertEqual(body["items"][0]["body"],"A private question")
        f.model.assert_not_called()


def browser_fixture(*, exchange=False):
    """Drive the normal private request handlers without listening on a port."""
    import sys
    import time
    f = standalone.StandaloneOrganization()
    try:
        f.setUp()
        now = int(time.time())
        with org_store.database(f.app.swarm.db_path,write=True) as db:
            question = org_store.event(db,now-62,"owner","message","Owner direction",
                                       "What do we need for standup?",peer="coordinator")
            answer = org_store.event(db,now-38,"coordinator","progress","Standup",
                                      "A decision on the test window. Should I ask Mika for a time?")
            org_chat.answer(db,"coordinator",answer,[{"id":question,"body":"Question"}])
            org_store.event(db,now-60,"protocol","handoff","Test window",
                            "Can we run the check tomorrow?",peer="auxpow")
            org_store.event(db,now-20,"auxpow","handoff","Test window",
                            "Yes. I’ll send the results here.",peer="protocol")
            if exchange:
                db.execute("UPDATE org_control SET enabled=1")
                group = org_chat.change(db,now-18,dict(action="create_group",title="Receipt check",
                                                       members=["auxpow","wallet-dev"]))
                for actor, text in (("auxpow","Which proof should I look for?"),
                                    ("wallet-dev","Check the ChainLock on the block.")):
                    org_chat.post(db,now-10,dict(group_id=group["group_id"],revision=1,body=text),actor=actor)
        for line in sys.stdin:
            path,data = json.loads(line)
            status,body,_ = f.request(path,data,bearer=f.app.owner_token)
            print(json.dumps([status,body]),flush=True)
    finally:
        f.doCleanups()
