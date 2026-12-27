"""Private assignment history from ordinary Studio writes, without an external worker."""
import json
import os
from hashlib import sha256
from tests import historical_hosted_receipts as archived
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_source, org_activity as activity, org_cases, org_chat, org_coding, org_coordination
from studio import org_engineering, org_knowledge, org_projects, org_store as store
from tests import test_org_cases as cases, test_org_project_sources as sources
from tests import test_org_projects as projects, org_quality_fixture as quality


class Activity(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo", "subprocess.Popen"):
            self.enterContext(patch(target, side_effect=AssertionError("Stay offline.")))
        self.p = self.fixture(projects.OrganizationProjects)
        self.db = self.p.db

    def fixture(self, cls):
        fixture = cls()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        return fixture

    def keys(self, actor="", **kwargs):
        return [c["key"] for c in activity.cards(self.db, self.p.now, actor, **kwargs)]

    def detail(self, key, before=0):
        return activity.detail(self.db, self.p.now, key, before)

    def hidden(self, key):
        self.assertIsNone(activity.card(self.db, self.p.now, key))
        self.assertNotIn(key, self.keys())
        with self.assertRaises(store.Conflict):
            self.detail(key)

    def test_unrelated_chat_and_private_drafts_do_not_infer_an_assignment(self):
        store.event(self.db, self.p.now, "owner", "message", "Work", "Finish project #2.", peer="auxpow")
        self.p.work("auxpow")
        self.assertFalse(self.keys())
        self.hidden("work:1")
        self.assertEqual(activity.member(self.db, "auxpow"),
                         dict(id="auxpow", name="Bina Voss", role="Protocol engineer", active=True))
        for actor in ("unknown", "owner", None):
            with self.assertRaises(store.Conflict):
                self.keys(actor)

    def test_confirmed_submission_manager_outcome_and_reopening(self):
        self.p.decide("protocol", title="Compare clients", lead="auxpow", status="active")
        work = self.p.work("auxpow")
        self.p.decide("auxpow", 1, body="Compared two clients.", work=work)
        self.p.decide("protocol", 1, body="Checked both responses.", status="done")
        self.assertEqual(self.keys("protocol"), ["project:1"])
        self.assertEqual(self.keys("auxpow"), ["project:1", "work:1"])
        self.assertFalse(self.keys("engineering"))
        item = self.detail("project:1")
        self.assertEqual(item["card"], dict(key="project:1", title="Compare clients", state="done",
                         closed=True, updated=self.p.now, creator="protocol", supervisor="protocol",
                         assignees=["auxpow"]))
        self.assertEqual([e["actor"] for e in item["events"]], ["protocol", "auxpow", "protocol"])
        self.assertEqual(item["events"][0]["body"], "Checked both responses.")
        submitted = self.detail("work:1")
        self.assertNotIn("Private source text.", str(submitted))
        self.assertNotIn("Recorded output", str(submitted))
        self.p.work("auxpow", previous=work)
        self.hidden("work:1")
        self.hidden("work:2")
        self.p.decide("auxpow", 1, body="Review the updated example.")
        self.assertFalse(self.detail("project:1")["card"]["closed"])

    def test_owner_submission_is_not_ordinary_owner_chat(self):
        key = self.p.work("engineering")
        archived.owner_update(self.db, self.p.now, self.p.person("engineering"), {},
                              dict(to="owner", subject="Results", body="Private update text.", attach_work=-1), key)
        self.assertEqual(self.keys(), ["work:1"])
        result = self.detail("work:1")
        self.assertIn("Private implementation detail.", result["summary"])
        self.assertNotIn("Private update text.", str(result))
        self.p.work("engineering", previous=key)
        self.assertFalse(self.keys())

    def test_retired_investigation_stays_withheld_without_hiding_current_brief(self):
        from studio import org_lineage
        db, now = self.db, self.p.now
        request = dict(track="joint", title="Scope", body="An outdated investigation.")
        with self.assertRaises(store.Conflict):
            archived.brief(db, now, dict(request, source_id="old", source_version="1"))
        old = archived.brief(db, now, request)["project_id"]
        new = archived.brief(db, now, dict(request, title="Current", body="Fresh."))["project_id"]
        # Reopen an old desktop-linked row whose source can no longer be read.
        db.execute("UPDATE org_briefs_workflow SET source_id='old',source_version='1' WHERE project_id=%s", (old,))
        self.hidden(f"project:{old}")
        self.assertIn(f"project:{new}", self.keys())
        self.assertFalse(org_lineage._state(db, now, old)[0])
        self.assertTrue(org_lineage._state(db, now, new)[0])
        # The live owner detail and source fence, not a retired hosted
        # context, must withhold the old brief and preserve the current one.
        self.assertEqual(org_coordination.evidence_issue(db,now,org_coordination.brief(db,old)),"source")
        self.assertEqual(org_coordination.evidence_issue(db,now,org_coordination.brief(db,new)),"")
        self.assertNotIn(request["body"],str(activity.cards(db,now)))
        self.assertEqual(self.detail(f"project:{new}")["summary"],"Fresh.")
        db.execute("UPDATE org_briefs_workflow SET source_id='' WHERE project_id=%s", (old,))
        self.hidden(f"project:{old}")
        self.assertFalse(org_lineage._state(db, now, old)[0])

    def test_joint_brief_preserves_both_submissions_until_return_for_revision(self):
        archived.brief(self.db, self.p.now, dict(track="joint", title="Release", body="Check and explain."))

        def update(actor, lead="", status="", work=None):
            self.p.now += 1
            row = org_coordination.brief(self.db, 1)
            evidence = [dict(id=i) for i in org_coordination.work_refs(row)]
            context = dict(studio=dict(briefs=[dict(project_id=1, revision=row["revision"])]),
                           my_work=dict(also_attached=evidence))
            org_projects.apply(self.db, self.p.person(actor), self.p.now,
                dict(action="update", id=1, title="", body="Follow the approved scope.",
                     lead_id=lead, status=status), work, context=context)

        update("coordinator", "engineering", "active")
        update("engineering", work=self.p.work("engineering"))
        update("coordinator", "marketing", "active")
        update("marketing", work=self.p.work("marketing"))
        update("coordinator", status="done")
        self.assertEqual(self.keys(), ["project:1", "work:2", "work:1"])
        self.assertEqual(self.keys("engineering"), ["work:1"])
        self.assertEqual(self.detail("project:1")["card"]["state"], "owner")
        row = org_coordination.brief(self.db, 1)
        org_coordination.owner_review(self.db, self.p.now, dict(project_id=1, revision=row["revision"],
                                                              decision="return", body="Revise both."))
        self.assertEqual(self.keys(), ["project:1"])
        self.assertEqual(self.detail("project:1")["events"][0]["actor"], "owner")

    def test_manager_change_preserves_the_actual_proposer_and_current_supervisor(self):
        self.p.decide("protocol", title="Keep receipt", lead="auxpow")
        successor = self.p.depart("protocol", replace=True)
        self.assertFalse(activity.member(self.db, "protocol")["active"])
        self.assertEqual(self.keys("protocol"), self.keys(successor))
        detail = self.detail("project:1")
        self.assertEqual(detail["card"]["creator"], "protocol")
        self.assertEqual(detail["card"]["supervisor"], successor)
        self.assertEqual([e["actor"] for e in detail["events"]], ["studio", "protocol"])

    def test_tied_pages_and_current_lead_after_handoff(self):
        for i in range(14):
            org_projects.apply(self.db, self.p.person("protocol"), self.p.now,
                dict(action="create", id=0, title=f"Scope {i}", body="Read both.", status="active", lead_id="auxpow"))
        complete = self.keys()
        self.assertEqual(complete, sorted(complete, reverse=True))
        items, cursor = [], None
        while page := activity.cards(self.db, self.p.now, "auxpow", before=cursor, limit=3):
            items.extend(row["key"] for row in page)
            cursor = (page[-1]["updated"], page[-1]["key"])
        self.assertEqual(items, complete)
        self.p.decide("protocol", 1, lead="zk-research")
        self.assertEqual(self.keys("zk-research"), ["project:1"])
        self.assertNotIn("project:1", self.keys("auxpow"))
        self.assertEqual(self.keys()[0], "project:1")

    def test_history_cursor_and_read_only_snapshot(self):
        self.p.decide("protocol", title="Rollout", lead="auxpow")
        for i in range(28):
            self.p.decide("auxpow", 1, body=f"Milestone {i}")
        self.p.checkpoint(write=False)
        revision=self.p.path.revision()
        with store.database(self.p.path) as db:
            self.db=db
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual(self.keys(), ["project:1"])
            entries, cursor = [], 0
            while True:
                detail = self.detail("project:1", cursor)
                entries.extend(detail["events"])
                cursor = detail["before"]
                if not cursor:
                    break
                self.assertEqual(cursor, entries[-1]["id"])
            self.assertEqual([e["id"] for e in entries], list(range(29, 0, -1)))
        self.assertEqual(self.p.path.revision(),revision)

    def test_malformed_and_unknown_keys_do_not_fall_back_to_latest(self):
        self.p.decide("protocol", title="Local only")
        for key in ("project:0", "project:01", "project:2", "job:1", "work:-1",
                    "turn:1", "project:9223372036854775808", "project:1\n", None):
            self.hidden(key)
        for cursor in (-1, True, "1", 2**63):
            with self.assertRaises(store.Conflict):
                self.detail("project:1", cursor)
        for kwargs in (dict(limit=0), dict(limit=True), dict(before=(0,)), dict(before=(-1, "project:1"))):
            with self.assertRaises(store.Conflict):
                self.keys(**kwargs)

    def test_private_simulation_and_archived_brief_stay_out(self):
        key=org_projects.apply(self.db,self.p.person("protocol"),self.p.now,
            dict(action="create",id=0,title="Reading",body="What caught your attention?",
                 status="active",lead_id="auxpow"))
        self.db.execute("INSERT INTO org_reading VALUES(%s,%s)",("auxpow",key))
        with self.assertRaises(store.Conflict):
            activity.member(self.db, "auxpow")
        self.p.work("auxpow")
        self.hidden("project:1")
        # Explicit historical completion receipt, preserving the source mark.
        row=self.db.execute("SELECT * FROM org_projects WHERE id=%s",(key,)).fetchone()
        org_projects._record(self.db,dict(row,lead_id=row["manager_id"],status="paused"),
                             self.p.now+1,None,"reassign","Simulated reading · unsure · Private exercise.",
                             assigned=True,notify_manager=True)
        self.hidden("project:1")
        self.hidden("work:1")
        archived.brief(self.db, self.p.now + 2, dict(track="joint", title="Brief", body="Owner plan."))
        self.assertEqual(self.detail("project:2")["card"]["creator"], "owner")
        revision = org_coordination.brief(self.db, 2)["revision"]
        org_coordination.owner_review(self.db, self.p.now + 3,
                                      dict(project_id=2, revision=revision, decision="archive"))
        self.hidden("project:2")

    def test_project_history_does_not_replay_a_withdrawn_intermediate_update(self):
        f = self.fixture(sources.ProjectSources)
        f.project(sources.create())
        f.review(sources.update(sources.QUOTE))
        f.project(sources.update(sources.LAYOUT))
        with store.database(f.f.path) as db:
            self.assertIn(sources.FACT, str(activity.detail(db, f.f.now, "project:1")))
        f.t.withdraw(f.source)
        with store.database(f.f.path) as db:
            item = activity.detail(db, f.f.now, "project:1")
            self.assertNotIn(sources.FACT, str(item))
            self.assertIn(sources.LAYOUT, str(item))
            self.assertEqual(len(item["events"]), 2)

    def test_archived_review_card_remains_exact_and_hides_with_withdrawal(self):
        from tests.archived_review_fixture import ArchivedReview
        f=self.fixture(ArchivedReview)
        job,source=f.result()
        now=f.f.now+4
        key=f"session:{job}"
        with store.database(f.f.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            task,=activity.cards(db,now,f.boss)
            detail=activity.detail(db,now,key)
            self.assertEqual(task["key"],key)
            self.assertEqual(task["supervisor"],f.boss)
            self.assertEqual(task["updated"],f.f.now)
            self.assertEqual([r["kind"] for r in detail["events"]],["review","completed","requested"])
            self.assertEqual(detail["events"][0]["body"],"met")
            self.assertEqual(detail["events"][1]["body"],quality.REPORT)
            for private in ("cents","effort","spent","cost_micros","historical-fixture","archived-reviewed-"):
                self.assertNotIn(private,json.dumps(detail))
        f.withdraw(source)
        f.f.restart()
        with store.database(f.f.path) as db:
            self.assertFalse(activity.cards(db,now))
            with self.assertRaises(store.Conflict):
                activity.detail(db,now,key)

    def test_withdrawing_a_brief_input_hides_retained_queued_task_before_result(self):
        from tests.archived_review_fixture import ArchivedReview
        from tests import historical_session_fixture as receipts
        f=self.fixture(ArchivedReview)
        now=f.f.now+4
        with store.database(f.f.path,write=True) as db:
            receipts.install(db,include_workflow=False)
            actor=quality.AUTHOR
            who=store.member(db,actor)
            source=store.remember(db,f.f.now,"owner","personal",who,
                                  "note","Old scope","Reference for a review.","Owner")
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                VALUES(%s,0,%s,%s,'historical-fixture','completed') RETURNING id""",
                (actor,f.f.now,f.f.now)).fetchone()[0]
            event=store.event(db,f.f.now,actor,"session","Archived assignment","Recorded prior request.")
            job=db.execute("""INSERT INTO org_sessions(turn,actor,sector,model,nonce,epoch,revision,
                title,kind,brief,helpers,cents,created,updated,state,event_id)
                VALUES(%s,%s,%s,'historical-fixture',%s,0,1,'Earlier check','check',
                'Read the selected reference.',0,0,%s,%s,'queued',%s) RETURNING id""",
                (turn,actor,who["sector"],f"queued-archive-{turn}",f.f.now,f.f.now,event)).fetchone()[0]
            db.execute("INSERT INTO org_session_lookups VALUES(%s,%s,%s,%s)",
                       (job,"recorded-lookup",sha256(b"recorded-lookup").hexdigest(),store.compact([source])))
        key=f"session:{job}"
        with store.database(f.f.path) as db:
            detail=activity.detail(db,now,key)
            self.assertEqual(detail["card"]["state"],"queued")
            self.assertNotIn("Reference for a review.",str(detail))
            with patch.object(activity,"card",wraps=activity.card) as load:
                self.assertFalse(activity.cards(db,now,"marketing"))
                load.assert_not_called()
        f.withdraw(source)
        f.f.restart()
        with store.database(f.f.path) as db:
            self.assertFalse(activity.cards(db,now))
            with self.assertRaises(store.Conflict):
                activity.detail(db,now,key)

    def test_support_case_shows_only_recorded_outcomes(self):
        org_cases.act(self.db, self.p.now, dict(cases.BRIEF, action="case_create", url=cases.ISSUE))
        org_cases.act(self.db, self.p.now + 1, dict(action="case_update", case_id=1, revision=1,
                                                  operation="wait", note="Waiting for release."))
        self.assertEqual(self.keys("developers"), ["case:1"])
        case = self.detail("case:1")
        self.assertEqual(case["card"]["state"], "waiting_release")
        self.assertFalse(case["card"]["closed"])
        self.assertEqual([e["kind"] for e in case["events"]], ["wait", "create"])
        self.assertEqual([e["actor"] for e in case["events"]], ["owner", "owner"])
        self.assertNotIn("call_budget", str(case))

    def test_historical_job_never_becomes_active_work_and_still_rechecks_registration(self):
        from studio import cloud_engineering
        from tests import historical_engineering_fixture as prior
        f=self.fixture(prior.PriorEngineering)
        # Existing terminal evidence is not a current assignment. A registered
        # source remains inspectable only through its dedicated old-job view.
        f.job(state="cancelled",description="Compare decimal places.")
        with store.database(f.path) as db:
            entry=activity.detail(db,f.now,"job:1")
            self.assertNotIn(f.repo["registration"],str(entry))
            card=entry["card"]
            self.assertTrue(card["closed"])
            self.assertEqual(card["state"],"cancelled")
            self.assertEqual(card["creator"],"owner")
            self.assertIn("job:1",[c["key"] for c in activity.cards(db,f.now,"engineering")])
        item,=cloud_engineering.read(f.service,{"job":"1"})["jobs"]
        self.assertTrue(item["current"])  # exact original source remains readable
        self.assertFalse(item["reviewable"])
        self.assertEqual(item["status"],"cancelled")
        with patch.dict(os.environ,CLOUD_REPOSITORIES=""):
            item,=cloud_engineering.read(f.service,{"job":"1"})["jobs"]
            self.assertFalse(item["current"])
            self.assertTrue(item["historical"])
            self.assertNotIn(prior.PATCH,str(item))
            with store.database(f.path) as db:
                self.assertIsNone(activity.card(db,f.now,"job:1"))

    def test_historical_checked_patch_and_owner_decision_do_not_publish_current_work(self):
        from studio import cloud_engineering
        from tests import historical_engineering_fixture as prior
        f=self.fixture(prior.PriorEngineering)
        f.job(description="Compare decimal places.")
        with store.database(f.path,write=True) as db:
            db.execute("UPDATE org_coding SET summary='Eight decimal places.',drafts='[\"Unpublished draft\"]'")
        # A saved exact old receipt can be read privately but never surfaced as
        # an active owner assignment. A changed body invalidates the receipt.
        detail,=cloud_engineering.read(f.service,{"job":"1"})["jobs"]
        self.assertEqual(detail["patch"],prior.PATCH)
        self.assertEqual(detail["receipt"]["head"],prior.HEAD)
        self.assertFalse(detail["reviewable"])
        with store.database(f.path) as db:
            self.assertIsNone(activity.card(db,f.now,"job:1"))
        f.update("UPDATE org_coding SET patch='Different bytes.'")
        detail,=cloud_engineering.read(f.service,{"job":"1"})["jobs"]
        self.assertEqual(detail["patch"],"")
        self.assertIsNone(detail["receipt"])
        with store.database(f.path,write=True) as db:
            db.execute("UPDATE org_coding SET patch=%s,status='accepted'",(prior.PATCH,))
            db.execute("INSERT INTO org_code_reviews VALUES(1,%s,'accept','Checked the change.',%s)",(prior.HEAD,f.now))
        detail,=cloud_engineering.read(f.service,{"job":"1"})["jobs"]
        self.assertEqual(detail["status"],"accepted")
        self.assertTrue(detail["current"])
        self.assertFalse(detail["reviewable"])
        self.assertEqual(detail["review_note"],"Checked the change.")
        with store.database(f.path) as db:
            item=activity.detail(db,f.now,"job:1")
            self.assertTrue(item["card"]["closed"])
            self.assertEqual(item["events"][0],dict(id=1,actor="owner",at=f.now,kind="accepted",body="Checked the change."))
            self.assertNotIn(prior.PATCH,str(item))
            self.assertNotIn("Unpublished draft",str(item))
