"""Historical held records and owner correction, without provider operations."""
import unittest

from studio import cloud_public, org_store as store
from tests import test_org_public_support as support


CORRECTION="Use chain ID 5700 on Tanenbaum."
REPLY="https://www.reddit.com/r/syscoin/comments/example/_/reply/"


class Refresh(unittest.TestCase):
    def setUp(self):
        self.project=support.Support()
        self.addCleanup(self.project.doCleanups)
        self.project.setUp()
        self.f=self.project.f

    def reddit(self):
        self.project.ready("reddit",writable=False,purpose="support")
        self.project.historical_question("abc",provider="reddit")

    def test_held_correction_survives_restart(self):
        self.reddit()
        human=self.project.human
        human("draft_answer",draft=support.ANSWER,evidence=support.SOURCE)
        human("verify_answer",approved=True,observed=support.ANSWER,reply_url=REPLY)
        human("draft_answer",draft=CORRECTION,evidence=support.SOURCE,correcting=True)
        self.project.restart()
        self.project.hold()
        self.project.restart()
        view=self.project.view()
        question,=view["questions"]
        self.assertTrue(question["held"])
        self.assertEqual(question["original_reply"],REPLY)
        with self.assertRaises(store.Conflict):
            human("verify_answer",approved=True,observed=CORRECTION,reply_url=REPLY)
        self.assertEqual(view["accounts"][0]["outcomes"]["answered"],0)

    def test_unresolved_correction_and_verification_survive_full_newer_page(self):
        self.project.seed_questions()
        human=self.project.human
        human("draft_answer",draft=support.ANSWER,evidence=support.SOURCE)
        human("verify_answer",approved=True,observed=support.ANSWER,reply_url=support.LINK)
        human("draft_answer",draft=CORRECTION,evidence=support.SOURCE,correcting=True)
        self.f.now+=21600
        self.project.historical_batch(1001,25)
        self.project.restart()
        questions=self.project.view()["questions"]
        self.assertEqual(len(questions),17)
        q=questions[0]
        self.assertEqual((q["case_id"],q["original_reply"]),(1,support.LINK.lower()))
        result=cloud_public.edit(self.project.s,dict(action="verify_answer",case_id=1,revision=q["revision"],
            approved=True,observed=CORRECTION,reply_url=support.LINK))
        self.assertEqual(result["questions"][0]["status"],"answered")
        self.project.restart()
        q=self.project.view()["questions"][0]
        self.assertEqual((q["case_id"],q["reply_url"]),(1,support.LINK.lower()))
        result=cloud_public.edit(self.project.s,dict(action="confirm",case_id=1,revision=q["revision"],
            approved=True,evidence=support.FEEDBACK))
        self.assertTrue(result["questions"][0]["confirmed"])

    def test_another_uncertain_reply_does_not_displace_earlier_checks(self):
        self.project.seed_questions(16)
        def mismatch(q):
            case=q["case_id"]
            link=support.LINK.replace("812",str(8000+case))
            cloud_public.edit(self.project.s,dict(action="draft_answer",case_id=case,revision=q["revision"],
                draft=support.ANSWER,evidence=support.SOURCE))
            cloud_public.edit(self.project.s,dict(action="verify_answer",case_id=case,revision=q["revision"]+1,
                approved=True,observed="An unexpected answer.",reply_url=link))
        for q in self.project.view()["questions"]:
            mismatch(q)
        self.f.now+=21600
        self.project.historical_question(1001)
        mismatch(next(q for q in self.project.view()["questions"] if q["case_id"]==17))
        self.project.restart()
        questions=self.project.view()["questions"]
        self.assertEqual({q["case_id"] for q in questions},set(range(1,18)))
        self.assertTrue(all(q["status"]=="uncertain" and q["original_reply"] for q in questions))
