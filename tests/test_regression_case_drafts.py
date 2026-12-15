"""Offline regression coverage for draft validity after support plan edits."""
from unittest import TestCase

from studio import org_store as store
from tests import test_org_cases as support


class CasePlanDrafts(TestCase):
    def setUp(self):
        self.daily = support.DailyQueue()
        self.addCleanup(self.daily.doCleanups)
        self.daily.setUp()
        self.daily.create()
        self.reply = dict(url=support.ISSUE,reply_url=support.ISSUE+"#issuecomment-71",
                          approved=True,observed=support.ANSWER)

    def draft(self, answer=support.ANSWER):
        self.daily.change("draft",draft=answer,evidence=support.EVIDENCE)

    def test_handoff_requires_fresh_draft_after_restart(self):
        self.draft()
        self.daily.change("plan",lead_id="engineering",criteria="Verify the released SDK.")
        self.daily.r.restart()
        with self.assertRaises(store.Conflict):
            self.daily.change("verify",**self.reply)
        card = self.daily.card()
        self.assertEqual(card["lead_id"],"engineering")
        self.assertEqual(card["status"],"unanswered")
        self.assertIsNone(card["answered_at"])
        fresh = "Use the example from the verified SDK release."
        self.draft(fresh)
        self.daily.change("verify",**{**self.reply,"observed":fresh})
        self.assertEqual(self.daily.card()["status"],"answered")

    def test_each_material_field_clears_draft_and_citation(self):
        for fields in (dict(lead_id="engineering"),dict(criteria="Check the latest release."),
                       dict(next_action="Reproduce with the new SDK.")):
            with self.subTest(fields=fields):
                self.draft()
                self.daily.change("plan",**fields)
                card = self.daily.card()
                self.assertEqual(card["status"],"unanswered")
                self.assertEqual((card["draft"],card["citation"]),("",""))

    def test_schedule_and_estimate_edits_keep_verifiable_draft(self):
        self.draft()
        self.daily.change("plan",due_at=support.BRIEF["due_at"]+600)
        self.daily.change("plan",call_budget=6)
        self.daily.change("plan",remaining_calls=2,criteria=support.BRIEF["criteria"])
        card = self.daily.card()
        self.assertEqual(card["status"],"drafted")
        self.assertEqual((card["draft"],card["citation"]),(support.ANSWER,support.EVIDENCE))
        self.daily.change("verify",**self.reply)
        self.assertEqual(self.daily.card()["status"],"answered")

    def test_material_change_preserves_uncertainty_but_blocks_old_reply(self):
        self.draft()
        self.daily.change("uncertain",note="Check the original discussion.")
        self.daily.change("plan",criteria="Verify the release notes.")
        self.assertEqual(self.daily.card()["status"],"uncertain")
        with self.assertRaises(store.Conflict):
            self.daily.change("verify",**self.reply)
