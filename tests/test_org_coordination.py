"""Run a real private organization against synthetic Studio records and scripted turns."""

from unittest import TestCase
from uuid import uuid4

from studio import org_brain, org_projects, org_room, org_store, organization
from tests import test_org_runtime as turns, test_org_source as sources


class Coordination(TestCase):
    def setUp(self):
        r = self.r = turns.OrganizationRuntime()
        self.addCleanup(r.doCleanups)
        r.setUp()
        r.update("UPDATE org_control SET enabled=0")
        # Nothing other than assigned work becomes due in this short scenario.
        r.update("UPDATE org_minds SET next_at=?, review_at=?",r.now+86400,r.now+86400)

    def call(self, action, **kw):
        data = dict(request_id=uuid4().hex, version=self.r.one("SELECT version FROM org_control")[0], action=action)
        return organization.act(self.r.swarm,{**data,**kw},now=self.r.now)

    def create(self, track="joint", **kw):
        args = {"track":track,"title":"The two targets", "body":"Explain who checks what in merge mining.", **kw}
        return self.call("brief",**args)["project_id"]

    def source(self):
        fixture = sources.SourcePacket()
        fixture.page = self.r.swarm.catalog["auxpow-core"]
        with org_store.database(self.r.path, write=True) as db:
            run = fixture.seed(db, updated_at=self.r.now)
        data = organization.read(self.r.swarm, "sources", now=self.r.now)
        row, = [s for s in data["items"] if s["id"]==run]
        return dict(source_id=run,source_version=row["version"])

    def item(self, key=1):
        page = organization.read(self.r.swarm, "studio", {"project_id":str(key)}, now=self.r.now)
        return page["items"][0]

    def decide(self, decision, **kw):
        args = dict(project_id=1,revision=self.item()["revision"],decision=decision)
        return self.call("review_brief",**{**args,**kw})

    def turn(self, actor, *, key=1, lead="", status="", note="Review each target.", **response):
        run = self.r
        run.update("UPDATE org_control SET enabled=1")
        action = dict(action="update", id=key, title="", body=note, status=status, lead_id=lead)
        self.assertTrue(run.tick(after=6,project=action, **response))
        self.assertEqual(run.sent[-1]["you"]["id"], actor)
        return run.sent[-1]

    def test_a_funding_plan_cannot_advance_a_commissioned_result(self):
        self.create()
        self.turn("coordinator",lead="engineering",status="active")
        self.turn("engineering",deliverable=dict(kind="funding",title="Server costs",body="Estimate hosting."))
        self.assertEqual(self.item()["phase"],"engineering")
        self.assertIsNone(self.item()["work"]["engineering"])
        self.assertFalse(self.r.rows("SELECT * FROM org_work"))
        self.assertTrue(self.r.rows("SELECT 1 FROM org_events WHERE kind='returned' AND body LIKE '%funding%'"))


    def test_existing_source_to_two_teams_and_exact_owner_review(self):
        source = self.source()
        self.assertEqual(self.create(**source),1)
        self.assertFalse(self.r.process())
        self.assertFalse(self.r.request.called)
        self.assertEqual(self.item()["phase"],"plan")
        plan = self.turn("coordinator",lead="engineering",status="active")
        brief, = plan["studio"]["briefs"]
        self.assertIn(sources.QUOTE, str(brief["investigation"]))
        self.assertNotIn("Private reviewer",str(plan))
        self.assertNotIn("inbox",plan["studio"]["signals"])
        self.r.restart()
        lead = self.turn("engineering",deliverable=turns.BRIEF)
        self.assertEqual(lead["studio"]["briefs"][0]["next_team"],"engineering")
        self.assertEqual(lead["studio"]["briefs"][0]["investigation"]["id"], source["source_id"])
        self.assertNotIn("outreach",lead["studio"]["signals"])
        self.assertEqual(self.item()["phase"], "check_engineering")
        review = self.turn("coordinator",lead="marketing",status="active")
        self.assertEqual(review["my_work"]["inspect"]["id"], 1)
        self.assertEqual(self.item()["phase"],"marketing")
        draft = self.turn("marketing",deliverable=dict(kind="design", title="Shared work", body="Using Work #1, compare the two checks."))
        self.assertEqual(draft["my_work"]["inspect"]["body"], turns.BRIEF["body"])
        self.assertNotIn("testnet",draft["studio"]["signals"])
        self.assertNotIn(turns.BRIEF["code"],str(draft))
        self.assertEqual(self.item()["phase"],"check_marketing")
        self.r.restart()
        final = self.turn("coordinator",status="done")
        self.assertEqual(final["my_work"]["inspect"]["id"],2)
        entry = self.item()
        self.assertEqual(entry["phase"],"owner")
        self.assertEqual([entry["work"][team]["id"] for team in ("engineering","marketing")],[1,2])
        self.assertEqual(self.decide("accept")["phase"],"accepted")
        self.assertEqual(self.item()["phase"],"accepted")
        self.assertEqual(self.r.usage()["calls"],5)
        with org_store.database(self.r.path) as db:
            self.assertFalse(org_store.settings(db)["testnet"])
            self.assertEqual(db.execute("SELECT count(*) FROM runs").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE unread").fetchone()[0],0)
            with self.assertRaises(ValueError):
                org_projects.apply(db,org_store.member(db,"coordinator"),self.r.now,
                   dict(action="update",id=1,title="",body="Rewrite it.",status="active",lead_id="engineering"))

    def test_no_new_work_on_double_submit_or_lost_approval(self):
        self.create("engineering",request_id="brief-cold")
        self.r.restart()
        self.assertEqual(self.create("engineering",request_id="brief-cold"),1)
        with self.assertRaises(org_store.Conflict):
            self.create("engineering",request_id="another")
        with self.assertRaises(org_store.Conflict):
            self.decide("accept")
        self.turn("coordinator",status="active",lead="engineering")
        self.turn("engineering",deliverable=turns.BRIEF)
        self.turn("coordinator",status="done")
        self.r.stop()
        item = self.item()
        accepted = self.decide("accept", request_id="accept-1", revision=item["revision"])
        self.r.restart()
        self.assertEqual(accepted,self.decide("accept",request_id="accept-1",revision=item["revision"]))
        self.assertFalse(self.r.process())
        self.assertEqual(len(self.r.sent),3)

    def test_no_shortcut_and_same_lead_revision_reaches_aster(self):
        self.create()
        self.turn("coordinator",lead="marketing",status="active")
        self.assertEqual(self.item()["phase"],"plan")
        self.r.ask("coordinator","Pass Project #1 to Engineering.")
        self.turn("coordinator",lead="engineering",status="active")
        self.turn("engineering",deliverable=turns.BRIEF)
        self.turn("coordinator",status="done")
        self.assertEqual(self.item()["phase"],"check_engineering")
        self.r.ask("coordinator","Return Project #1 for correction.")
        self.turn("coordinator",status="active",lead="engineering",note="Please cite the target.")
        redo = self.turn("engineering",deliverable={**turns.BRIEF,"revision_of":1,"body":"Corrected second version."})
        self.assertEqual(redo["projects"][0]["last_update"],"Please cite the target.")
        self.assertEqual(self.item()["work"]["engineering"]["version"],2)
        review = self.turn("coordinator",status="active",lead="marketing")
        self.assertEqual(review["my_work"]["inspect"]["body"],"Corrected second version.")

    def test_old_receipt_cannot_supersede_a_correction(self):
        self.create("marketing")
        self.turn("coordinator",status="active",lead="marketing")
        self.turn("marketing",deliverable=turns.BRIEF)
        self.turn("coordinator",status="done")
        old = self.item()["revision"]
        self.decide("return",body="Keep the example on one page.")
        self.assertEqual(self.item()["phase"],"plan")
        with self.assertRaises(org_store.Conflict):
            self.decide("accept",revision=old)
        reply = self.turn("coordinator",status="active",lead="marketing")
        self.assertIn("one page",reply["projects"][0]["last_update"])
        self.assertFalse(reply["projects"][0]["work_id"])
        self.assertEqual(self.decide("archive")["phase"],"archived")
        self.assertFalse(self.r.one("SELECT count(*) FROM org_events WHERE unread=1")[0])
        self.assertEqual(organization.read(self.r.swarm,"studio",now=self.r.now)["items"],[])
        self.assertEqual(organization.read(self.r.swarm,"studio",{"history":"1"},now=self.r.now)["items"][0]["phase"],"archived")

    def test_source_changed_before_send_stays_uncharged(self):
        self.create("engineering",**self.source())
        self.r.update("UPDATE org_control SET enabled=1")
        self.assertTrue(self.r.tick(before=lambda:self.r.update("UPDATE runs SET status='failed'")))
        self.assertEqual(self.r.sent,[])
        self.assertEqual(self.r.usage()["calls"],0)
        self.assertEqual(self.item()["issue"],"source")
        self.assertIsNone(self.item()["source"])
        self.assertTrue(self.r.tick(after=6))
        self.assertNotIn(sources.QUOTE,str(self.r.sent[-1]))
        self.assertEqual(self.decide("archive")["phase"],"archived")

    def test_withdrawal_during_turn_preserves_spend_and_discards_late_work(self):
        self.create("joint")
        self.turn("coordinator",status="active",lead="engineering")
        self.turn("engineering",deliverable=turns.BRIEF,during=lambda:self.decide("archive"))
        self.assertEqual(self.r.one("SELECT count(*) FROM org_work")[0],0)
        self.assertEqual(self.item()["phase"],"archived")
        self.assertEqual(self.r.usage()["calls"],2)
        self.assertEqual(self.r.usage()["output_tokens"],2 * turns.USAGE[1])

    def test_newer_unsubmitted_work_cannot_inherit_owner_acceptance(self):
        self.create("engineering")
        self.turn("coordinator",status="active",lead="engineering")
        self.turn("engineering",deliverable=turns.BRIEF)
        self.turn("coordinator",status="done")
        self.r.ask("engineering")
        self.assertTrue(self.r.tick(after=6,deliverable={**turns.BRIEF,"revision_of":1}))
        self.assertEqual(self.item()["issue"],"revision")
        with self.assertRaises(org_store.Conflict):
            self.decide("accept")
        self.assertEqual(self.decide("return",body="Recheck the updated finding.")["phase"],"plan")

    def test_standup_sees_snapshot_without_research_text_and_never_consumes_work(self):
        self.create("joint",**self.source())
        with org_store.database(self.r.path) as db:
            for key in ("coordinator","engineering","marketing","protocol","auxpow","community","developers"):
                who = org_store.member(db,key)
                speaker = org_room.prepare(db,who,{"question":"Any updates?"},self.r.now,None,[])
                active = org_brain.prepare(db,who,{},self.r.now)[0]
                allowed = key in ("coordinator","engineering","marketing")
                self.assertEqual("studio" in speaker,allowed,key)
                self.assertEqual("studio" in active,allowed,key)
                self.assertNotIn(sources.QUOTE,str(speaker))
                self.assertEqual(sources.QUOTE in str(active),key=="coordinator")
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE unread").fetchone()[0],1)
        self.assertFalse(self.r.process())

    def _withdraw_experiment(self, stage):
        from tests.test_org_cases import BRIEF, ISSUE
        r = self.r
        self.call("case_create",url=ISSUE,**BRIEF)
        self.call("assign_experiment",case_id=1,revision=1,goal="successful_quickstarts",target=3)
        self.call("ask",member_id="marketing",body="How is the experiment going?")
        def withdraw():
            self.call("review_experiment",case_id=1,experiment_id=1,decision="cancel")
        def reply(name,model,context,schema,instructions,*,before_send,**kwargs):
            self.assertEqual(context["studio"]["signals"]["weekly"]["experiment"]["status"],"running")
            if stage == "prepare":
                withdraw()
            before_send()
            if stage == "sent":
                withdraw()
            return {"answer":"Our experiment is running."},turns.USAGE
        r.request.side_effect = reply
        self.assertTrue(r.tick())
        r.restart()
        self.assertEqual(tuple(r.one("SELECT status,answer FROM org_questions")),("cancelled",""))
        self.assertEqual(r.usage()["calls"],int(stage=="sent"))

    def test_experiment_withdrawn_while_preparing_does_not_bill(self):
        self._withdraw_experiment("prepare")

    def test_experiment_withdrawn_after_sending_does_not_return_stale_answer(self):
        self._withdraw_experiment("sent")

    def test_standalone_stays_independent_and_unchanged(self):
        other = self.r.path.parent / "separate.sqlite"
        org_store.init(other,self.r.now)
        self.r.swarm.db_path=other
        with self.assertRaises(ValueError):
            self.call("brief",track="engineering",title="Check",body="Look at an issue.")
        for page in ("studio","sources"):
            with self.assertRaises(ValueError):
                organization.read(self.r.swarm,page)
        with org_store.database(other) as db:
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='org_briefs_workflow'").fetchone())
            self.assertFalse(org_store.settings(db)["enabled"])

    def test_large_private_program_yields_to_both_required_drafts_on_return(self):
        self.create()
        self.turn("coordinator",lead="engineering",status="active")
        technical = dict(turns.BRIEF,body="🌍"*4480,code="🔧"*9000)
        self.turn("engineering",deliverable=technical)
        self.turn("coordinator",lead="marketing",status="active")
        self.turn("marketing",deliverable=dict(kind="design",title="Two targets",body="🌐"*4480))
        self.turn("coordinator",status="done")
        self.decide("return",body="Check the technical finding against the published wording.")
        self.r.restart()
        self.turn("coordinator",lead="engineering",status="active")
        redo = self.turn("engineering",deliverable=dict(turns.BRIEF,revision_of=1))
        self.assertFalse(redo["studio"]["briefs"][0]["issue"])
        docs = [redo["my_work"]["inspect"],*redo["my_work"]["also_attached"]]
        self.assertEqual({d["id"] for d in docs},{1,2})
        self.assertTrue(all(len(d["body"])==4480 for d in docs))
        self.assertNotIn(technical["code"],str(redo))
        self.assertEqual(self.r.one("SELECT source_code FROM org_work WHERE id=1")[0],technical["code"])
        self.assertEqual(self.item()["phase"],"check_engineering")

    def test_released_hold_restores_exact_review_once_and_respects_stop(self):
        from studio import attention
        source = self.source()
        self.create("joint", **source)
        self.turn("coordinator",lead="engineering",status="active")
        self.turn("engineering",deliverable=turns.BRIEF)
        event_id = self.r.one("SELECT assignment_id FROM org_projects")[0]
        key = attention.enqueue(self.r.path,event_key="action",title="Review",body="Owner clarification",
                                category="release_authority",run_id=source["source_id"],mode="openai")
        self.assertTrue(self.r.tick(after=6))
        self.assertNotIn(sources.QUOTE,str(self.r.sent[-1]))
        self.assertFalse(self.r.tick(after=20))
        self.r.stop()
        attention.act(self.r.path,key,"resolve")
        self.r.restart()
        self.assertFalse(self.r.tick(after=65))
        self.assertEqual(self.r.usage()["calls"],3)
        review = self.turn("coordinator",lead="marketing",status="active")
        self.assertIn(sources.QUOTE,str(review))
        self.assertEqual([m["id"] for m in review["messages"]],[event_id])
        self.assertIsNone(self.r.one("SELECT recheck_at FROM org_briefs_workflow")[0])
        self.assertEqual(self.item()["phase"],"marketing")

    def test_multiple_assignments_cannot_acknowledge_one_another(self):
        for name in ("Check roles","Explain fees","Verify examples"):
            self.create("engineering", title=name)
        for key in (1,2,3):
            view = self.turn("coordinator",key=key,lead="engineering",status="active")
            self.assertEqual([m["project_id"] for m in view["messages"]],[key])
            self.assertEqual(self.r.one("SELECT count(*) FROM org_events WHERE peer_id='coordinator' AND unread")[0],3-key)
            self.r.restart()
        self.assertEqual(self.r.one("SELECT count(*) FROM org_events WHERE peer_id='engineering' AND unread")[0],3)

    def test_expert_handoff_lists_source_pins_without_disclosing_another_brief(self):
        from studio import attention
        self.create("engineering")
        self.turn("coordinator",lead="engineering",status="active")
        self.turn("engineering",deliverable=turns.BRIEF)
        self.turn("coordinator",status="done")
        self.call("stop")
        source = self.source()
        other = self.create("marketing",title="Internal creative direction",**source)
        info = self.item()
        for family, ref in [("work",info["work"]["engineering"]["id"]),("update",info["revision"])]:
            self.r.update("INSERT INTO org_brief_links VALUES(?,?,?)",family,ref,other)
        self.decide("accept")
        def save():
            return organization.read(self.r.swarm,"handoff",
                {"project_id":"1","revision":str(self.item()["revision"])},now=self.r.now)
        receipt = save()
        self.assertIsNone(receipt["investigation"])
        self.assertEqual(receipt["related_sources"],[dict(project_id=other,run_id=source["source_id"],
                                                          version=source["source_version"])])
        self.assertNotIn("Internal creative direction",str(receipt))
        attention.enqueue(self.r.path,event_key="related",title="Review",body="Owner question",
            category="release_authority",run_id=source["source_id"],mode="openai")
        with self.assertRaises(org_store.Conflict):
            save()

    def test_local_handoff_is_a_receipt_for_exact_accepted_work(self):
        from studio import attention
        s = self.source()
        self.create(**s)
        self.turn("coordinator",lead="engineering",status="active")
        self.turn("engineering",deliverable=turns.BRIEF)
        self.turn("coordinator",lead="marketing",status="active")
        self.turn("marketing",deliverable=dict(kind="design",title="One header",body="Two targets."))
        self.turn("coordinator",status="done",note="Both teams covered the two targets.")
        self.call("stop")
        def save():
            return organization.read(self.r.swarm,"handoff",query,now=self.r.now)
        query = {"project_id":"1","revision":str(self.item()["revision"])}
        with self.assertRaises(org_store.Conflict):
            save()
        self.decide("accept")
        with self.assertRaises(org_store.Conflict):
            save()
        self.r.restart()
        query["revision"] = str(self.item()["revision"])
        data = save()
        self.assertEqual(data["work"]["engineering"]["body"],turns.BRIEF["body"])
        self.assertEqual(data["work"]["marketing"]["body"],"Two targets.")
        self.assertEqual(data["review"]["body"],"Both teams covered the two targets.")
        self.assertEqual(data["investigation"]["version"],s["source_version"])
        self.assertNotIn("Private reviewer",str(data))
        self.assertNotIn("source_code",str(data))
        self.assertNotIn("input_data",str(data))
        item = attention.enqueue(self.r.path,event_key="hold",title="Review",body="Owner question",
            category="release_authority",run_id=s["source_id"],mode="openai")
        with self.assertRaises(org_store.Conflict):
            save()
        attention.act(self.r.path,item,"resolve")
        self.assertEqual(data,save())
        self.r.now += 3600
        self.call("retire",member_id="marketing",replace=True,body="Transfer the marketing role.")
        self.assertEqual(data["revision"],self.item()["revision"])
        self.assertEqual(data,save())
        self.assertEqual(self.r.usage()["calls"],5)
        self.assertFalse(self.r.one("SELECT enabled FROM org_control")[0])

    def test_specialist_instructions_park_and_return_without_sharing_other_work(self):
        from studio import attention
        s = self.source()
        self.create(**s)
        self.turn("coordinator",lead="engineering",status="active")
        self.turn("engineering",messages=[turns.mail("protocol","Compare the two checks.")])
        phrase = "This note belongs to the comparison."
        self.r.tick(after=6,memory=phrase,messages=[turns.mail("engineering",phrase)])
        self.assertEqual(self.r.sent[-1]["you"]["id"],"protocol")
        item = attention.enqueue(self.r.path,event_key="hold",title="Review",body="Owner question",
            category="release_authority",run_id=s["source_id"],mode="openai")
        self.r.tick(after=6)
        self.assertNotIn(phrase,str(self.r.sent[-1]))
        self.assertEqual(self.r.one("SELECT count(*) FROM org_held_events")[0],1)
        self.call("stop")
        attention.act(self.r.path,item,"resolve")
        self.r.restart()
        self.assertFalse(self.r.tick(after=65))
        self.call("start",budget=20)
        self.assertTrue(self.r.tick(after=6))
        self.assertEqual(self.r.sent[-1]["you"]["id"],"coordinator")
        self.assertTrue(self.r.tick(after=6))
        self.assertIn(phrase,str(self.r.sent[-1]["messages"]))
        self.assertEqual(self.r.one("SELECT count(*) FROM org_held_events")[0],0)
        self.assertFalse(self.r.tick(after=6))
