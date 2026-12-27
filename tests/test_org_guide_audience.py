"""A shared study can narrow the audience of a guide, never enlarge it."""
import json
from unittest import TestCase

from studio import org_guides, org_learning as studies
from studio import org_knowledge, org_store as store, org_study_evidence as pins
from tests import test_org_guide_methods as methods
from tests.native_signed_checks import measured


DECISION = dict(reason="Check the control again.",share=True,lesson="Hold the cobalt variant.")


class Audience(TestCase):
    def setUp(self):
        self.f = methods.GuideMethods()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.t,self.db = self.f.t,self.f.db

    def negative(self,revision=1,decision="reject",**kwargs):
        checked = self.t.verify(self.f.measured(revision,2,**kwargs))
        return self.t.call(checked,"decide",decision=decision,**DECISION)

    def lessons(self,actor):
        return [r["id"] for r in studies.lessons(self.db,self.t.now,actor=actor)]

    def read(self,row,actor):
        return studies.get(self.db,self.t.now,row["id"],actor)

    def hidden(self,row,actor="marketing"):
        self.assertNotIn(row["id"],self.lessons(actor))
        self.assertNotIn(row["id"],[r["id"] for r in studies.view(self.db,self.t.now,actor)])
        with self.assertRaises(store.Conflict):
            studies.get(self.db,self.t.now,row["id"],actor)
        # Neither a repeated explicit read nor a recommendation can
        # enlarge the original guide audience.
        self.assertFalse(org_guides.recommendations(self.db,self.t.now,actor)(row))

    def test_rejected_candidate_preserves_fallback_and_scoped_negative_lesson(self):
        first=self.f.adopt(1)
        self.f.card("trial_revision",1,summary="Candidate for a new comparison.")
        second=self.f.adopt(2,prior_id=first["id"])
        self.hidden(second)
        failed=self.negative(2)
        self.hidden(failed)
        for actor in ("rpc","auxpow","operations","coordinator"):
            self.assertEqual(self.lessons(actor),[failed["id"],first["id"]])
        self.assertEqual(self.read(failed,"operations")["lesson"],failed["lesson"])
        self.assertTrue(org_guides.recommendations(self.db,self.t.now,"operations")(failed))
        self.assertEqual(self.f.lookup()[0]["revision"],1)
        self.assertEqual(studies.history(self.db,self.t.now,failed["id"])[-1]["decision"],"reject")
        self.t.call(failed,"stop_study","owner",reason="Recheck the latest source.")
        self.assertFalse(org_guides.recommendations(self.db,self.t.now,"operations")(self.read(failed,"operations")))
        self.assertEqual(self.lessons("operations"),[second["id"]])
        self.assertEqual(self.f.lookup()[0]["revision"],2)
        self.f.card("withdraw",2)
        self.assertFalse(self.lessons("operations"))
        self.assertFalse(self.lessons("marketing"))
        self.assertFalse(self.f.lookup())

    def test_revise_direct_request_withdrawn_source_and_no_reuse(self):
        source=self.f.note()
        self.f.card("replace",1,source_note=source)
        row=self.negative(2,"revise")
        self.hidden(row)
        self.assertFalse(org_guides.recommendations(self.db,self.t.now,"operations")(row,repeat=True))
        with self.assertRaises(PermissionError):
            self.t.call(row,"challenge","marketing",reason="Unrelated challenge.")
        self.assertEqual(self.read(row,"operations")["lesson"],row["lesson"])
        self.assertTrue(org_guides.recommendations(self.db,self.t.now,"operations")(row))
        org_knowledge.withdraw(self.db,source,now=self.t.now)
        self.assertFalse(org_guides.recommendations(self.db,self.t.now,"operations")(self.read(row,"operations")))
        self.assertFalse(self.lessons("operations"))

    def test_unshared_verdict_is_not_a_recommendation_until_explicitly_shared(self):
        review=self.t.verify(self.f.measured(1,count=2))
        row=self.t.call(review,"decide",decision="reject",**dict(DECISION,share=False))
        self.assertFalse(org_guides.recommendations(self.db,self.t.now,"operations")(row))
        self.assertFalse(self.lessons("operations"))
        self.assertFalse(self.lessons("marketing"))
        self.t.call(row,"share")
        self.assertEqual(self.lessons("operations"),[row["id"]])
        self.assertFalse(self.lessons("marketing"))

    def test_studio_guide_remains_visible_except_to_simulated_readers(self):
        self.f.card("share_studio",0,title="Broad test")
        adopted=self.f.adopt(1,artifact="guide:2/v:1")
        self.assertEqual(self.lessons("marketing"),[adopted["id"]])
        row=self.negative(artifact="guide:2/v:1")
        actor="marketing"
        self.assertEqual(self.lessons(actor),[row["id"]])
        self.assertEqual(self.read(row,actor)["lesson"],row["lesson"])
        self.db.execute("INSERT INTO org_reading(member_id) VALUES(%s)",(actor,))
        self.assertFalse(self.lessons(actor))
        with self.assertRaises((ValueError,PermissionError)):
            self.read(row,actor)
        self.assertFalse(org_guides.study_audience(self.db,actor)(row))
        self.assertEqual(studies.get(self.db,self.t.now,row["id"])["lesson"],row["lesson"])

    def test_unassigned_outside_review_requires_a_current_explicit_recipient(self):
        row=self.f.measured(1,count=2)
        actor="marketing"
        self.assertNotEqual(store.member(self.db,actor)["sector"],"engineering")
        self.assertFalse(row["assigned_reviewers"])
        self.assertFalse(self.db.table_exists("org_study_offers"))
        with self.assertRaises(store.Conflict):
            self.read(row,actor)
        self.assertEqual(self.read(row,"operations")["receipt"],row["receipt"])
        assigned=self.t.call(row,"resolve","coordinator",reviewers=[actor],
                             reason="Assign a current independent reviewer.")
        self.assertEqual(assigned["assigned_reviewers"],[actor])
        self.assertEqual(self.read(assigned,actor)["receipt"],assigned["receipt"])
        with self.assertRaises(store.Conflict):
            self.read(assigned,"community")
        checked=self.t.verify(assigned,actor)
        rejected=self.t.call(checked,"decide",decision="reject",**DECISION)
        with self.assertRaises(store.Conflict):
            self.read(rejected,actor)
        self.assertFalse(self.db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_outside_reviewer_can_verify_without_gaining_following_outcomes(self):
        actor="marketing"
        row=self.t.call(self.f.study(1),"start",reviewers=[actor])
        self.t.observe(row,numerator=2)
        self.t.now=row["end"]
        review=self.read(row,actor)
        self.assertEqual(review["status"],"review")
        self.assertTrue(review["receipt"])
        checked=self.t.verify(self.t.read(row),actor)
        rejected=self.t.call(checked,"decide",decision="reject",**DECISION)
        self.hidden(rejected,actor)

    def test_controls_and_new_baseline_pin_obey_the_same_audience(self):
        row=self.negative()
        ref=f"study:{row['id']}"
        design=dict(subject=row["subject"],direction=row["direction"],baseline_ref=ref,
                    baseline=dict(numerator=2,denominator=10,missing=0),baseline_cost_micros=None)
        def offered(actor):
            return [r["baseline_ref"] for r in pins.controls(self.db,self.t.now,actor)]
        self.assertIn(ref,offered("operations"))
        self.assertNotIn(ref,offered("marketing"))
        with self.assertRaises(store.Conflict):
            pins.owner_pin(self.db,self.t.now,design,row["metric"],actor="marketing")
        self.assertTrue(pins.owner_pin(self.db,self.t.now,design,row["metric"],actor="operations"))

    def test_audience_check_is_lazy_and_reuses_one_lookup_per_guide(self):
        row=self.negative()
        design=json.loads(self.db.execute("SELECT design FROM org_studies WHERE id=%s",(row["id"],)).fetchone()[0])
        calls=[]
        with measured(self.db,sql=calls):
            visible=org_guides.study_audience(self.db,"operations")
            self.assertTrue(visible({"artifact":"activity"}))
            self.assertFalse(calls)
            self.assertTrue(visible(row))
            before=len(calls)
            self.assertTrue(visible(design))
            self.assertEqual(len(calls),before)
        self.assertEqual(self.read(row,"operations")["lesson"],row["lesson"])
        self.db.execute("UPDATE org_members SET sector='marketing' WHERE id='operations'")
        self.hidden(row,"operations")
        self.assertFalse(org_guides.study_audience(self.db,"operations")(row))
