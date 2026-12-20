"""Private assignment history from ordinary Studio writes, without an external worker."""
import json
import os
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_source, org_activity as activity, org_cases, org_chat, org_coding, org_coordination
from studio import org_engineering, org_knowledge, org_projects, org_store as store
from tests import test_org_cases as cases, test_org_project_sources as sources
from tests import test_org_projects as projects, test_org_quality as quality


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
        org_chat.owner_update(self.db, self.p.now, self.p.person("engineering"), {},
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
            org_coordination.create(db, now, dict(request, source_id="old", source_version="1"))
        old = org_coordination.create(db, now, request)["project_id"]
        new = org_coordination.create(db, now, dict(request, title="Current", body="Fresh."))["project_id"]
        # Reopen an old desktop-linked row whose source can no longer be read.
        db.execute("UPDATE org_briefs_workflow SET source_id='old',source_version='1' WHERE project_id=?", (old,))
        self.hidden(f"project:{old}")
        self.assertIn(f"project:{new}", self.keys())
        self.assertFalse(org_lineage._state(db, now, old)[0])
        self.assertTrue(org_lineage._state(db, now, new)[0])
        context = dict(projects=[dict(id=old, body=request["body"]), dict(id=new, body="Fresh.")],
                       messages=[dict(project_id=old, body=request["body"])])
        org_coordination.attach(db, self.p.person("coordinator"), now, context)
        self.assertNotIn(request["body"], str(context))
        self.assertEqual([item["issue"] for item in context["studio"]["briefs"]], ["source", ""])
        self.assertEqual(context["projects"][1]["body"], "Fresh.")
        db.execute("UPDATE org_briefs_workflow SET source_id='' WHERE project_id=?", (old,))
        self.hidden(f"project:{old}")
        self.assertFalse(org_lineage._state(db, now, old)[0])

    def test_joint_brief_preserves_both_submissions_until_return_for_revision(self):
        org_coordination.create(self.db, self.p.now, dict(track="joint", title="Release", body="Check and explain."))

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
        self.db.execute("PRAGMA query_only=ON")
        earlier = self.db.total_changes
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
        self.assertEqual(self.db.total_changes, earlier)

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
        org_projects.apply(self.db, self.p.person("protocol"), self.p.now,
            dict(action="invite", id=0, title="Reading", body="What caught your attention?",
                 status="active", lead_id="auxpow"))
        with self.assertRaises(store.Conflict):
            activity.member(self.db, "auxpow")
        self.p.work("auxpow")
        self.hidden("project:1")
        org_projects.finish_reading(self.db, self.p.person("auxpow"), self.p.now + 1,
                                    dict(outcome="unsure", why="Private exercise."))
        self.hidden("project:1")
        self.hidden("work:1")
        org_coordination.create(self.db, self.p.now + 2, dict(track="joint", title="Brief", body="Owner plan."))
        self.assertEqual(self.detail("project:2")["card"]["creator"], "owner")
        revision = org_coordination.brief(self.db, 2)["revision"]
        org_coordination.owner_review(self.db, self.p.now + 3,
                                      dict(project_id=2, revision=revision, decision="archive"))
        self.hidden("project:2")

    def test_project_history_does_not_replay_a_withdrawn_intermediate_update(self):
        f = self.fixture(sources.ProjectSources)
        f.latest_only()
        f.t.turn(f.boss, project=sources.update(sources.LAYOUT))
        with store.database(f.f.path) as db:
            self.assertIn(sources.FACT, str(activity.detail(db, f.f.now, "project:1")))
        f.t.withdraw(f.source)
        with store.database(f.f.path) as db:
            item = activity.detail(db, f.f.now, "project:1")
            self.assertNotIn(sources.FACT, str(item))
            self.assertIn(sources.LAYOUT, str(item))
            self.assertEqual(len(item["events"]), 2)

    def test_research_grant_becomes_task_then_review_then_withdrawal(self):
        f = self.fixture(quality.Quality)
        now = quality.NOW + 4
        with store.database(f.path, write=True) as db:
            quality.assigned(db)
            scope, = activity.cards(db, now, quality.AUTHOR)
            self.assertEqual((scope["key"], scope["creator"]), ("research:1", "owner"))
            job = f.launch(db)
            item, = activity.cards(db, now, quality.AUTHOR)
            self.assertEqual((item["key"], item["state"]), ("session:1", "queued"))
            self.assertIsNone(activity.card(db, now, "research:1"))
            source = f.finish(db, job)
            self.assertEqual(f.review(db, quality.vote(job)), "met")
        with store.database(f.path) as db:
            db.execute("PRAGMA query_only=ON")
            task, = activity.cards(db, now, f.boss)
            detail = activity.detail(db, now, task["key"])
            self.assertEqual(task["supervisor"], f.boss)
            self.assertEqual(task["updated"], quality.NOW + 3)
            self.assertEqual([r["kind"] for r in detail["events"]], ["review", "completed", "requested"])
            self.assertEqual(detail["events"][0]["body"], "met")
            self.assertEqual(detail["events"][1]["body"], quality.REPORT)
            for private in ("cents", "effort", "spent", "cost_micros", "synthetic-1", "gpt-"):
                self.assertNotIn(private, json.dumps(detail))
        with store.database(f.path, write=True) as db:
            org_knowledge.withdraw(db, source, now=now)
        with store.database(f.path) as db:
            self.assertFalse(activity.cards(db, now))
            with self.assertRaises(store.Conflict):
                activity.detail(db, now, "session:1")

    def test_withdrawing_a_brief_input_hides_queued_task_before_first_result(self):
        f = self.fixture(quality.Quality)
        now = quality.NOW + 4
        with store.database(f.path, write=True) as db:
            source = store.remember(db, quality.NOW, "owner", "personal", store.member(db, quality.AUTHOR),
                                    "note", "Old scope", "Reference for a review.", "Owner")
            prior = f.offer(db, quality.AUTHOR)
            prior[0]["memory"] = [{"id": source}]
            f.launch(db, choice=dict(quality.TASK, verify="", targets=[]), prior=prior)
            self.assertEqual(activity.detail(db, now, "session:1")["card"]["state"], "queued")
            with patch.object(activity, "card", wraps=activity.card) as load:
                self.assertFalse(activity.cards(db, now, "marketing"))
                load.assert_not_called()
            org_knowledge.withdraw(db, source, now=now)
        with store.database(f.path) as db:
            self.assertFalse(activity.cards(db, now))
            with self.assertRaises(store.Conflict):
                activity.detail(db, now, "session:1")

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

    def assign_job(self):
        self.enterContext(patch.dict(os.environ, CLOUD_REPOSITORIES="example/ledger@" + "a"*40))
        repo, = cloud_source._registrations().values()
        self.db.execute("""INSERT INTO org_repositories VALUES
            (:name,:path,:identity,:base,:target,:can_submit,:registration,:runner)""", repo)
        self.db.execute("UPDATE org_control SET enabled=1")
        data = dict(approved=True, request_id="test", action="code_issue", repo=repo["name"],
                    base=repo["base"], registration=repo["registration"], model="fixture-model",
                    description="Compare decimal places.", confirm_source=True, confirm_sandbox=True, submit_pr=False)
        return self.code(data)

    def code(self, choice):
        return org_coding.act(self.db, store.settings(self.db), choice, "api", self.p.now, hosted_model="fixture-model")

    def test_hosted_job_requires_the_exact_approved_registration(self):
        job = self.assign_job()
        self.assertEqual(self.keys("engineering"), ["job:1"])
        self.hidden("case:1")
        detail = self.detail("job:1")
        engineer, = detail["card"]["assignees"]
        self.assertEqual(self.keys(engineer), ["job:1"])
        self.assertEqual(detail["card"]["creator"], "owner")
        self.assertNotIn(next(iter(cloud_source._registrations().values()))["registration"], str(detail))
        self.assertNotIn("fixture-model", str(detail))
        self.code(dict(job, action="cancel_coding", request_id="cancel"))
        self.assertTrue(self.detail("job:1")["card"]["closed"])
        with patch.dict(os.environ, CLOUD_REPOSITORIES=""):
            self.hidden("job:1")

    def test_coding_outcome_tracks_checked_patch_and_owner_decision(self):
        job = self.assign_job()
        base, head, change = "a" * 40, "b" * 40, "+scale = 8"
        evidence = dict(automated=True)
        for name in org_engineering._LOCAL:
            expected = int(name == "reproduction")
            evidence[name] = dict(status="passed", expected=expected, exit=expected, log_sha256="3" * 64,
                                  commit=base if expected else head)
        receipt = self.db.execute("""INSERT INTO org_engineering_receipts
            (case_id,case_revision,lead_id,at,repo_digest,base,head,patch_sha256,plan_sha256,phase,evidence)
            SELECT case_id,revision,lead,?,(SELECT identity FROM org_repositories),base,?,?,?,'tested',?
            FROM org_coding WHERE id=1""", (self.p.now, head, sha256(change.encode()).hexdigest(),
                                           "2" * 64, json.dumps(evidence))).lastrowid
        self.db.execute("""UPDATE org_coding SET status='ready',receipt_id=?,head=?,patch=?,
            summary='Eight decimal places.',drafts='["Unpublished draft"]'""", (receipt, head, change))
        detail = self.detail("job:1")
        event, = detail["events"]
        self.assertEqual(event["body"], "Eight decimal places.")
        self.assertEqual(event["actor"], detail["card"]["assignees"][0])
        self.assertNotIn(change, str(detail))
        self.assertNotIn("Unpublished draft", str(detail))
        self.db.execute("UPDATE org_coding SET patch='Different bytes.'")
        self.hidden("job:1")
        self.db.execute("UPDATE org_coding SET patch=?", (change,))
        self.code(dict(job, action="review_code", approved=True, decision="accept", request_id="review",
                       head=head, note="Checked the change."))
        accepted = self.detail("job:1")
        self.assertTrue(accepted["card"]["closed"])
        self.assertEqual(accepted["events"][0], dict(id=1, actor="owner", at=self.p.now,
                                                    kind="accepted", body="Checked the change."))
