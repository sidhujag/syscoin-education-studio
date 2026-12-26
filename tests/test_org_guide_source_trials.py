"""Reviewed findings on an opt-in guide also constrain the attached experiment."""
from unittest import TestCase
from contextlib import ExitStack
from tests import archived_review_fixture
from unittest.mock import patch

from studio import guide_sources, org_learning, org_guides, org_knowledge, org_lineage, org_store as store
from tests import test_org_guide_methods as methods, test_org_review_memory as reviews


class TrialSources(TestCase):
    def setUp(self):
        self.enterContext(patch.object(guide_sources,"OFFICIAL",()))
        t=archived_review_fixture.ArchivedReview()
        self.addCleanup(t.doCleanups)
        t.setUp()
        job,self.note=t.result()
        body="Check this. "+reviews.FACT
        event=t.handoff(job,"auxpow",body)
        context=t.message(event,body)
        self.assertIn(reviews.FACT,str(context["messages"]))
        f=self.methods=methods.GuideMethods()
        f.t=methods.fixtures.Learning()
        f.t.path=t.f.path
        f.t.now=t.f.now
        f.t.scope=self.enterContext(ExitStack())
        f.t.db=f.db=f.t.start_write()
        f.design=methods.fixtures.with_control(f.db,f.t.now,methods.fixtures.DESIGN)
        f.card("share",0)
        self.original=f.adopt(1)
        candidate=dict(methods.guides.CARD,action="trial_revision",id=1,revision=1,
                       source_note=0,example=reviews.FACT)
        receipt=org_guides.apply(f.db,store.member(f.db,"auxpow"),context,dict(guide=candidate),f.t.now)
        self.assertIn("optional trial",receipt)
        self.assertIn(reviews.FACT,str(f.lookup("@guides:1")))

    def test_approved_guide_rolls_back_after_finding_withdrawal(self):
        f=self.methods
        result=f.adopt(2)
        inputs=org_lineage.Inputs()
        self.assertEqual([c["revision"] for c in f.lookup(inputs=inputs)],[2])
        org_guides.remember(f.db,99,inputs.guides)
        org_knowledge.withdraw(f.db,self.note,now=f.t.now)
        f.t.finish_write()
        with store.database(f.t.path) as f.db:
            self.assertEqual(f.db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual([c["revision"] for c in f.lookup("@guides:1")],[1])
            self.assertEqual(f.lookup()[0]["verified_study"]["id"],self.original["id"])
            self.assertFalse(org_guides.session_current(f.db,dict(id=99,actor="rpc"),f.t.now))
            self.assertEqual(methods.studies.get(f.db,f.t.now,result["id"])["status"],"withdrawn")

    def test_rejected_copies_hide_only_the_impacted_revision(self):
        f=self.methods
        failed=f.t.verify(f.measured(2,2))
        rejected=f.t.call(failed,"decide",decision="reject",reason="Below the target.",share=True,
                          lesson=reviews.FACT)
        self.assertTrue(org_guides.recommendations(f.db,f.t.now,"rpc")(rejected))
        org_knowledge.withdraw(f.db,self.note,now=f.t.now)
        self.assertFalse(org_guides.recommendations(f.db,f.t.now,"rpc")(rejected))
        self.assertTrue(org_guides.study_audience(f.db,"rpc")(self.original))
        self.assertTrue(org_guides.study_audience(f.db,"owner")(rejected))
