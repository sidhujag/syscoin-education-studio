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

    def test_blind_reader_receives_neutral_local_task_and_no_review_instructions(self):
        r = self.f
        task = "用手机查找如何试用 zkSYS。哪一步最难理解？"
        r.ask("africa-workshops",task)
        r.ask("africa-workshops",org_direction.FIELDWORK[1])
        turn = self.prompt("africa-workshops")
        self.assertTrue(turn["simulation"])
        self.assertIn(task,str(turn))
        self.assertFalse(any(org_readers._neutral(line) for line in (*org_direction.OUTREACH,*org_direction.FIELDWORK)))
        for ctx in (turn,self.prompt("africa-workshops",room=True)):
            for blocked in ("charter","direction","markets","email_followup","channel_work","VPN","expected result"):
                self.assertNotIn(blocked,json.dumps(ctx))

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
