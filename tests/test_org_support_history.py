"""Public history and completed read limits using local, simulated provider responses."""
from unittest import TestCase

from studio import cloud_public, org_grants, org_public, org_store as store
from tests import test_org_public_support as support
from tests.test_org_public_references import TIMING
from tests.test_org_social import X_ME, mentions, post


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
        items=[post(1001+i,at=self.f.now-i,text=support.QUESTION) for i in range(count)]
        self.assertTrue(self.p.tick(X_ME,mentions(*items)))
        self.p.restart()

    def test_older_local_draft_is_still_reviewable(self):
        self.p.intake()
        self.p.human("draft_answer",draft=support.ANSWER,evidence=support.SOURCE)
        self.newer(16)
        q=next(q for q in self.p.view()["questions"] if q["case_id"]==1)
        self.assertEqual(q["draft"],support.ANSWER)
        receipt=cloud_public.edit(self.p.s,dict(action="verify_answer",case_id=1,revision=q["revision"],
                                 approved=True,observed=q["draft"],reply_url=support.LINK))
        self.assertEqual(next(q["status"] for q in receipt["questions"] if q["case_id"]==1),"answered")

    def test_confirmed_question_can_be_corrected_from_history(self):
        self.p.intake()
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

    def final_read(self,daily,budget):
        with store.database(self.f.path,write=True) as db:
            permission=org_grants.manage(db,self.f.now,dict(action="grant",operation="social_read",
                actor="marketing",team=False,target="x:42",day_limit=daily,limit_micros=budget,max_micros=400000,
                expires_at=self.f.now+200000,evidence="Review the original",remedy="Hold for review",confirm=True),
                [dict(action="social_read",target="x:42")])
        self.p.ready(writable=False,purpose="support")
        self.assertTrue(self.p.tick(X_ME,mentions(post(501,at=self.f.now,text=support.QUESTION))))
        self.p.restart()
        with store.database(self.f.path) as db:
            self.assertFalse(org_public.grant(db,self.f.now,org_public.account(db,"x"),"social_read"))
        self.assertEqual(len(self.p.packet()["support_questions"]),1)
        self.assertFalse(self.p.tick(after=21605))
        self.assertEqual(self.f.one("SELECT count(*) FROM org_grant_claims")[0],2)
        return permission

    def test_final_daily_read_can_produce_one_local_draft(self):
        self.final_read(2,6000000)
        self.assertIn("Nothing was sent",self.p.answer(self.p.packet()))
        self.assertEqual(self.f.one("SELECT count(*) FROM org_grant_claims")[0],2)

    def test_exact_spend_cap_preserves_the_read_but_revocation_invalidates_it(self):
        permission=self.final_read(10,800000)
        self.f.now+=86400
        packet=self.p.packet()
        self.assertTrue(packet["support_questions"])
        self.assertFalse(self.p.tick())
        with store.database(self.f.path,write=True) as db:
            org_grants.manage(db,self.f.now,dict(action="revoke",**permission),[])
        self.assertIsInstance(self.p.answer(packet),store.Held)
        self.assertNotIn("support_questions",self.p.packet())

    def test_negative_quantities_are_not_supported_by_an_unsigned_fact(self):
        self.p.intake(TIMING)
        packet=self.p.packet()
        def draft(number):
            answer="The base aims for a "+number+"-second block interval."
            choice=dict(case_id=1,revision=1,answer=answer,reference_id=2)
            with store.database(self.f.path,write=True) as db:
                return org_public.apply(db,store.member(db,"community"),packet,dict(support_answer=choice),self.f.now)
        for number in ("−150","-150","－150","− 150","±150","∓150","–150","— 150"):
            self.assertIsInstance(draft(number),store.Held)
        self.assertIn("Nothing was sent",draft("150"))
