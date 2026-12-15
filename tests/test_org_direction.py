"""Exercise the actual prompt builders and local receipts with isolated, offline data."""

import json
from unittest import TestCase

from studio import org_brain, org_direction, org_inboxes, org_readers, org_room, org_store, organization
from tests import test_org_runtime as scripted


class Direction(TestCase):
    def setUp(self):
        f = self.f = scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.stop()

    def view(self):
        return organization.read(self.f.swarm, now=self.f.now)

    def prompt(self, key, *, room=False):
        with org_store.database(self.f.path) as db:
            who = org_store.member(db,key)
            if room:
                return org_room.prepare(db,who,{"question":"What would you check first?"},self.f.now,None,[])
            return org_brain.prepare(db,who,[],self.f.now)[0]

    def link(self, key, channel="email", *, issue=""):
        self.f.update("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,issue)
            VALUES(?,?,?,?,?,?,?)""",key,channel,"botsinbox" if channel=="email" else channel,
            "private-id-"+key,"private-"+key+"@example.invalid","private-credential.token",issue)

    def test_owner_managers_and_standup_share_the_plan_without_activating_it(self):
        state = self.view()
        self.assertEqual(len(state["charter"]),11)
        self.assertIn("social platforms",state["config"]["goal"])
        self.assertFalse(state["config"]["enabled"])
        self.assertEqual(state["markets"]["coverage"]["email"]["unassigned"],len(state["members"]))
        for room in (True,False):
            for key in ("coordinator","marketing","community","community-africa","design","engineering","developers"):
                ctx = self.prompt(key,room=room)
                self.assertEqual(ctx["charter"],state["charter"])
                self.assertEqual(ctx["direction"],state["config"]["goal"])
                if key in ("coordinator","marketing","community"):
                    self.assertEqual(ctx["markets"],state["markets"])
                elif key in ("community-africa","design"):
                    self.assertIn("fieldwork",ctx["markets"])
                    self.assertNotIn("coverage",ctx["markets"])
                else:
                    self.assertNotIn("markets",ctx)
        self.assertEqual(self.f.usage()["calls"],0)
        self.f.request.assert_not_called()

    def test_marketing_staff_see_channel_work_but_no_hypothesis_or_charter(self):
        for room in (True,False):
            ctx = self.prompt("visual",room=room)
            self.assertEqual(ctx["channel_work"]["platforms"],org_direction.PLATFORMS)
            for name in ("微信","Bilibili","小红书","Telegram","LINE","email"):
                self.assertIn(name,str(ctx["channel_work"]))
            for key in ("direction","charter","markets","email_followup","fieldwork"):
                self.assertNotIn(key,ctx)
            self.assertNotIn("channel_work",self.prompt("auxpow",room=room))

    def test_host_api_totals_cover_all_active_teams_but_do_not_establish_a_location(self):
        f = self.f
        self.link("engineering")
        self.link("visual","x")
        self.link("community-africa","x",issue="sensitive connection error")
        self.link("community-india","reddit")
        self.link("wallet-dev","reddit",issue="archived")
        with org_store.database(f.path,write=True) as db:
            org_store.retire(db,f.now,org_store.member(db,"wallet-dev"),"Fixture retirement.",False,owner=True)
        f.restart()
        state = self.view()
        expected = dict(email=1,x=2,reddit=1,attention=1)
        self.assertEqual(state["markets"]["coverage"]["services"],expected)
        self.assertEqual(state["markets"]["coverage"]["marketing"],dict(total=10,email=0,x=1,reddit=0,attention=0))
        for room in (True,False):
            for key in ("coordinator","community","marketing","community-africa","design"):
                guide = self.prompt(key,room=room)["markets"]
                self.assertIn("host computer",guide["service_scope"])
                self.assertEqual(guide["fieldwork"],(
                    "An API-driven VPN is recommended for modelling localized environments in a way that scales "
                    "with users. Rent servers as needed to isolate environments.",
                    "Connections to services like social media and communication apps should ideally go through the same VPN.",
                ))
                self.assertNotIn("VPN",guide["service_scope"])
                if key in ("coordinator","community","marketing"):
                    self.assertEqual(guide["coverage"]["services"],expected)
                else:
                    self.assertNotIn("coverage",guide)
                for secret in ("example.invalid","sensitive connection error","private-credential","private-id-"):
                    self.assertNotIn(secret,str(guide))
        self.assertFalse(org_readers._neutral(org_direction.SERVICE_SCOPE))
        self.assertFalse(state["config"]["enabled"])
        f.request.assert_not_called()

    def test_a_change_outside_marketing_invalidates_an_outdated_standup_summary(self):
        from studio.org_runtime import Interrupted
        answer = self.prompt("coordinator",room=True)
        self.link("community-europe","x")
        with org_store.database(self.f.path) as db:
            with self.assertRaises(Interrupted):
                org_room.assert_current(db,answer,self.f.now)
        self.f.request.assert_not_called()

    def test_team_preference_survives_noise_and_handoff_without_reaching_a_blind_reader(self):
        f = self.f
        text = "The organizers requested Portuguese captions for Thursday sessions."
        def recalled(actor,room):
            return [n for n in self.prompt(actor,room=room)["memory"] if text in n["body"]]
        with org_store.database(f.path,write=True) as db:
            manager = org_store.member(db,"community-africa")
            org_store.remember(db,f.now,"owner","team",manager,"core","Group preference",text,"Organizer minutes")
            for i in range(10):
                org_store.remember(db,f.now+i+1,"owner","team",manager,"note","Design "+str(i),"Border width.","Design guide")
                org_store.remember(db,f.now+i+1,"owner","shared",manager,"core","General "+str(i),"Heading size.","Editorial guide")
        f.restart()
        for room in (True,False):
            pin, = recalled("community-africa",room)
            self.assertEqual((pin["source"],pin["scope"],pin["detail"]),("Organizer minutes","group","full"))
            for key in ("africa-workshops","community-spanish","coordinator","community","marketing"):
                self.assertFalse(recalled(key,room))
        with org_store.database(f.path,write=True) as db:
            replacement = org_store.retire(db,f.now+20,org_store.member(db,"community-africa"),
                                           "Change of manager",True,owner=True)
        f.restart()
        pin, = recalled(replacement,False)
        self.assertEqual(pin["source"],"Organizer minutes")
        self.assertFalse(recalled("africa-workshops",False))
        organization.act(f.swarm,dict(action="withdraw",note_id=pin["id"],version=self.view()["config"]["version"],
                                      request_id="retire-pin"),now=f.now+21)
        for room in (True,False):
            self.assertFalse(recalled(replacement,room))
        f.request.assert_not_called()

    def test_marketing_uses_its_own_team_pin_even_with_newer_parent_notes(self):
        f = self.f
        with org_store.database(f.path,write=True) as db:
            design = org_store.member(db,"design")
            manager = org_store.member(db,"marketing")
            key = org_store.remember(db,f.now,"owner","team",design,"core","Group convention",
                                     "本地小组希望提供字幕。","Workshop feedback")
            for i in range(8):
                org_store.remember(db,f.now+i+1,"owner","team",manager,"core","Topic "+str(i),"Layout.","Review")
        for room in (True,False):
            self.assertEqual([n["id"] for n in self.prompt("visual",room=room)["memory"]].count(key),1)
            self.assertNotIn(key,[n["id"] for n in self.prompt("media",room=room)["memory"]])
        f.request.assert_not_called()

    def test_blind_reader_receives_neutral_local_task_and_no_review_instructions(self):
        r = self.f
        task = "用手机查找如何试用 zkSYS。哪一步最难理解？"
        r.ask("africa-workshops",task)
        r.ask("africa-workshops",org_direction.FIELDWORK[0])
        turn = self.prompt("africa-workshops")
        self.assertTrue(turn["simulation"])
        self.assertIn(task,str(turn))
        self.assertFalse(any(org_readers._neutral(line) for line in (*org_direction.OUTREACH,*org_direction.FIELDWORK)))
        for ctx in (turn,self.prompt("africa-workshops",room=True)):
            for blocked in ("charter","direction","markets","email_followup","channel_work","VPN","expected result"):
                self.assertNotIn(blocked,json.dumps(ctx))

    def test_reader_question_keeps_setup_pending_for_a_separate_visit(self):
        f,actor = self.f,"africa-workshops"
        question = "¿Qué te llamó la atención en esta página?"
        org_inboxes.onboard(f.path,f.now)
        f.ask(actor,question)
        with org_store.database(f.path,write=True) as db:
            ctx,spec,prompt = org_brain.prepare(db,org_store.member(db,actor),[],f.now)
            self.assertIn(question,str(ctx["messages"]))
            self.assertNotIn("email_setup",ctx)
            self.assertNotIn("email_plan",spec["properties"])
            self.assertNotIn("email_plan",spec["required"])
            for subject in ("mailbox","earnings","money","syscoin","promotion","expected result"):
                self.assertNotIn(subject,prompt.lower())
            org_inboxes.acknowledge(db,actor,f.now,ctx,{})
            db.execute("UPDATE org_events SET unread=0 WHERE peer_id=?",(actor,))
        f.restart()
        self.assertIsNone(f.one("SELECT decided_at FROM org_enrollment WHERE member_id=?",actor)[0])
        self.assertIn("email_setup",self.prompt(actor))
        f.request.assert_not_called()

    def test_reader_can_receive_an_invitation_while_setup_is_deferred(self):
        f,actor = self.f,"africa-workshops"
        self.link(actor)
        f.update("UPDATE org_accounts SET handle='studio-reader@example.invalid' WHERE member_id=?",actor)
        org_inboxes.onboard(f.path,f.now)
        f.update("""INSERT INTO org_notifications
            (member_id,channel,source,at,received_at,sender,title,body,url,redacted,calendar)
            VALUES(?,'email','fixture',?,?,'','private title','private message','',0,1)""",actor,f.now,f.now)
        f.ask(actor,"Which step was confusing?")
        ctx = self.prompt(actor)
        self.assertNotIn("email_setup",ctx)
        self.assertNotIn("private message",str(ctx))
        self.assertEqual(ctx["inbox"]["notifications"][0]["kind"],"calendar invitation")
        with org_store.database(f.path,write=True) as db:
            org_inboxes.acknowledge(db,actor,f.now,ctx,{})
        self.assertEqual(f.one("SELECT seen_at FROM org_notifications WHERE member_id=?",actor)[0],f.now)
        self.assertIsNone(f.one("SELECT decided_at FROM org_enrollment WHERE member_id=?",actor)[0])
        f.request.assert_not_called()

    def test_save_preserves_custom_priority_and_leaves_stopped_on_restart(self):
        state = self.view()
        body = dict(version=state["config"]["version"],request_id="save-direction",
                    action="configure",goal="First, check access from Lagos.")
        saved = organization.act(self.f.swarm,body,now=self.f.now)
        self.f.restart()
        self.assertEqual(organization.act(self.f.swarm,body,now=self.f.now),saved)
        state = self.view()
        self.assertEqual(state["config"]["goal"],body["goal"])
        self.assertFalse(state["config"]["enabled"])
        self.assertEqual(self.prompt("marketing",room=True)["direction"],body["goal"])
        self.assertEqual(len(state["charter"]),11)
        self.assertFalse(self.f.tick())
        self.f.request.assert_not_called()

    def test_individual_choices_manager_fallback_and_link_confirmation(self):
        f = self.f
        for key in ("coordinator","engineering","marketing","community","developers"):
            self.link(key)
        self.assertEqual(org_inboxes.onboard(f.path,f.now),37)
        self.assertEqual(org_inboxes.onboard(f.path,f.now),0)
        self.assertEqual(self.view()["markets"]["coverage"]["email"]["choosing"],37)
        f.update("UPDATE org_control SET enabled=1")
        for key,choice in (("visual","Gmail"),("changes","Yahoo Mail"),("briefings","manager")):
            f.ask(key)
            self.assertTrue(f.tick(after=6,email_plan=choice))
            self.assertEqual(f.sent[-1]["you"]["id"],key)
            self.assertIn("Outlook (Hotmail)",f.sent[-1]["email_setup"])
        f.stop()
        f.restart()
        self.assertEqual(self.prompt("media")["email_followup"]["briefings"],"needs_manager")
        self.assertNotIn("briefings",self.prompt("design")["email_followup"])
        self.assertEqual(self.prompt("design")["email_followup"]["visual"],"proposed")
        self.assertNotIn("email_setup",self.prompt("visual"))
        counts = self.view()["markets"]["coverage"]
        self.assertEqual((counts["email"]["linked"],counts["email"]["proposed"],counts["email"]["needs_manager"]),(5,2,1))
        self.assertEqual(counts["marketing"]["email"],1)
        self.link("briefings")
        self.link("visual","x",issue="private error details")
        self.link("visual","reddit")
        self.assertNotIn("briefings",self.prompt("media")["email_followup"])
        overview = self.view()["markets"]
        self.assertEqual(overview["coverage"]["marketing"],dict(total=10,email=2,x=1,reddit=1,attention=1))
        for value in (overview,self.prompt("marketing"),self.prompt("coordinator",room=True)):
            self.assertNotIn("private error details",str(value))
            self.assertNotIn("private-credential",str(value))
            self.assertNotIn("@example.invalid",str(value))
        self.assertEqual(f.request.call_count,3)

    def test_late_proposal_and_inactive_members_do_not_count(self):
        f = self.f
        org_inboxes.onboard(f.path,f.now)
        packet = self.prompt("visual")
        self.link("visual")
        with org_store.database(f.path,write=True) as db:
            org_inboxes.acknowledge(db,"visual",f.now,packet,{"email_plan":"Gmail"})
            self.assertEqual(db.execute("SELECT plan FROM org_enrollment WHERE member_id='visual'").fetchone()[0],"")
            org_store.retire(db,f.now,org_store.member(db,"visual"),"Fixture retirement.",False,owner=True)
            other = org_store.hire(db,f.now,org_store.member(db,"design"),"staff",role="Video editor",owner=True)
        self.assertEqual(self.view()["markets"]["coverage"]["marketing"]["email"],0)
        self.assertIn("email_setup",self.prompt(other))
        self.assertIn("channel_work",self.prompt(other))

    def test_blank_or_address_requests_help_without_storing_an_address(self):
        f = self.f
        org_inboxes.onboard(f.path,f.now)
        for key,choice in (("visual",""),("changes","sensitive@example.invalid")):
            packet = self.prompt(key)
            with org_store.database(f.path,write=True) as db:
                org_inboxes.acknowledge(db,key,f.now,packet,{"email_plan":choice})
                org_inboxes.acknowledge(db,key,f.now,packet,{"email_plan":"Late reply"})
                detail = org_inboxes.view(db,key,f.now)["accounts"][0]["detail"]
                self.assertEqual(detail,"Manager help requested.")
        self.assertEqual(self.view()["markets"]["coverage"]["email"]["needs_manager"],2)
        self.f.request.assert_not_called()

    def test_existing_project_invitations_survive_the_personal_choice(self):
        f = self.f
        for key in ("coordinator","engineering","marketing","community","developers"):
            self.link(key)
        f.update("UPDATE org_accounts SET handle='Syscoin-'||handle")
        f.update("UPDATE org_accounts SET handle='studio-member-000000000000@example.invalid' WHERE member_id='marketing'")
        f.update("""INSERT INTO org_notifications(member_id,channel,source,at,received_at,sender,title,body,url,redacted,calendar)
                    VALUES('engineering','email','original',?,?,'','Existing invitation','','',1,1)""",f.now,f.now)
        self.assertEqual(org_inboxes.onboard(f.path,f.now),42)
        self.assertEqual(org_inboxes.onboard(f.path,f.now),0)
        self.assertFalse(f.tick())
        self.assertEqual(self.prompt("coordinator")["email_followup"]["engineering"],"choosing")
        self.assertEqual(self.view()["markets"]["coverage"]["email"]["choosing"],42)
        self.assertEqual(self.view()["markets"]["coverage"]["email"]["personal"],0)
        for key in ("coordinator","engineering","marketing","community","developers"):
            ctx = self.prompt(key)
            self.assertIn("work inbox",ctx["email_setup"])
            self.assertNotIn("@example.invalid",str(ctx))
            self.assertNotIn("email_setup",self.prompt(key,room=True))
        self.assertEqual(ctx["inbox"]["accounts"][0]["channel"],"email")
        packet = self.prompt("coordinator")
        with org_store.database(f.path,write=True) as db:
            org_inboxes.acknowledge(db,"coordinator",f.now,packet,{"email_plan":"Outlook"})
        f.restart()
        self.assertFalse(f.tick())
        self.assertNotIn("email_setup",self.prompt("coordinator"))
        counts = self.view()["markets"]["coverage"]["email"]
        self.assertEqual((counts["linked"],counts["personal"],counts["proposed"],counts["choosing"]),(5,0,1,41))
        with org_store.database(f.path) as db:
            existing = org_inboxes.view(db,"coordinator",f.now)["accounts"][0]
            invite = org_inboxes.view(db,"engineering",f.now)
        self.assertEqual(existing["state"],"connected")
        self.assertIn("Outlook",existing["detail"])
        self.assertEqual(invite["unread"],1)
        self.assertTrue(invite["items"][0]["calendar"])
        self.assertEqual(len(f.rows("SELECT 1 FROM org_accounts")),5)
        self.assertFalse(self.view()["config"]["enabled"])
        f.request.assert_not_called()

    def test_stale_work_inbox_and_unsupported_choices_do_not_overwrite_active_links(self):
        f = self.f
        org_inboxes.onboard(f.path,f.now)
        first = self.prompt("visual")
        self.link("visual")
        f.update("UPDATE org_accounts SET handle='syscoin-test@example.invalid' WHERE member_id='visual'")
        with org_store.database(f.path,write=True) as db:
            org_inboxes.acknowledge(db,"visual",f.now,first,{"email_plan":"Gmail"})
        self.assertEqual(self.prompt("design")["email_followup"]["visual"],"choosing")
        second = self.prompt("visual")
        f.update("UPDATE org_accounts SET handle='chosen@example.invalid' WHERE member_id='visual'")
        with org_store.database(f.path,write=True) as db:
            org_inboxes.acknowledge(db,"visual",f.now,second,{"email_plan":"Gmail"})
        self.assertNotIn("visual",self.prompt("design")["email_followup"])
        self.assertNotIn("email_setup",self.prompt("visual"))
        self.assertEqual(self.view()["markets"]["coverage"]["email"]["personal"],1)
        self.assertEqual(f.rows("SELECT plan FROM org_enrollment WHERE member_id='visual'")[0]["plan"],"")
        for key,answer in (("changes","a"*120),("briefings","https://example.invalid/login"),("auxpow",None)):
            current = self.prompt(key)
            with org_store.database(f.path,write=True) as db:
                org_inboxes.acknowledge(db,key,f.now,current,{"email_plan":answer})
                self.assertEqual(org_inboxes.view(db,key,f.now)["accounts"][0]["detail"],"Manager help requested.")
        self.assertEqual(self.view()["markets"]["coverage"]["email"]["needs_manager"],3)
        f.request.assert_not_called()

    def test_standup_rechecks_only_the_mailbox_state_visible_to_the_speaker(self):
        from studio.org_runtime import Interrupted
        f = self.f
        org_inboxes.onboard(f.path,f.now)
        before = {key:self.prompt(key,room=True) for key in ("coordinator","marketing","engineering","design","visual")}
        with org_store.database(f.path) as db:
            for context in before.values():
                org_room.assert_current(db,context,f.now)
        self.link("visual")
        with org_store.database(f.path) as db:
            for key in ("coordinator","marketing","design"):
                with self.assertRaises(Interrupted):
                    org_room.assert_current(db,before[key],f.now)
            for key in ("engineering","visual"):
                org_room.assert_current(db,before[key],f.now)
        f.request.assert_not_called()

    def test_deferred_preference_is_no_provider_or_permission(self):
        f = self.f
        org_inboxes.onboard(f.path,f.now)
        first = self.prompt("visual")
        with org_store.database(f.path,write=True) as db:
            org_inboxes.acknowledge(db,"visual",f.now,first,{"email_plan":"Defer until owner approval."})
            self.assertEqual(org_inboxes.view(db,"visual",f.now)["accounts"][0]["detail"],"Defer until owner approval.")
        self.assertEqual(self.prompt("design")["email_followup"]["visual"],"deferred")
        self.assertNotIn("email_setup",self.prompt("visual"))
        summary = self.view()["markets"]["coverage"]["email"]
        self.assertEqual((summary["deferred"],summary["linked"],summary["proposed"]),(1,0,0))
        f.request.assert_not_called()

    def test_reinvestment_follows_role_and_keeps_simulated_feedback_independent(self):
        guide = self.view()["funding"]
        for room in (True,False):
            self.assertEqual(self.prompt("coordinator",room=room)["funding"],guide)
            for key,anchor in [("engineering","servers"),("developers","bridge"),("marketing","tools"),
                               ("community","workshop"),("rpc","bandwidth"),("app-ideas","bridge"),("visual","tools")]:
                ctx = self.prompt(key,room=room)
                brief = ctx["funding"]
                self.assertIn(anchor,brief["use"].lower())
                self.assertIn("receive crypto directly", brief["earning"][1])
                self.assertIn("converting some earnings later", brief["earning"][1])
                self.assertIn("disclosed paid promotion",str(brief["earning"]))
                self.assertEqual("managers" in brief,key in ("engineering","developers","marketing","community"))
                self.assertEqual(brief["review"],guide["review"])
            reader = self.prompt("africa-workshops",room=room)
            self.assertNotIn("funding",reader)
            self.assertNotIn("review",reader)
        for line in [*guide["earning"],*guide["uses"].values(),guide["review"],guide["managers"]]:
            self.assertFalse(org_readers._neutral(line))
        with org_store.database(self.f.path,write=True) as db:
            general = org_store.hire(db,self.f.now,org_store.member(db,"coordinator"),"staff",
                                     role="Studio planner",owner=True)
        self.assertIn("use",self.prompt(general)["funding"])
        self.assertNotIn("managers",self.prompt(general)["funding"])
        self.f.request.assert_not_called()

    def test_personal_funding_plan_reaches_manager_and_keeps_exact_revisions(self):
        f = self.f
        f.update("UPDATE org_minds SET next_at=?",f.now+9000)
        f.update("UPDATE org_control SET enabled=1")
        f.ask("app-ideas","Which work could sustain the prototype?")
        plan = dict(title="Bounty for a wallet guide",kind="funding",
                    body="Possible client bounty. Net amount unknown. Compare the fee with the value of a pilot.")
        self.assertTrue(f.tick(after=6,deliverable=plan,messages=[scripted.mail("developer-products")]))
        self.assertEqual(f.sent[-1]["you"]["id"],"app-ideas")
        self.assertTrue(f.tick(after=6))
        received = f.sent[-1]["my_work"]["inspect"]
        self.assertEqual(f.sent[-1]["you"]["id"],"developer-products")
        self.assertEqual((received["kind"],received["body"]),("funding",plan["body"]))
        f.restart()
        f.ask("app-ideas","Please refine the expected benefit.")
        self.assertTrue(f.tick(after=6,deliverable={**plan,"revision_of":received["id"],
                                                    "body":"Compare the number of returning builders after a week."}))
        f.stop()
        f.restart()
        gallery = organization.read(f.swarm,"work",{"sector":"all","kind":"funding"},now=f.now)
        latest, = gallery["items"]
        self.assertEqual((latest["member_id"],latest["version"],latest["kind"]),("app-ideas",2,"funding"))
        history = organization.read(f.swarm,"work",{"history":str(received["id"])},now=f.now)
        self.assertEqual([w["version"] for w in history["items"]],[1,2])
        self.assertEqual(self.view()["metrics"]["decisions"],0)
        self.assertFalse(self.view()["config"]["enabled"])
        self.assertEqual(f.request.call_count,3)
