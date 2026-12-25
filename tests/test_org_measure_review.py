"""Paired, scoped review of synthetic Spanish cohorts under real project permissions."""
from unittest import TestCase

from studio import cloud_learning, org_learning, org_store as store
from tests import test_org_exposure as fixture, test_org_learning
from tests import seeded_roster


class Comparison(TestCase):
    def setUp(self):
        self.group=t=fixture.Tutorial()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.f=t.f
        t.invite()

    def start(self,**fields):
        t=self.group
        design=dict(source="community",subject=t.project,metric="return_7d",
            title="Network labels",hypothesis="Readers can identify the test chain.",
            method="Use the same network example.",tools=["testnet status"],cases=["Spanish quickstart"],
            minimum=5,threshold=10,consequential=True,artifact=t.ref,budget_micros=2_000_000,
            stop_rule="Stop during an outage.")
        proposal=t.trial.action("editorial","propose",**dict(design,**fields))
        return t.trial.action("coordinator","start",proposal,reviewers=["protocol-research","engineering-tools"])

    def finish(self,study,*,people=6,cost=0):
        t=self.group
        t.trial.period(t.people[:people],t.project,completions=min(people,5),resolved=min(people,5),returns=3)
        self.f.now+=fixture.WEEK
        seeded_roster.init(self.f.path,self.f.now)
        row=t.read(study)
        if cost is not None:
            row=t.trial.action("owner","observe",row,cost_micros=cost,source_ref=f"private-ledger-{row['id']}")
        return row

    def comparison(self,db,row,who="coordinator"):
        # Retained historical reports are explicit reads, not central inference
        # packets. Check the actor's current study access before comparing.
        report=org_learning.get(db,self.f.now,row["id"],who)
        return org_learning.comparison(db,self.f.now,report,who)

    def test_lead_aster_reviewers_and_owner_compare_identical_counts_without_private_posts(self):
        t,f=self.group,self.f
        row=self.finish(self.start())
        with store.database(f.path) as db:
            panel=self.comparison(db,row,"editorial")
            self.assertIsNone(panel["baseline_study"])
            self.assertEqual(panel["differences"],["tutorial text"])
            for side,n,repeats,returns,cost in (("baseline",2,4,1,None),("observed",5,1,3,0)):
                data=panel[side]
                self.assertEqual((data["attempts"],data["cost_micros"]),(6,cost))
                for metric,total in (("onboarding_completion",n),("repeat_questions",repeats),("return_7d",returns)):
                    self.assertEqual(data[metric],dict(numerator=total,denominator=6,missing=0))
            self.assertEqual(cloud_learning.view(db,f.now)["studies"][0]["comparison"],panel)
            for secret in ("Private name","private-ledger","Private question","Private guidance",
                           fixture.GUIDE,"@example.invalid"):
                self.assertNotIn(secret,str(panel))
        for reviewer in row["assigned_reviewers"]:
            with store.database(f.path) as db:
                self.assertEqual(self.comparison(db,row,reviewer),panel)
                self.assertNotIn("meets_threshold",panel)
            row=t.trial.action(reviewer,"review",row,decision="verify",receipt=row["receipt"],
                               evidence_ref="checked-"+reviewer,reason="Counted return visits.")
        with store.database(f.path) as db:
            self.assertEqual(self.comparison(db,row,"coordinator"),panel)
        row=t.trial.action("coordinator","decide",row,**test_org_learning.LEARN)
        seeded_roster.init(f.path,f.now)
        with store.database(f.path) as db:
            for actor in ("editorial","coordinator","owner"):
                self.assertEqual(self.comparison(db,row,actor),panel)
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
        f.submit(t.people[0],"withdraw")
        seeded_roster.init(f.path,f.now)
        with store.database(f.path) as db:
            self.assertIsNone(self.comparison(db,row))
            self.assertNotIn("comparison",cloud_learning.view(db,f.now)["studies"][0])

    def test_comparable_cost_and_input_differences_require_a_current_matching_finding(self):
        t,f=self.group,self.f
        older=t.keep(self.finish(self.start(),cost=375_000))
        t.control=t.project
        t.next_cohort()
        newer=self.finish(self.start(method="Select the chain and check its block.",
                                     tools=["explorer"],cases=["Menu","Explorer"]),cost=0)
        with store.database(f.path) as db:
            panel=self.comparison(db,newer,"editorial")
            self.assertEqual(panel["differences"],["method description","tools","cases"])
            self.assertEqual(panel["baseline_study"],older["id"])
            self.assertEqual(panel["baseline"]["cost_micros"],375_000)
            self.assertEqual(panel["observed"]["cost_micros"],0)
        t.trial.action("owner","stop_study",older,reason="Withdraw the prior study.")
        seeded_roster.init(f.path,f.now)
        with store.database(f.path) as db:
            now=self.comparison(db,newer,"editorial")
            self.assertEqual(now["differences"],[])
            self.assertIsNone(now["baseline_study"])
            self.assertIsNone(now["baseline"]["cost_micros"])
            # Unchanged, authorized participant counts remain valid independently.
            self.assertEqual(now["baseline"]["return_7d"]["numerator"],3)
            self.assertEqual(now["observed"]["cost_micros"],0)

    def test_short_sample_does_not_become_a_zero_or_a_verified_finding(self):
        t,f=self.group,self.f
        study=self.start()
        with store.database(f.path) as db:
            self.assertIsNone(self.comparison(db,study))
        row=self.finish(study,people=4,cost=None)
        self.assertEqual(row["status"],"inconclusive")
        with store.database(f.path) as db:
            panel=self.comparison(db,row)
            self.assertEqual(panel["baseline"]["attempts"],6)
            self.assertTrue(all(x is None for x in panel["observed"].values()))
            self.assertEqual(panel,cloud_learning.view(db,f.now)["studies"][0]["comparison"])

    def test_sufficient_attempts_with_too_few_reported_outcomes(self):
        t,f=self.group,self.f
        study=self.start()
        for index,user in enumerate(t.people):
            if index:
                f.invite(user,t.project)
            f.submit(user,"join",consent=True)
            f.submit(user,"attempt")
            if index<4:
                f.submit(user,"outcome",step="completed")
        f.now+=2*fixture.WEEK
        with store.database(f.path) as db:
            panel=self.comparison(db,study)
            self.assertEqual(panel["observed"]["attempts"],6)
            self.assertIsNone(panel["observed"]["onboarding_completion"])
            self.assertEqual(panel,cloud_learning.view(db,f.now)["studies"][0]["comparison"])

    def test_same_control_but_different_measure_cannot_supply_a_cost(self):
        t,f=self.group,self.f
        older=t.keep(self.finish(self.start(metric="onboarding_completion"),cost=375_000))
        self.assertEqual(older["spend_micros"],375_000)
        t.control=t.project
        t.next_cohort()
        newer=self.finish(self.start())
        with store.database(f.path) as db:
            panel=self.comparison(db,newer,"editorial")
            self.assertIsNone(panel["baseline_study"])
            self.assertIsNone(panel["baseline"]["cost_micros"])

    def test_six_answers_from_one_person_are_below_the_floor(self):
        t,f=self.group,self.f
        study=self.start()
        for index,user in enumerate(t.people):
            if index:
                f.invite(user,t.project)
            f.submit(user,"join",consent=True)
            f.submit(user,"attempt")
            f.submit(user,"outcome",step="completed")
        user=t.people[0]
        for n in range(6):
            f.submit(user,"question",body=f"Private exchange {n}")
            person=f.member(user)
            post=person["posts"][0]["id"]
            f.act(f.a,"answer",person,body="Private note",approved=True,post=post)
            f.submit(user,"reopen",post=post)
        f.now+=2*fixture.WEEK
        with store.database(f.path) as db:
            panel=self.comparison(db,study)
            self.assertIsNone(panel["observed"]["repeat_questions"])
            self.assertEqual(panel["observed"]["return_7d"],dict(numerator=0,denominator=6,missing=0))
            self.assertEqual(panel,cloud_learning.view(db,f.now)["studies"][0]["comparison"])

    def test_cold_historical_comparison_is_an_explicit_aggregate_read(self):
        row=self.group.keep(self.finish(self.start()))
        seeded_roster.init(self.f.path,self.f.now)
        # Historical aggregate reads survive restart without creating a
        # hosted turn, attaching a private message, or expanding raw records.
        with store.database(self.f.path) as db:
            panel=self.comparison(db,row,"owner")
            self.assertEqual(panel["observed"]["return_7d"]["numerator"],3)
            self.assertEqual(panel,cloud_learning.view(db,self.f.now)["studies"][0]["comparison"])
            for secret in ("Private name","private-ledger","Private question","Private guidance",
                           fixture.GUIDE,"@example.invalid"):
                self.assertNotIn(secret,str(panel))
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
