"""Persistent chat, using the same local SQLite and scripted worker as the runtime tests."""
import json
from unittest import TestCase

from studio import model as contract, org_brain, org_chat, org_store, organization
from tests import test_org_readers, test_org_runtime as scripted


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

    def test_manager_can_reply_to_an_active_sender_beyond_their_direct_reports(self):
        f=self.f
        self.assertNotIn("protocol",{c["id"] for c in self.context("marketing")["contacts"]})
        with org_store.database(f.path,write=True) as db:
            event=org_store.event(db,f.now,"protocol","handoff","Review","Please review.",peer="marketing",notify=True)
        roles={c["id"]:c["relation"] for c in self.context("marketing")["contacts"]}
        self.assertEqual(roles["protocol"],"reply only")
        f.update("UPDATE org_events SET unread=0 WHERE id=?",event)
        self.assertNotIn("protocol",{c["id"] for c in self.context("marketing")["contacts"]})

    def test_owner_group_tag_targets_staff_and_uses_a_separate_public_answer(self):
        f=self.f
        f.update("UPDATE org_minds SET next_at=?",f.now+86400)
        key=self.send("create_group",title="Who owns this?",members=["community","community-spanish","spanish-examples"])["group_id"]
        sent=self.send("group_message",group_id=key,revision=1,body="@kiko Who is your manager?")["event_id"]
        f.restart()
        self.assertTrue(f.tick(report="Private status.",group_reply="Sol Miret is my manager."))
        self.assertEqual(f.sent[-1]["you"]["id"],"spanish-examples")
        self.assertEqual(f.sent[-1]["group_request"]["posts"],[sent])
        f.restart()
        self.assertFalse(f.tick(after=5))
        chat=self.items("group:"+str(key))
        self.assertEqual([(m["member_id"],m["body"]) for m in chat],
            [("owner","@kiko Who is your manager?"),("spanish-examples","Sol Miret is my manager.")])
        self.assertEqual(chat[-1]["reply"]["id"],sent)
        self.assertFalse(self.items("dm:spanish-examples"))

    def test_group_invitation_allows_a_deliberate_read_and_a_later_reply(self):
        f=self.f
        f.update("UPDATE org_minds SET next_at=?",f.now+86400)
        key=self.send("create_group",title="Workshop",members=["community","community-spanish","spanish-examples"])["group_id"]
        for answer in ("","I can join later."):
            event=self.send("group_message",group_id=key,revision=1,body="@kiko Checking in.")["event_id"]
            f.restart()
            self.assertTrue(f.tick(after=5,report="Private reasoning.",group_reply=answer))
            self.assertTrue(f.sent[-1]["group_request"]["can_acknowledge"])
            self.assertEqual(f.sent[-1]["group_request"]["posts"],[event])
            f.restart()
            self.assertFalse(f.tick(after=5))
            replies=[m["body"] for m in self.items("group:"+str(key)) if m["member_id"]!="owner"]
            self.assertEqual(replies,[answer] if answer else [])

    def test_undelivered_handoff_corrects_group_answer_and_drops_its_proposed_memory(self):
        f=self.f
        f.update("UPDATE org_minds SET next_at=?",f.now+86400)
        key=self.send("create_group",title="Build",members=["developers","community"])["group_id"]
        self.send("group_message",group_id=key,revision=1,body="@Suki Check the build with Mika.")
        before=tuple(f.one("SELECT focus,outlook FROM org_minds WHERE id='developers'"))
        claim="I asked Mika about the build."
        self.assertTrue(f.tick(group_reply=claim,follow_up="What did Mika say?",outlook=claim,
            focus="Wait for Mika to reply.",memory=claim,team_lesson=claim,
            messages=[scripted.mail("engineering",body) for body in ("First.","Second.","Build?")]))
        f.restart()
        with org_store.database(f.path) as db:
            page=org_chat.history(db,f.now,"group:"+str(key))
            self.assertEqual(len(page["items"]),2)
            body=page["items"][-1]["body"]
            self.assertIn("couldn't deliver",body)
            self.assertNotIn("Two messages",body)
            self.assertNotIn(claim,body)
            self.assertFalse(org_chat.suggestion(db,page,None))
            self.assertFalse(db.execute("SELECT 1 FROM org_outlooks WHERE body=?",(claim,)).fetchone())
        self.assertEqual(tuple(f.one("SELECT focus,outlook FROM org_minds WHERE id='developers'")),before)
        self.assertEqual(f.one("SELECT count(*) FROM org_events WHERE kind='handoff'")[0],2)

    def test_group_and_private_drafts_stay_on_the_latest_visible_answer_only(self):
        f=self.f
        f.update("UPDATE org_minds SET next_at=?",f.now+86400)
        key=self.send("create_group",title="People",members=["engineering","developers"])["group_id"]
        self.send("group_message",group_id=key,revision=1,body="@Mika What team are you on?")
        self.assertTrue(f.tick(group_reply="Engineering.",follow_up="Who is on your team?"))
        self.send("message",member_id="engineering",body="Who reports to you?")
        self.assertTrue(f.tick(after=5,report="Several team leads.",follow_up="What are their names?"))
        f.restart()
        with org_store.database(f.path) as db:
            for thread,expected in (("group:"+str(key),"Who is on your team?"),
                                    ("dm:engineering","What are their names?")):
                page=org_chat.history(db,f.now,thread)
                self.assertEqual(org_chat.suggestion(db,page,None),dict(follow_up=expected))
                page["items"][-1]["held"]=True
                self.assertFalse(org_chat.suggestion(db,page,None))
        self.assertEqual(len(f.sent),2)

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

    def test_agent_opens_group_and_returns_checked_answer_to_the_owners_question(self):
        f=self.f
        f.update("UPDATE org_minds SET next_at=?",f.now+86400)
        question=self.send("message",member_id="coordinator",body="Check Dario Moss for me privately.")["event_id"]
        self.assertTrue(f.tick(report="I requested confirmation.",messages=[
            dict(action="create_group",title="Team roster verification",members=["engineering","marketing","developers","community"],
                 teams=[],body="Check your current roster for Dario Moss. Confirm his immediate manager.")]))
        f.restart()
        self.assertTrue(f.tick(after=5,report="Internal review.",group_reply="Dario Moss reports to me."))
        self.assertEqual(f.sent[-1]["you"]["id"],"engineering")
        self.assertNotIn("for me privately",json.dumps(f.sent[-1]))
        f.restart()
        self.assertTrue(f.tick(after=5,report="Mika Soren confirmed Dario reports to her."))
        self.assertEqual(f.sent[-1]["you"]["id"],"coordinator")
        self.assertEqual(f.sent[-1]["owner_followups"][0]["id"],question)
        self.assertIn("Dario Moss reports to me.",f.sent[-1]["owner_followups"][0]["result"])
        dm=self.items("dm:coordinator")
        self.assertEqual(dm[-1]["reply"]["id"],question)
        self.assertEqual(dm[-1]["body"],"Mika Soren confirmed Dario reports to her.")
        self.assertNotIn("Internal review.",str(dm))
        self.assertEqual(len(self.items("group:1")),2)
        f.restart()
        self.assertFalse(f.tick(after=5))

    def test_second_group_and_a_dm_back_to_the_asker_do_not_lose_the_owners_answer(self):
        f=self.f
        f.update("UPDATE org_minds SET next_at=?",f.now+86400)
        question=self.send("message",member_id="coordinator",body="Get the code from Dario via Mika.")["event_id"]
        self.assertTrue(f.tick(report="I asked Mika.",messages=[
            dict(action="create_group",title="Code review",members=["engineering","marketing"],
                 teams=[],body="@Mika please confirm with Dario.")]))
        self.assertTrue(f.tick(after=5,report="Following up.",group_reply="I will check.",messages=[
            dict(action="create_group",title="Confirm the code",members=["engineering-team","protocol"],
                 teams=[],body="@Dario what is the code?")]))
        self.assertTrue(f.tick(after=5,report="Verified.",group_reply="Our code is Juniper.",messages=[
            dict(to="engineering",subject="Code",body="Juniper is confirmed.")]))
        self.assertEqual(f.sent[-1]["you"]["id"],"engineering-team")
        f.restart()
        self.assertTrue(f.tick(after=5,group_reply="Dario confirmed Juniper."))
        self.assertIn("Juniper",f.sent[-1]["team_result"]["result"])
        self.assertTrue(f.tick(after=5,report="The code is Juniper."))
        self.assertEqual(f.sent[-1]["owner_followups"][0]["id"],question)
        self.assertIn("Juniper",self.items("dm:coordinator")[-1]["body"])

    def test_full_name_of_absent_colleague_cannot_become_a_first_name_tag(self):
        f=self.f
        f.update("UPDATE org_members SET name='Luca Enzo' WHERE id='engineering'")
        group=self.send("create_group",title="Heads",members=["engineering","community"])["group_id"]
        with self.assertRaisesRegex(ValueError,"current member"):
            self.send("group_message",group_id=group,revision=1,body="@Luca Ferrin please review")
        self.assertEqual(self.send("group_message",group_id=group,revision=1,body="@Luca please review")["responders"],
                         ["engineering"])

    def test_blocked_copy_gets_a_private_engineering_answer_via_its_manager(self):
        f = self.f
        f.ask("changes", "Is this release wording cleared?")
        route = [
            ("changes", "editorial", "Please check whether this draft is cleared."),
            ("editorial", "engineering", "Can you coordinate the Daybreak Blue review?"),
            ("engineering", "editorial", "Owner review pending. Please hold the copy."),
            ("editorial", "changes", "Hold the draft pending review."),
        ]
        for i, (actor, recipient, body) in enumerate(route):
            f.restart()
            message=scripted.mail(recipient,body)
            if i==3:
                message["answering"]=[self.items("pair:changes:editorial")[0]["id"]]
            self.assertTrue(f.tick(after=5, messages=[message]))
            packet = f.sent[-1]
            self.assertEqual(packet["you"]["id"], actor)
            self.assertIn("Daybreak Blue", " ".join(packet["work_scope"]))
            if i:
                self.assertIn(route[i-1][2], [m.get("body") for m in packet["messages"]])
        f.restart()
        question, answer = self.items("pair:editorial:engineering")
        self.assertEqual(answer["reply_to"], question["id"])
        self.assertEqual(self.items("pair:changes:editorial")[-1]["body"], route[-1][2])
        self.assertFalse(self.items("pair:changes:engineering"))
        self.assertNotIn(route[1][2], json.dumps(self.context("community")))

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
        self.assertEqual(self.unseen(),1)
        self.send("chat_seen",thread="dm:coordinator",through=items[-1]["id"])
        self.assertEqual(self.unseen(),0)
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
            self.assertTrue(contract._matches(message,choices))
            for invalid in (dict(message,group_id=2),
                            dict(action="create_group",title="New",members=["protocol"],teams=[],body="Hello"),
                            dict(action="add_group",group_id=1,members=["protocol"],teams=[]),
                            dict(action="remove_group",group_id=1,members=["marketing"],teams=[])):
                with self.subTest(invalid=invalid):
                    self.assertFalse(contract._matches(invalid,choices))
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
        from tests.test_org_readers import start_panel
        start_panel(self.f.path)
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
            self.assertEqual(room["posts"][1]["sender"],"owner")
            self.assertIn("auxpow",room["audience"])
            self.assertIn("group_message",instructions)
            choices = spec["properties"]["messages"]["items"]
            self.assertFalse(contract._matches(scripted.mail("auxpow"),choices))
            self.assertTrue(contract._matches(scripted.mail("community-spanish"),choices))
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
