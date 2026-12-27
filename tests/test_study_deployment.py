"""Retained measured deployment evidence and owner projections; no hosted runner."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_github, cloud_learning, org_learning, org_grants, org_store as store, org_study_evidence as pins
from tests.historical_engineering_fixture import PriorEngineering, REPO, BASE, HEAD
from tests.test_org_grants import payload
from tests import test_org_learning as trials


class HistoricalDeployment(PriorEngineering):
    def setUp(self):
        super().setUp()
        policy={REPO:dict(branch="main",checks={"test":"checks"},environment="staging")}
        self.enterContext(patch.dict("os.environ",CLOUD_DRAFT_REPOSITORIES=json.dumps(policy)))
        self.job()
        self.release="d"*40
        self.merge="c"*40
        self.report=dict(number=5,head=HEAD,status="merged",ci="passed",failed=[],merge=self.merge,
                         tag="v0.7.1",release=self.release,environment="staging",deployment=54)
        self.draft(state="merged",number=5,report=self.report)
        # Prior immutable grant/settled claim, not a new GitHub operation.
        with store.database(self.path,write=True) as db:
            grant=org_grants.manage(db,self.now,payload(actor="rpc",team=False,target=REPO),
                                    [dict(action="draft_pr",target=REPO)])
            claim=db.execute("""INSERT INTO org_grant_claims(grant_id,revision,actor,action,target,request_id,
                evidence,started,max_micros,outcome,spent_micros,receipt,reported)
                VALUES(%s,1,'rpc','draft_pr',%s,%s,%s,%s,0,'succeeded',0,%s,%s) RETURNING id""",
                (grant["id"],REPO,org_grants._digest("prior-draft"),org_grants._digest(HEAD),self.now,
                 org_grants._digest("pull-5"),self.now)).fetchone()[0]
            db.execute("UPDATE org_drafts SET scope=%s,claim=%s WHERE job=1",(cloud_github.fingerprint(REPO),claim))

    def design(self,db,actor="rpc"):
        offer,=pins.deployments(db,self.now,actor)
        design=trials.with_control(db,self.now,dict(trials.DESIGN,artifact=offer["artifact"]),actor)
        return offer,design

    def test_earlier_exact_merge_release_and_environment_is_source_bound(self):
        with store.database(self.path,write=True) as db:
            offered,=pins.deployments(db,self.now,"coordinator")
            self.assertEqual(offered["deployment"],dict(repo=REPO,pull=5,tag="v0.7.1",release=self.release,
                         id=54,environment="staging",observed_at=self.now))
            self.assertEqual(pins.deployments(db,self.now,"rpc"),[offered])
            self.assertEqual(pins.deployments(db,self.now,"engineering"),[offered])
            self.assertFalse(pins.deployments(db,self.now,"marketing"))
            self.assertNotIn("Private historical patch",str(offered))
            self.assertNotIn("Original issue",str(offered))
            for change in ("UPDATE org_drafts SET tries=1", "UPDATE org_drafts SET binding='stale'",
                           "UPDATE org_drafts SET scope='changed'", "UPDATE org_drafts SET report=jsonb_set(report::jsonb,'{ci}',to_jsonb('failed'::text))::text",
                           "UPDATE org_drafts SET report=(report::jsonb - 'release')::text",
                           "UPDATE org_drafts SET report=jsonb_set(report::jsonb,'{environment}',to_jsonb('prod'::text))::text",
                           "UPDATE org_grant_claims SET outcome='unknown'", "UPDATE org_grant_claims SET receipt='unrelated'",
                           "UPDATE org_coding SET patch='corrected diff'", "UPDATE org_engineering_receipts SET phase='stale'",
                           "UPDATE org_cases SET revision=revision+1"):
                with self.subTest(change=change):
                    db.execute("SAVEPOINT drift")
                    try:
                        db.execute(change)
                        self.assertFalse(pins.deployments(db,self.now,"coordinator"))
                    finally:
                        db.execute("ROLLBACK TO drift")
                        db.execute("RELEASE drift")
            self.assertEqual(pins.deployments(db,self.now,"coordinator"),[offered])
            with patch.dict("os.environ",CLOUD_DRAFT_REPOSITORIES="{}"):
                self.assertFalse(pins.deployments(db,self.now,"rpc"))

    def test_old_observation_title_is_not_approval_for_an_unrelated_role_or_new_release(self):
        with store.database(self.path,write=True) as db:
            offer,design=self.design(db)
            for actor,source in (("marketing","owner"),("rpc","simulation")):
                with self.subTest(actor=actor,source=source),self.assertRaises(store.Conflict):
                    org_learning.act(db,self.now,actor,dict(design,action="propose",source=source))
            db.execute("UPDATE org_drafts SET report=jsonb_set(report::jsonb,'{release}',to_jsonb(%s::text))::text",("e"*40,))
            self.assertNotEqual(pins.deployments(db,self.now,"rpc")[0]["artifact"],offer["artifact"])
            with self.assertRaises(store.Conflict):
                org_learning.act(db,self.now,"rpc",dict(design,action="propose"))

    def test_earlier_measured_study_withdrawn_when_source_no_longer_current(self):
        with store.database(self.path,write=True) as db:
            offer,design=self.design(db)
            row=org_learning.act(db,self.now,"rpc",dict(design,action="propose"))
            running=org_learning.act(db,self.now,"rpc",dict(action="start",id=row["id"],revision=row["revision"]))
            org_learning.act(db,self.now+1,"owner",dict(action="observe",id=row["id"],revision=running["revision"],
                             numerator=8,denominator=10,source_ref="Prior cohort result"))
            self.now=running["end"]
            after=org_learning.get(db,self.now,row["id"])
            self.assertEqual(after["deployment"],offer["deployment"])
            db.execute("UPDATE org_drafts SET tries=1 WHERE job=1")
            after=org_learning.get(db,self.now,row["id"])
            self.assertEqual(after["status"],"withdrawn")
            card=cloud_learning._study(after,db)
            self.assertNotIn("deployment",card)
            self.assertFalse(card["verified"])
            self.assertNotIn("method",card)
            self.assertFalse(db.execute("SELECT * FROM org_turns").fetchone())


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

    def test_calculation_and_method_are_scoped_and_screened(self):
        from studio import org_work
        t=trials.Learning()
        self.addCleanup(t.doCleanups)
        t.setUp()
        def calculation(title,prior=0):
            prepared=org_work.prepare(dict(kind="program",title=title,body="Do not copy this data.",
                code="return sum(data['numbers'])",fixture='{"numbers":[3,4]}',revision_of=prior),{})
            return org_work.save(t.db,t.now,store.member(t.db,"rpc"),prepared,[])
        first=calculation("Count independent results")
        active=t.propose(artifact=f"work:{first}/v:1")
        card=cloud_learning._study(active,t.db)
        self.assertEqual(card["deliverable"],dict(kind="Checked calculation",title="Count independent results",version=1))
        self.assertEqual(card["method"],trials.DESIGN["method"])
        self.assertNotIn("Do not copy",str(card))
        self.assertNotIn("numbers",str(card))
        other=calculation("Private address user@example.invalid",first)
        self.assertNotIn("deliverable",cloud_learning._study(t.read(active),t.db))
        redacted=t.propose(artifact=f"work:{other}/v:2",method="Private contacts user@example.invalid")
        card=cloud_learning._study(redacted,t.db)
        self.assertEqual(card["deliverable"],dict(kind="Checked calculation",version=2))
        self.assertNotIn("method",card)
        self.assertNotIn("example.invalid",str(card))

    def test_current_project_title_and_withheld_source(self):
        from tests import test_storyboard
        from studio import org_briefs
        b=test_storyboard.Board()
        self.addCleanup(b.doCleanups)
        b.setUp()
        b.save(links=org_briefs.marketing(None,test_storyboard.NOW)["sources"])
        b.attach()
        b.manager()
        now=test_storyboard.NOW+20
        with b.db() as db:
            row=org_learning.act(db,now,"marketing",dict(trials.DESIGN,action="propose",
                artifact=f"project:{b.project}/work:{b.work}/v:1"))
            current=cloud_learning._study(row,db)
            self.assertEqual(current["deliverable"]["kind"],"Accepted project")
            self.assertEqual(current["deliverable"]["version"],1)
            self.assertNotIn("PRIVATE_",str(current))
        b.action(b.args(),"hold")
        with b.db() as db:
            self.assertNotIn("deliverable",cloud_learning._study(org_learning.get(db,now,row["id"]),db))
