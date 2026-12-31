"""Current owner evidence projections; no hosted runner."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_learning, org_learning
from tests import test_org_learning as trials


class OwnerEvidence(TestCase):
    def test_guide_reference_and_historical_title_omit_source_and_body(self):
        from tests import test_org_guide_methods as guides, test_org_guides
        g=guides.GuideMethods()
        self.addCleanup(g.doCleanups)
        g.setUp()
        kept=g.adopt(1)
        g.card("trial_revision",1,title="Draft replacement")
        report=org_learning.get(g.db,g.t.now,kept["id"])
        card=cloud_learning._study(report,g.db)
        self.assertEqual(card["deliverable"],dict(kind="Reference guide",title="Word counts",version=1))
        for private in (test_org_guides.URL,"Draft replacement",test_org_guides.CARD["example"],"work_pin"):
            self.assertNotIn(private,str(card))
        g.card("withdraw",2)
        after=cloud_learning._study(org_learning.get(g.db,g.t.now,kept["id"]),g.db)
        self.assertNotIn("deliverable",after)
        self.assertNotIn("method",after)

    def test_project_and_method_are_scoped_and_screened(self):
        from tests.test_org_study_evidence import approve, brief
        t=trials.Learning()
        self.addCleanup(t.doCleanups)
        t.setUp()
        first=brief(t,"Count independent results")
        active=t.propose(artifact=f"project:{approve(t,first)}/work:{first}/v:1")
        card=cloud_learning._study(active,t.db)
        self.assertEqual(card["deliverable"],dict(kind="Accepted project",title="Count independent results",version=1))
        self.assertEqual(card["method"],trials.DESIGN["method"])
        self.assertNotIn("Internal fixture",str(card))
        other=brief(t,"Private address user@example.invalid",first)
        self.assertNotIn("deliverable",cloud_learning._study(t.read(active),t.db))
        redacted=t.propose(artifact=f"project:{approve(t,other)}/work:{other}/v:2",method="Private contacts user@example.invalid")
        card=cloud_learning._study(redacted,t.db)
        self.assertEqual(card["deliverable"],dict(kind="Accepted project",version=2))
        self.assertNotIn("method",card)
        self.assertNotIn("example.invalid",str(card))

    def test_current_project_title_and_withheld_source(self):
        from studio import org_work, org_store as store
        from tests.test_org_study_evidence import approve, brief
        t=trials.Learning()
        self.addCleanup(t.doCleanups)
        t.setUp()
        spec=org_work.prepare(dict(kind="brief",title="Current project report",
            body="PRIVATE_BODY fixture",code="",revision_of=0,fixture=""),None)
        first=org_work.save(t.db,t.now,store.member(t.db,"rpc"),spec,
            [{"title":"PRIVATE_SOURCE fixture","url":"https://example.invalid/source"}])
        report=t.propose(artifact=f"project:{approve(t,first)}/work:{first}/v:1")
        current=cloud_learning._study(report,t.db)
        self.assertEqual(current["deliverable"],dict(kind="Accepted project",title="Current project report",version=1))
        self.assertNotIn("PRIVATE_",str(current))
        brief(t,"Private replacement",first)
        self.assertNotIn("deliverable",cloud_learning._study(t.read(report),t.db))
