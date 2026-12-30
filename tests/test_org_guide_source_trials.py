"""Reviewed findings on an opt-in guide also constrain the attached experiment."""
from unittest import TestCase
from unittest.mock import patch

from studio import guide_sources, org_learning, org_guides, org_knowledge, org_lineage, org_store as store
from tests import test_org_guide_methods as methods

FACT="Review the current reference example."


class TrialSources(TestCase):
    def setUp(self):
        self.enterContext(patch.object(guide_sources,"OFFICIAL",()))
        f=self.methods=methods.GuideMethods()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.original=f.adopt(1)
        self.note=f.note()
        receipt=f.card("trial_revision",1,source_note=self.note,example=FACT)
        self.assertIn("optional trial",receipt)
        self.assertIn(FACT,str(f.lookup("@guides:1")))

    def test_approved_guide_rolls_back_after_finding_withdrawal(self):
        f=self.methods
        result=f.adopt(2)
        inputs=org_lineage.Inputs()
        self.assertEqual([c["revision"] for c in f.lookup(inputs=inputs)],[2])
        self.assertTrue(inputs.current(f.db,f.t.now))
        org_knowledge.withdraw(f.db,self.note,now=f.t.now)
        f.t.finish_write()
        with store.database(f.t.path) as f.db:
            self.assertEqual(f.db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual([c["revision"] for c in f.lookup("@guides:1")],[1])
            self.assertEqual(f.lookup()[0]["verified_study"]["id"],self.original["id"])
            self.assertFalse(inputs.current(f.db,f.t.now))
            self.assertEqual(methods.studies.get(f.db,f.t.now,result["id"])["status"],"withdrawn")

    def test_rejected_current_source_hides_only_impacted_trial(self):
        f=self.methods
        failed=f.t.verify(f.measured(2,2))
        rejected=f.t.call(failed,"decide",decision="reject",reason="Below the target.",share=True,
                          lesson=FACT)
        self.assertTrue(org_guides.recommendations(f.db,f.t.now,"rpc")(rejected))
        org_knowledge.withdraw(f.db,self.note,now=f.t.now)
        current=methods.studies.get(f.db,f.t.now,rejected["id"])
        self.assertEqual(current["status"],"withdrawn")
        self.assertNotIn(rejected["id"],{r["id"] for r in methods.studies.lessons(f.db,f.t.now,actor="rpc")})
        self.assertTrue(org_guides.study_audience(f.db,"rpc")(self.original))
        self.assertTrue(org_guides.study_audience(f.db,"owner")(rejected))
