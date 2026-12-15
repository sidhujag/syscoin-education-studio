"""A verified PR may start one private Marketing brief, only on owner request."""
from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase
from unittest.mock import patch

from studio import media, org_brain, org_coding, org_coordination, org_projects, org_pull
from studio import org_store as store, organization, outreach
from tests import test_org_coding as coding


class CodeMarketing(TestCase):
    def setUp(self):
        # Reuse the disposable checkout and simulated Codex, CI and GitHub.
        self.r = coding.Assignments()
        self.addCleanup(self.r.doCleanups)
        self.r.setUp()
        outreach.init(self.r.path)
        media.init(self.r.path)
        self.request = dict(self.r.request, submit_pr=True)

    def job(self):
        return self.r.card()["coding"]

    def action(self, name="brief_code", **changes):
        args = dict(self.r.identity(), head=self.job()["head"], approved=True)
        return self.r.send(name, **{**args, **changes})

    def confirmed(self, work, **kw):
        # Exercise GitHub's normal receipt shape as well as the fixture's
        # equivalent result with number and URL inserted in the opposite order.
        result = self.r.fake_pr(work, **kw)
        repo = dict(full_name=kw["repo"])
        pr = dict(number=result["number"], html_url=result["url"], state="open", draft=False,
                  head=dict(repo=repo, ref=kw["branch"], sha=kw["head"]),
                  base=dict(repo=repo, ref=kw["target"], sha=kw["base"]))
        return org_pull._receipt(pr, kw["repo"], kw["branch"], kw["target"], kw["base"], kw["head"])

    def assert_no_brief(self, requested):
        job = self.job()
        self.assertIs(job["marketing_requested"], requested)
        self.assertIsNone(job["marketing_project"])
        self.assertIsNone(job["marketing_phase"])
        with store.database(self.r.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_briefs_workflow").fetchone())

    def assert_one_brief(self):
        r = self.r
        job = self.job()
        self.assertIs(job["marketing_requested"], True)
        self.assertIs(type(job["marketing_project"]), int)
        self.assertEqual(job["marketing_phase"], "marketing")
        brief, = organization.read(r.swarm, "studio", now=r.clock)["items"]
        self.assertEqual(brief["project_id"], job["marketing_project"])
        self.assertEqual((brief["track"], brief["phase"], brief["lead_id"]),
                         ("marketing", "marketing", "marketing"))
        self.assertIsNone(brief["source"])
        self.assertEqual(job["pr_url"], f"https://github.com/{coding.REPO}/pull/17")
        self.assertEqual(job["head"], r.submit.call_args.kwargs["head"])
        for value in (job["pr_url"], job["head"], job["summary"]):
            self.assertTrue(value)
            self.assertIn(value, brief["body"])
        with store.database(r.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_briefs_workflow").fetchone()[0], 1)
            events = db.execute("SELECT title,body FROM org_events WHERE kind='project' AND unread "
                                "AND peer_id='marketing'").fetchall()
            self.assertEqual(len(events), 1)
            for table in ("runs", "outreach_campaigns", "media_jobs"):
                self.assertFalse(db.execute(f"SELECT 1 FROM {table}").fetchone(), table)
        self.assert_public_only((brief, tuple(events[0])))
        return brief

    def assert_public_only(self, shared):
        for value in (coding.ISSUE, "diff --git", "def double(", coding.NAME, str(self.r.root),
                      "fixture-private-review", "fixture-local-token"):
            self.assertNotIn(value, str(shared))

    def test_opt_in_waits_for_confirmation_and_survives_restart_and_replay(self):
        r = self.r
        r.submit.side_effect = self.confirmed
        request = dict(self.request, marketing=True, request_id="open-and-brief")
        receipt = r.send(**request)
        self.assert_no_brief(True)
        with patch.dict("os.environ", GH_TOKEN="fixture-local-token"):
            r.tick()
        r.restart()
        self.assertEqual(r.send(**request), receipt)
        self.assertEqual(self.job()["status"], "opened")
        self.assertEqual(r.card()["engineering"]["draft_pr"], "open")
        brief = self.assert_one_brief()
        r.review("accept")
        self.assertEqual(self.assert_one_brief()["project_id"], brief["project_id"])
        r.send("review_brief", project_id=brief["project_id"], revision=brief["revision"], decision="archive")
        r.restart()
        self.assertEqual(self.job()["marketing_phase"], "archived")
        self.assertEqual(self.job()["marketing_project"], brief["project_id"])
        r.submit.assert_called_once()
        self.assertEqual(len(r.calls), 1)

    def test_marketing_receives_only_the_public_handoff_after_assignment(self):
        r = self.r
        r.submit.side_effect = self.confirmed
        r.send(**self.request, marketing=True)
        r.tick()
        brief = self.assert_one_brief()
        # With a verified PR the owner has already selected Marketing.
        # No coordinator inference is needed until the draft review.
        with store.database(r.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE kind='project' AND unread AND peer_id='coordinator'").fetchone()[0],0)
        r.restart()
        self.assertEqual(self.job()["marketing_phase"], "marketing")
        with store.database(r.path) as db:
            marketing = org_brain.prepare(db, store.member(db, "marketing"), {}, r.clock)[0]
        stage, = marketing["studio"]["briefs"]
        self.assertEqual(stage["project_id"], brief["project_id"])
        self.assertEqual(stage["next_team"], "marketing")
        self.assertIn(brief["body"], [p["body"] for p in marketing["projects"]])
        for instruction in ("choose the angle and channels", "One channel is enough", "routine fix",
                            "Do not imply a merge, release or deployment", "link the PR",
                            "Aster for private review", "Only the owner can approve publication", "No posting"):
            self.assertIn(instruction, brief["body"])
        self.assertNotIn("three distinct", brief["body"])
        self.assert_public_only(marketing)

    def test_unrequested_pr_needs_explicit_approval_of_the_current_head(self):
        r = self.r
        r.send(**self.request)
        r.tick()
        self.assertEqual(self.job()["status"], "opened")
        self.assert_no_brief(False)
        for bad in (dict(approved=False), dict(head="0"*40), dict(revision=99), dict(job_id=99)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.action(**bad)
        self.assert_no_brief(False)
        receipt = self.action(request_id="brief-only")
        r.restart()
        self.assertEqual(self.action(request_id="brief-only"), receipt)
        self.assertEqual(receipt["project_id"], self.assert_one_brief()["project_id"])
        r.submit.assert_called_once()

    def test_two_tabs_after_local_acceptance_only_start_one_brief(self):
        r = self.r
        r.send(**self.request, marketing=False)
        r.tick()
        r.review("accept", "fixture-private-review")
        r.restart()
        self.assertEqual(self.job()["status"], "accepted")
        self.assert_no_brief(False)

        def client(index):
            try:
                return self.action(request_id=f"brief-tab-{index}")
            except store.Conflict:
                return None

        with ThreadPoolExecutor(2) as pool:
            receipts = list(pool.map(client, range(2)))
        r.restart()
        brief = self.assert_one_brief()
        self.assertEqual({row["project_id"] for row in receipts if row}, {brief["project_id"]})
        r.submit.assert_called_once()

    def test_retry_can_opt_in_on_an_existing_local_patch(self):
        r = self.r
        r.send(**r.request)
        r.tick()
        self.assertEqual(self.job()["status"], "ready")
        with self.assertRaises(ValueError):
            self.action()
        self.assert_no_brief(False)
        head = self.job()["head"]
        self.action("retry_pr", marketing=True)
        self.assert_no_brief(True)
        r.tick()
        self.assertEqual(self.job()["head"], head)
        self.assert_one_brief()
        self.assertEqual(len(r.calls), 1)
        r.submit.assert_called_once()

    def test_uncertain_pr_retains_opt_in_without_brief_until_verified(self):
        r = self.r
        r.submit.side_effect = TimeoutError
        r.send(**self.request, marketing=True)
        r.tick()
        r.restart()
        self.assertEqual(self.job()["status"], "uncertain")
        with self.assertRaises(ValueError):
            self.action()
        self.assert_no_brief(True)
        r.submit.side_effect = r.fake_pr
        self.action("retry_pr")
        self.assert_no_brief(True)
        r.tick()
        r.restart()
        self.assert_one_brief()
        self.assertEqual(r.submit.call_count, 2)
        self.assertEqual(len(r.calls), 1)

    def test_mismatched_pr_head_cannot_start_marketing(self):
        r = self.r
        r.submit.side_effect = lambda *a, **kw: dict(r.fake_pr(*a, **kw), head="0"*40)
        r.send(**self.request, marketing=True)
        r.tick()
        r.submit.assert_called_once()
        self.assertEqual(self.job()["status"], "uncertain")
        self.assert_no_brief(True)

    def test_failed_checks_do_not_trigger_marketing(self):
        r = self.r
        r.broken = True
        r.send(**self.request, marketing=True)
        r.tick()
        self.assertEqual(self.job()["status"], "failed")
        self.assert_no_brief(True)
        r.submit.assert_not_called()

    def test_local_brief_failure_preserves_pr_and_can_retry_without_resubmission(self):
        r = self.r
        r.submit.side_effect = self.confirmed
        create = org_coordination.create

        def interrupted(*args):
            create(*args)
            raise store.Conflict("Interrupted after creating the project.")

        r.send(**self.request, marketing=True)
        with patch.object(org_coordination, "create", side_effect=interrupted) as create_brief:
            r.tick()
        create_brief.assert_called_once()
        r.restart()
        self.assertEqual(self.job()["status"], "opened")
        self.assertIn("Marketing", self.job()["detail"])
        self.assert_no_brief(True)
        self.action()
        r.restart()
        self.assert_one_brief()
        self.assertNotRegex(self.job()["detail"].lower(), "marketing handoff pending|retry")
        r.submit.assert_called_once()
        self.assertEqual(len(r.calls), 1)

    def test_valid_looking_link_without_its_receipt_cannot_start_marketing(self):
        r = self.r
        r.submit.side_effect = self.confirmed
        r.send(**self.request)
        r.tick()
        self.assertEqual(self.job()["status"], "opened")
        original = self.job()["pr_url"]
        with store.database(r.path, write=True) as db:
            db.execute("UPDATE org_coding SET pr_url=?", (original.replace("/17", "/18"),))
        with self.assertRaises(store.Conflict):
            self.action()
        self.assert_no_brief(False)
        with store.database(r.path, write=True) as db:
            db.execute("UPDATE org_coding SET pr_url=?", (original,))
        self.action()
        self.assert_one_brief()

    def test_local_acceptance_without_a_pr_is_not_eligible(self):
        r = self.r
        r.send(**r.request)
        r.tick()
        r.review("accept")
        with self.assertRaises(ValueError):
            self.action()
        self.assert_no_brief(False)
        r.submit.assert_not_called()

    def test_reassignment_invalidates_the_open_pr_for_marketing(self):
        r = self.r
        r.send(**self.request)
        r.tick()
        case = r.card()
        r.send("case_update", operation="plan", case_id=case["id"], revision=case["revision"], lead_id="rpc")
        self.assertFalse(self.job()["current"])
        with self.assertRaises(ValueError):
            self.action()
        self.assert_no_brief(False)

    def test_revoked_registration_blocks_even_a_locally_accepted_pr(self):
        r = self.r
        r.send(**self.request)
        r.tick()
        r.review("accept")
        org_coding.register(r.path, r.source, coding.REPO, allow_pr=False)
        r.restart()
        self.assertFalse(self.job()["current"])
        with self.assertRaises(ValueError):
            self.action()
        self.assert_no_brief(False)

    def test_opt_in_requires_boolean_and_pr_submission(self):
        for bad in (dict(self.r.request, marketing=True), dict(self.request, marketing="true")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.r.send(**bad)
        self.assertEqual(self.r.board()["cases"], [])
        self.r.submit.assert_not_called()
