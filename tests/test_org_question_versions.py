"""Local pagination across changes to the public question order."""
import unittest

from studio import cloud_public
from tests import test_org_public_support as support, test_org_support_history as history
from tests.test_org_social import X_ME, mentions, post


class QuestionVersions(unittest.TestCase):
    def setUp(self):
        h=history.PublicHistory()
        self.addCleanup(h.doCleanups)
        h.setUp()
        self.p,self.f,self.page=h.p,h.f,h.page
        self.p.intake()
        self.p.human("draft_answer",draft=support.ANSWER,evidence=support.SOURCE)
        self.p.human("verify_answer",approved=True,observed=support.ANSWER,reply_url=support.LINK)

    def batch(self,start,count):
        self.f.now+=21605
        items=[post(start+i,at=self.f.now-i,text=support.QUESTION) for i in range(count)]
        self.assertTrue(self.p.record_mentions(mentions(*items)))
        self.p.restart()

    def test_new_arrival_shifts_a_confirmed_question_even_with_three_pages(self):
        self.batch(1001,17)
        before=self.page(2)
        old=next(q for q in before["questions"] if q["case_id"]==1)
        self.f.now+=5
        receipt=cloud_public.edit(self.p.s,dict(action="confirm",case_id=1,revision=old["revision"],
                                               approved=True,evidence=support.FEEDBACK))
        self.assertEqual(receipt["questions"][0]["revision"],old["revision"])
        self.assertNotEqual(before["question_versions"],receipt["question_versions"])
        self.batch(2001,15)
        initial=self.p.view()
        original=initial["questions"][15]
        self.assertEqual(original["case_id"],1)
        self.assertTrue(original["confirmed"])
        for page in (3,2):
            self.assertEqual(initial["question_versions"],self.page(page)["question_versions"])
        self.batch(3001,1)
        calls=self.p.http.request.call_count
        current=[self.page(i) for i in (1,2,3)]
        self.assertEqual(initial["question_pages"],current[0]["question_pages"])
        self.assertNotEqual(initial["question_versions"],current[0]["question_versions"])
        self.assertTrue(all(row["question_versions"]==current[0]["question_versions"] for row in current))
        self.assertEqual(current[1]["questions"][0],original)
        self.assertEqual({q["case_id"] for row in current for q in row["questions"]},set(range(1,35)))
        self.assertEqual(self.p.http.request.call_count,calls)

    def test_same_second_edit_changes_version_only_for_its_provider(self):
        before=self.page(1)
        self.assertEqual(self.page(1,"reddit")["question_versions"],{})
        self.p.human("draft_answer",draft=support.ANSWER+" Check your network.",
                     correcting=True,evidence=support.SOURCE)
        self.p.restart()
        self.assertNotEqual(before["question_versions"],self.page(1)["question_versions"])
        self.assertEqual(self.page(1,"reddit")["question_versions"],{})
