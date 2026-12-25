"""Historical held support records cannot authorize a manual comparison."""
import unittest
from studio import org_store as store
from tests import test_org_public_support as support
from tests.test_org_public_refresh import REPLY


class ManualDraft(unittest.TestCase):
    def test_historical_held_draft_cannot_be_verified(self):
        p=support.Support()
        self.addCleanup(p.doCleanups)
        p.setUp()
        p.ready("reddit",writable=False,purpose="support")
        p.historical_question("abc",provider="reddit")
        p.human("draft_answer",draft=support.ANSWER,evidence=support.SOURCE)
        self.assertFalse(p.view()["questions"][0]["held"])
        p.hold()
        p.restart()
        self.assertTrue(p.view()["questions"][0]["held"])
        with self.assertRaises(store.Conflict):
            p.human("verify_answer",approved=True,observed=support.ANSWER,reply_url=REPLY)
