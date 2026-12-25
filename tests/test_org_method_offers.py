"""Check historical guide offer pins without any hosted model dispatch."""
from tests import historical_session_fixture as historical_sessions
from unittest import TestCase

from studio import org_quality, org_sessions, org_store as store
from tests import test_org_method_cases as cases, test_org_quality as q


QUESTION = "Which baseline is available for this check?"
CLAIM = "The approved baseline is Word counts, guide #1 revision 1."
SKIP = dict(kind="",title="",brief="",helpers=0,cents=0,verify="",targets=[],effort="")


class MethodOffers(TestCase):
    def setUp(self):
        self.m = cases.Methods()
        self.addCleanup(self.m.doCleanups)
        self.m.setUp()

    def test_withdrawn_baseline_no_longer_current_without_any_provider_call(self):
        m=self.m
        context,_=m.offer()
        self.assertTrue(org_quality.current(m.db,context,q.NOW))
        m.g.card("withdraw",1)
        self.assertFalse(org_quality.current(m.db,context,q.NOW))
        self.assertNotIn(cases.BASE,m.choices())
        self.assertFalse(m.db.execute("SELECT 1 FROM org_sessions").fetchone())

    def test_withdrawn_baseline_cannot_create_a_historical_queued_task(self):
        m=self.m
        grant=q.assigned(m.db)
        context,_=m.offer()
        m.g.card("withdraw",1)
        with self.assertRaises(store.Conflict):
            historical_sessions.stage(m.db,store.member(m.db,q.AUTHOR),99,q.NOW,context,
                               m.task(effort="",helpers=0,**grant))
        self.assertFalse(m.db.execute("SELECT 1 FROM org_sessions").fetchone())

    def test_current_selection_queues_the_offered_baseline(self):
        m=self.m
        job=m.send()
        self.assertEqual(tuple(m.db.execute(
            "SELECT state,artifact FROM org_sessions JOIN org_method_cases ON job=id WHERE id=?",(job,)
        ).fetchone()),("queued",cases.BASE))

    def test_revised_candidate_invalidates_advice_even_if_baseline_stays(self):
        m = self.m
        m.revise()
        context,_ = m.offer()
        self.assertTrue(org_quality.current(m.db,context,q.NOW))
        m.g.card("trial_revision",2,summary="Recheck the next revision.")
        self.assertIn(cases.BASE,m.choices())
        self.assertNotIn(cases.TRIAL,m.choices())
        self.assertFalse(org_quality.current(m.db,context,q.NOW))

    def test_newer_guides_do_not_retire_an_eligible_offer_or_retarget_selection(self):
        m = self.m
        grant = q.assigned(m.db)
        context,schema = m.offer()
        for key in (2,3):
            m.g.card("share",0,title=f"Second method {key}")
            m.g.adopt(1,artifact=f"guide:{key}/v:1")
        q.NOW = m.g.t.now
        self.assertNotIn(cases.BASE,m.choices())
        self.assertTrue(org_quality.current(m.db,context,q.NOW))
        job = m.f.launch(m.db,choice=m.task(**grant),prior=(context,schema))
        self.assertEqual(m.db.execute("SELECT artifact FROM org_method_cases WHERE job=?",(job,)).fetchone()[0],
                         cases.BASE)
