"""Bookkeeping changes keep a tested job reviewable without approving a new revision."""
from unittest import TestCase

from studio import org_engineering, org_store
from tests import test_org_coding as coding


class CodingMetadataTests(TestCase):
    def setUp(self):
        self.fixture = coding.Assignments()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()

    def change(self, operation, **updates):
        f = self.fixture
        case = f.card()
        f.send("case_update", operation=operation, case_id=case["id"], revision=case["revision"], **updates)
        f.restart()
        return f.card()

    def receipt(self):
        with org_store.database(self.fixture.path) as db:
            return dict(org_engineering._latest(db, 1))

    def test_open_pr_keeps_exact_evidence_and_requires_fresh_review(self):
        f = self.fixture
        f.send(**dict(f.request, submit_pr=True))
        f.tick()
        original, before, stale = f.card()["coding"], self.receipt(), f.identity()
        self.assertEqual(original["status"], "opened")
        for operation, updates in (
                ("plan", dict(remaining_calls=0)),
                ("plan", dict(call_budget=8, remaining_calls=2, due_at=f.clock+1800)),
                ("evidence", dict(note="Additional context", evidence="https://docs.syscoin.org/quickstart")),
                ("evidence", dict(note="Same reference, second note", evidence="https://docs.syscoin.org/quickstart"))):
            case = self.change(operation, **updates)
            job = case["coding"]
            self.assertTrue(job["current"] and case["engineering"]["current"])
            self.assertEqual(case["engineering"]["patch_review"], "pending")
            for key in ("id", "head", "base", "status", "pr_url", "calls"):
                self.assertEqual(job[key], original[key])
            after = self.receipt()
            self.assertGreater(after["id"], before["id"])
            self.assertEqual(after, dict(before, id=after["id"], case_revision=case["revision"]))
            with self.assertRaises(org_store.Conflict):
                f.send("review_code", **stale, decision="accept", approved=True, head=job["head"])
            stale = f.identity()
        with self.assertRaises(org_store.Conflict):
            f.send("review_code", **f.identity(), decision="accept", approved=True, head="f"*40)
        with self.assertRaises(org_store.Conflict):
            f.review("revise", "Do not amend an open pull request")
        f.review("accept")
        self.assertEqual(f.card()["engineering"]["patch_review"], "approved")
        self.assertTrue(f.send("brief_code", **f.identity(), approved=True, head=original["head"])["project_id"])
        f.submit.assert_called_once()
        self.assertEqual(len(f.calls), 1)

    def test_reviewer_feedback_survives_estimate_edit(self):
        f = self.fixture
        f.send(**f.request)
        f.tick()
        f.review("revise", "Cover negative input.")
        case = self.change("plan", remaining_calls=1)
        self.assertEqual(case["engineering"]["patch_review"], "changes_requested")
        f.send(**dict(f.request, description=""), case_id=case["id"], revision=case["revision"],
               previous_job_id=case["coding"]["id"])
        f.tick()
        self.assertEqual(f.calls[-1]["issue"]["previous"]["review_note"], "Cover negative input.")
        f.submit.assert_not_called()

    def test_estimate_cannot_mask_changed_scope_or_revive_it_later(self):
        f = self.fixture
        f.send(**f.request)
        f.tick()
        before = self.receipt()
        self.change("plan", criteria="Add a second output format", remaining_calls=0)
        case = self.change("evidence", note="See docs", evidence="https://docs.syscoin.org/")
        self.assertFalse(case["coding"]["current"])
        self.assertFalse(case["engineering"]["current"])
        self.assertEqual(self.receipt(), before)
        with self.assertRaises(org_store.Conflict):
            f.review("accept")
