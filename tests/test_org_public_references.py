"""The owner can review a historical brief without replaying hosted classification."""
from unittest import TestCase
from tests import test_org_public_support as support

class References(TestCase):
    def test_original_card_only_brief_is_still_reviewable(self):
        project=support.Support()
        self.addCleanup(project.doCleanups)
        project.setUp()
        project.seed_questions()
        project.f.update("UPDATE org_public_briefs SET subject='networks' WHERE case_id=1")
        project.restart()
        project.human("draft_answer",draft=support.ANSWER,evidence=support.SOURCE)
        self.assertEqual(project.view()["questions"][0]["draft"],support.ANSWER)
        project.human("verify_answer",approved=True,observed=support.ANSWER,reply_url=support.LINK)
        self.assertEqual(project.view()["questions"][0]["status"],"answered")
