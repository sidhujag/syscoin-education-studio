"""Historical questions and exact owner corrections on retained records."""
from unittest import TestCase

from studio import cloud_public, org_store as store
from tests import test_org_public_support as support


class PublicHistory(TestCase):
    def setUp(self):
        self.p=p=support.Support()
        self.addCleanup(p.doCleanups)
        p.setUp()
        self.f=p.f

    def page(self,page,provider="x"):
        return cloud_public.edit(self.p.s,dict(action="questions",provider=provider,page=page))

    def newer(self,count):
        self.f.now+=21605
        self.p.historical_batch(1001,count)
        self.p.restart()

    def test_older_local_draft_is_still_reviewable(self):
        self.p.seed_questions()
        self.p.human("draft_answer",draft=support.ANSWER,evidence=support.SOURCE)
        self.newer(16)
        q=next(q for q in self.p.view()["questions"] if q["case_id"]==1)
        self.assertEqual(q["draft"],support.ANSWER)
        receipt=cloud_public.edit(self.p.s,dict(action="verify_answer",case_id=1,revision=q["revision"],
                                 approved=True,observed=q["draft"],reply_url=support.LINK))
        self.assertEqual(next(q["status"] for q in receipt["questions"] if q["case_id"]==1),"answered")

    def test_confirmed_question_can_be_corrected_from_history(self):
        self.p.seed_questions()
        self.p.human("draft_answer",draft=support.ANSWER,evidence=support.SOURCE)
        self.p.human("verify_answer",approved=True,observed=support.ANSWER,reply_url=support.LINK)
        self.p.human("confirm",approved=True,evidence=support.FEEDBACK)
        self.newer(20)
        calls=self.p.http.request.call_count
        self.assertEqual(self.p.view()["question_pages"],{"x":2})
        recent,older=self.page(1)["questions"],self.page(2)["questions"]
        self.assertEqual((len(recent),len(older)),(16,5))
        self.assertEqual({q["case_id"] for q in recent+older},set(range(1,22)))
        self.assertFalse(self.page(2,"reddit")["questions"])
        for page,provider in ((0,"x"),(True,"x"),(2,"other")):
            with self.assertRaises(ValueError):
                self.page(page,provider)
        old=next(q for q in older if q["case_id"]==1)
        self.assertTrue(old["confirmed"])
        self.assertEqual((old["draft"],old["reply_url"]),(support.ANSWER,support.LINK.lower()))
        correction=dict(action="draft_answer",case_id=1,revision=old["revision"],correcting=True,
                        draft=old["draft"]+" Check your network.",evidence=old["citation"])
        reply=cloud_public.edit(self.p.s,correction)
        revised=next(q for q in reply["questions"] if q["case_id"]==1)
        self.assertEqual((revised["draft"],revised["original_reply"]),(correction["draft"],old["reply_url"]))
        self.assertFalse(revised["confirmed"])
        with self.assertRaises(store.Conflict):
            cloud_public.edit(self.p.s,correction)
        self.assertEqual(self.p.http.request.call_count,calls)
