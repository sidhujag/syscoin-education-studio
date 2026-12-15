"""Private daily work gets local guidance, even in Investigate mode."""
from unittest import TestCase
from unittest.mock import patch

from studio import manager
from tests import test_manager_aster as aster


class DailyWorkRoutingTests(TestCase):
    def setUp(self):
        self.fixture = aster.ManagerAsterTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()

    def test_private_cases_are_not_pr_numbers_or_paid_assignments(self):
        prompts = (
            ("Show me the overdue cases.", "Overdue"),
            ("Review my daily work queue.", "Expand"),
            ("Check the status of case #42.", "case number"),
            ("Can you show me the latest test result on case #42?", "test results"),
            ("What decision are you waiting on for case #42?", "Your decision"),
            ("Investigate why engineering case #42 failed.", "case number"),
            ("Assign Keiko the new SDK issue.", "Assign issue"),
            ("Ask Keiko to fix the broken quickstart.", "Assign issue"),
            ("Keiko, fix the CLI bug in case #42.", "Code this issue"),
            ("Fix the Pali build on our private checkout.", "Assign issue"),
            ("Aster, fix the SDK failure in case #42.", "Code this issue"),
            ("Have Engineering fix the SDK failure in case #42.", "Code this issue"),
            ("Please open a PR for case #42.", "Open pull request"),
            ("Write a regression test for our private SDK.", "Assign issue"),
            ("Stop the coding job for case #42.", "Cancel coding"),
            ("Show my latest coding job.", "Expand"),
            ("How many cases still need an answer?", "Expand"),
            ("Reopen the GitHub issue in case #42.", "local status only"),
            ("Are we still waiting for a release on my case?", "Expand"),
            ("Create a case for the broken quickstart.", "New case"),
        )
        with patch.object(manager.change_review, "manager_reply", side_effect=AssertionError("No PR lookup")):
            for text, action in prompts:
                for investigate in (False, True):
                    with self.subTest(text=text, investigate=investigate):
                        reply = self.fixture.handoff(text, investigate)["reply"]
                        self.assertEqual(reply["links"], [
                            {"kind":"organization", "id":"studio", "label":"Open Daily work"}])
                        self.assertIn(action, reply["text"])
                        self.assertIn("haven’t", reply["text"])
                        self.assertNotIn("broken quickstart", reply["text"])
        self.assertEqual(manager._owner_history(self.fixture.path), [])

    def test_do_not_intercept_public_research_writing_or_notes(self):
        for text in ("Review Syscoin Core PR #42.",
                     "Investigate Bitcoin use case #42.",
                     "Why did test case #42 fail on syscoin/syscoin#609?",
                     "Create a case study on the Pali wallet.",
                     "Write a post about my daily work queue.",
                     "Add this to my inbox: Review case #42."):
            with self.subTest(text=text):
                self.assertIsNone(manager._organization_reply(manager._admin_command(text)))
