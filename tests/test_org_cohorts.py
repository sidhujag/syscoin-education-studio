"""Opt-in two-week comparisons. Synthetic participants, a fake clock and no service calls."""
from unittest import TestCase

from studio import cloud_learning, org_learning as studies
from studio import org_store as store
from tests import test_org_experiments as agents, test_org_learning as learning
from tests.native_pg_fixture import reopen_workspace


class CohortTiming(TestCase):
    def setUp(self):
        self.fixture=learning.Onboarding()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.f=f=self.fixture.f
        self.control,self.people=f.viewers[:6],f.viewers[6:]
        self.baseline=previous=f.invite(self.control[0])
        self.fixture.period(self.control,previous,resolved=2,returns=1)
        f.now+=7*store.DAY
        self.project=f.invite(self.people[0],baseline=previous)
        with store.database(f.path,write=True) as db:
            studies.install(db)
            db.execute("UPDATE org_control SET enabled=1")

    def choices(self):
        # The actual per-measure observation boundary, not a model menu.
        with store.database(self.f.path) as db:
            evidence=studies._evidence(db,self.f.now,new_cohort=True)
            return {metric for metric in studies.METRICS
                    if not evidence.get((self.project,metric),{}).get("withdrawn")
                    and not studies.measurement_started(evidence.get((self.project,metric)))}

    def test_exact_cohort_proposal_is_independent_of_unrelated_older_observations(self):
        f=self.f
        for person in self.control:
            f.now+=1
            f.invite(person,baseline=self.baseline)
            f.submit(person,"join",consent=True)
            f.submit(person,"question",body="Which network should I choose?")
        f.path=f.s.swarm.db_path=reopen_workspace(self,f.path)
        design=dict(agents.DESIGN,source="community",subject=self.project,metric="question_resolution")
        for key in ("baseline","baseline_ref","direction"):
            del design[key]
        with store.database(f.path,write=True) as db:
            row=studies.act(db,f.now,"community-spanish",design)
            self.assertEqual(row["subject"],self.project)
            self.assertFalse(row["registration_closed"])

    def test_consent_is_not_a_contribution_but_a_proposal_closes_return_registration(self):
        f=self.f
        self.assertEqual(self.choices(),set(studies.METRICS))
        f.submit(self.people[0],"join",consent=True)
        self.assertEqual(self.choices(),set(studies.METRICS))
        f.submit(self.people[0],"proposal",body="Try a clearer introduction.")
        self.assertEqual(self.choices(),{"question_resolution","repeat_questions"})
        self.assertFalse(self.fixture.begin(self.project,"return_7d")["predeclared"])
        f.submit(self.people[0],"question",body="Where is the guide?")
        self.assertFalse(self.choices())

    def test_one_pending_question_counts_before_feedback_for_all_current_measures(self):
        f=self.f
        f.submit(self.people[0],"join",consent=True)
        f.submit(self.people[0],"question",body="Where is the guide?")
        self.assertFalse(self.choices())
        for metric in ("repeat_questions","return_7d"):
            self.assertFalse(self.fixture.begin(self.project,metric)["predeclared"])
        row=self.fixture.begin(self.project)
        self.assertFalse(row["predeclared"])
        f.now=row["end"]
        with store.database(f.path) as db:
            final=studies.get(db,f.now,row["id"])
            self.assertEqual(final["status"],"inconclusive")
            self.assertEqual((final["observed"]["missing"],final["observed"]["denominator"]),(1,0))

    def test_start_registration_survives_join_only_and_closes_on_first_contribution(self):
        f=self.f
        leader="spanish-examples"
        design=dict(agents.DESIGN,source="community",subject=self.project,metric="return_7d")
        for field in ("baseline","baseline_ref","direction"):
            del design[field]
        with store.database(f.path,write=True) as db:
            row=studies.act(db,f.now,leader,design)
        f.submit(self.people[0],"join",consent=True)
        with store.database(f.path) as db:
            self.assertFalse(studies.get(db,f.now,row["id"])["registration_closed"])
        f.submit(self.people[0],"proposal",body="Try a clearer introduction.")
        with store.database(f.path,write=True) as db:
            current=studies.get(db,f.now,row["id"])
            self.assertTrue(current["registration_closed"])
            # Explicit descriptive tracking may start; it cannot acquire the
            # predeclared status or outcome credit after the first attempt.
            started=studies.act(db,f.now,leader,dict(action="start",id=current["id"],revision=current["revision"],reviewers=["protocol-research"]))
            self.assertFalse(started["predeclared"])
        f.now=started["end"]
        self.assertFalse(self.read(started)["verified"])

    def test_pending_contribution_closes_exactly_the_return_measure(self):
        f=self.f
        f.submit(self.people[0],"join",consent=True)
        f.submit(self.people[0],"proposal",body="Try a clearer introduction.")
        self.assertEqual(self.choices(),{"question_resolution","repeat_questions"})
        f.submit(self.people[0],"withdraw")
        self.assertFalse(self.choices())

    def begin(self,budget=0,metric="question_resolution"):
        design=dict(agents.DESIGN,source="community",subject=self.project,budget_micros=budget,metric=metric)
        for field in ("action","baseline","baseline_ref","direction"):
            del design[field]
        proposed=self.fixture.action("spanish-examples","propose",**design)
        return self.fixture.action("spanish-examples","start",proposed,reviewers=["protocol-research"])

    def finish(self,row,completions=5):
        self.fixture.period(self.people,self.project,resolved=completions,returns=4)
        self.f.now=row["end"]
        return self.read(row)

    def read(self,row):
        with store.database(self.f.path) as db:
            return studies.get(db,self.f.now,row["id"])

    def cost(self,row,amount,ref="trial-cost-17",request="trial-17"):
        data=dict(action="observe",id=row["id"],revision=row["revision"],request_id=request,
                  source_ref=ref,cost_micros=amount)
        with store.database(self.f.path,write=True) as db:
            return cloud_learning.decide(db,self.f.now,data)

    def vote(self,row,ref="first-check"):
        return self.fixture.action("protocol-research","review",row,decision="verify",
            reason="Compared the confirmed question outcomes over both weeks.",
            receipt=row["receipt"],evidence_ref=ref)

    def test_receipt_rechecks_votes_deduplicates_and_withdrawal_removes_credit(self):
        row=self.finish(self.begin(100_000))
        self.assertEqual(row["status"],"review")
        self.assertIsNone(row["spend_micros"])
        vote=self.vote(row)
        with self.assertRaises(store.Conflict):
            self.fixture.action("spanish-examples","decide",vote,**learning.LEARN)
        receipt=self.cost(vote,100_000)
        self.assertEqual(receipt["result"]["revision"],vote["revision"]+1)
        self.f.path=self.f.s.swarm.db_path=reopen_workspace(self,self.f.path)
        self.assertEqual(receipt,self.cost(vote,100_000))
        with self.assertRaises(store.Conflict):
            self.cost(vote,99_999)
        new=self.read(row)
        self.assertEqual(new["observed"],row["observed"])
        self.assertEqual(new["community_receipts"],row["community_receipts"])
        self.assertEqual((new["spend_micros"],new["cost_per_success_micros"]),(100_000,20_000))
        self.assertNotEqual(new["receipt"],vote["receipt"])
        self.assertFalse(new["verified"])
        self.assertFalse(new["reviewers"][0]["current"])
        with self.assertRaises(store.Conflict):
            self.vote(new,"TRIAL-COST-17")
        with self.assertRaises(store.Conflict):
            self.cost(new,0,request="duplicate")
        retained=self.fixture.action("spanish-examples","decide",self.vote(new,"new-review"),**learning.LEARN)
        self.assertTrue(retained["shared"])
        self.f.submit(self.control[0],"withdraw")
        withdrawn=self.read(row)
        self.assertEqual(withdrawn["status"],"withdrawn")
        self.assertIsNone(withdrawn["cost_per_success_micros"])
        self.assertFalse(withdrawn["verified"])
        with store.database(self.f.path) as db:
            self.assertFalse(studies.lessons(db,self.f.now))
            self.assertEqual(studies.summary(db,self.f.now)["spend_micros"],100_000)
            self.assertTrue(all(not e["evidence_ref"] for e in studies.history(db,self.f.now,row["id"])))

    def test_cost_only_is_owner_only_and_bound_to_the_current_study(self):
        row=self.begin(100)
        with self.assertRaises(store.Conflict):
            self.cost(row,0)
        other=self.begin(100,"return_7d")
        row=self.finish(row)
        with self.assertRaises(PermissionError):
            self.fixture.action("spanish-examples","observe",row,cost_micros=0,source_ref="claim")
        with self.assertRaises(PermissionError):
            self.fixture.action("owner","observe",row,**learning.SAMPLE)
        for bad in (None,True,1.5,-1,2**53):
            with self.subTest(cost=bad), self.assertRaises(ValueError):
                self.cost(row,bad)
        self.assertEqual(row,self.read(row))
        self.cost(row,100)
        second=self.read(other)
        self.assertIsNone(second["spend_micros"])
        with self.assertRaises(store.Conflict):
            self.cost(second,100,ref="TRIAL-COST-17",request="another")
        self.assertIsNone(self.read(other)["spend_micros"])
        self.f.submit(self.people[0],"withdraw")
        with self.assertRaises(store.Conflict):
            self.cost(second,0,ref="other-cost",request="after-withdrawal")
        self.assertEqual(self.read(other)["status"],"withdrawn")

    def test_one_micro_above_a_zero_budget_stops_instead_of_authorizing_adoption(self):
        row=self.finish(self.begin(0))
        self.cost(row,1)
        stopped=self.read(row)
        self.assertEqual((stopped["status"],stopped["decision"],stopped["spend_micros"]),("stopped","stop",1))
        self.assertEqual(stopped["reason"],"Recorded cost exceeded the experiment budget.")
        self.assertFalse(stopped["verified"])
        self.assertIsNone(stopped["cost_per_success_micros"])
        with store.database(self.f.path) as db:
            self.assertFalse(studies.lessons(db,self.f.now))

    def test_current_review_without_cost_and_competing_final_receipts(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        row=self.finish(self.begin(200))
        with store.database(self.f.path,write=True) as db:
            self.assertEqual(studies.tick(db,self.f.now),1)
            # A fresh native workspace always has its receipt ledger. No
            # confirmed cost is different from an explicitly zero final cost.
            self.assertTrue(db.table_exists("org_study_costs"))
            self.assertEqual(db.execute("SELECT count(*) FROM org_study_costs").fetchone()[0],0)
        current=self.read(row)
        self.assertEqual(current["receipt"],row["receipt"])
        self.assertIsNone(current["spend_micros"])
        self.assertEqual(current["reason"],"Record the final experiment cost to check the budget before independent review.")
        barrier=Barrier(2)
        def record(cost):
            barrier.wait(5)
            try:
                self.cost(row,cost,ref=f"invoice-{cost}",request=f"request-{cost}")
            except store.Conflict:
                return None
            return cost
        with ThreadPoolExecutor(2) as pool:
            results=list(pool.map(record,[100,200]))
        self.assertEqual(results.count(None),1)
        winner=next(cost for cost in results if cost is not None)
        with store.database(self.f.path) as db:
            self.assertEqual(studies.summary(db,self.f.now)["spend_micros"],winner)
            self.assertEqual(db.execute("SELECT count(*) FROM org_study_costs").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_study_samples").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM org_receipts").fetchone()[0],1)

    def test_an_owner_cost_does_not_overrule_a_disputed_review(self):
        row=self.finish(self.begin(10))
        disputed=self.fixture.action("protocol-research","review",row,decision="reject",
            reason="The comparison does not isolate just one change.",
            receipt=row["receipt"],evidence_ref="method-review")
        with self.assertRaises(store.Conflict):
            self.cost(disputed,0,ref="METHOD-REVIEW")
        self.cost(disputed,0)
        latest=self.read(row)
        self.assertTrue(latest["contested"])
        self.assertFalse(latest["verified"])
        with store.database(self.f.path) as db:
            current=studies.get(db,self.f.now,latest["id"],"coordinator")
            self.assertEqual([v["reason"] for v in current["reviewers"] if v["decision"]=="reject"],
                             ["The comparison does not isolate just one change."])
        with self.assertRaises(store.Conflict):
            self.fixture.action("spanish-examples","decide",latest,**learning.LEARN)

    def test_negative_findings_do_not_wait_for_spend_and_cannot_be_adopted(self):
        row=self.finish(self.begin(0),completions=1)
        self.assertFalse(row["meets_threshold"])
        self.assertEqual(row["assigned_reviewers"],["protocol-research"])
        checked=self.vote(row)
        self.assertTrue(checked["verified"])
        with self.assertRaises(store.Conflict):
            self.fixture.action("spanish-examples","decide",checked,**learning.LEARN)
        rejected=self.fixture.action("spanish-examples","decide",checked,decision="reject",
            reason="Confirmed resolutions fell from 2/6 to 1/6.",lesson="Try another label.",share=True)
        self.assertTrue(rejected["shared"])
        self.assertIsNone(rejected["spend_micros"])

    def test_a_free_trial_cannot_convert_a_regression_into_adoption(self):
        row=self.finish(self.begin(0),completions=1)
        self.cost(row,0)
        checked=self.vote(self.read(row))
        self.assertTrue(checked["verified"])
        self.assertFalse(checked["meets_threshold"])
        with self.assertRaises(store.Conflict):
            self.fixture.action("spanish-examples","decide",checked,**learning.LEARN)

    def test_uncapped_trials_cannot_receive_owner_numbers_or_a_synthetic_zero(self):
        row=self.finish(self.begin(None))
        with self.assertRaises(store.Conflict):
            self.cost(row,0)
        retained=self.fixture.action("spanish-examples","decide",self.vote(row),**learning.LEARN)
        self.assertTrue(retained["verified"])
        self.assertIsNone(retained["spend_micros"])

    def test_two_week_historical_goal_joined_before_start_confirmed_free_after_close(self):
        f=self.f
        f.submit(self.people[0],"join",consent=True)
        self.assertIn("question_resolution",self.choices())
        row=self.begin(0)
        self.assertTrue(row["predeclared"])
        self.assertEqual(row["end"]-row["start"],14*store.DAY)
        self.assertIsNone(row["observed"]["missing"])  # consent alone is not a measured result
        f.now+=1
        for index,user in enumerate(self.people):
            if index:
                f.invite(user,self.project)
                f.submit(user,"join",consent=True)
            f.submit(user,"question",body="Where is the guide?")
            member=f.member(user)
            post=member["posts"][0]["id"]
            f.act(f.a,"answer",member,post=post,body="Try the introduction.",approved=True)
            f.submit(user,"resolve" if index<5 else "reopen",post=post)
        for day in (7,14):
            f.now=row["start"]+day*store.DAY
            f.path=f.s.swarm.db_path=reopen_workspace(self,f.path)
            with store.database(f.path) as db:
                current=studies.get(db,f.now,row["id"])
                self.assertEqual(current["status"],"running" if day==7 else "review")
                self.assertIsNone(current["spend_micros"])
                self.assertFalse(studies.lessons(db,f.now))
        self.assertEqual(current["observed"]["denominator"],6)
        self.assertEqual(current["observed"]["numerator"],5)
        self.cost(current,0,ref="guide-final-statement",request="confirmed-free")
        current=self.read(row)
        kept=self.fixture.action("spanish-examples","decide",self.vote(current),**learning.LEARN)
        self.assertEqual((kept["status"],kept["verified"],kept["cost_per_success_micros"]),("kept",True,0))
        with store.database(f.path) as db:
            self.assertEqual(studies.summary(db,f.now)["unknown_costs"],0)
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
        f.now+=1
        f.submit(self.people[0],"withdraw")
        f.path=f.s.swarm.db_path=reopen_workspace(self,f.path)
        with store.database(f.path) as db:
            self.assertFalse(studies.lessons(db,f.now))
            self.assertEqual(studies.get(db,f.now,row["id"])["status"],"withdrawn")
