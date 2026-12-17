"""Opt-in two-week comparisons. Synthetic participants, a fake clock and no service calls."""
from unittest import TestCase

from studio import cloud_learning, model, org_experiments as experiments, org_learning as studies
from studio import org_store as store
from tests import test_org_experiments as agents, test_org_learning as learning


class CohortTiming(TestCase):
    def setUp(self):
        self.fixture=learning.Onboarding()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.f=f=self.fixture.f
        self.control,self.people=f.viewers[:6],f.viewers[6:]
        self.baseline=previous=f.invite(self.control[0])
        self.fixture.period(self.control,previous,completions=2,resolved=3,returns=1)
        f.now+=7*store.DAY
        self.project=f.invite(self.people[0],baseline=previous)
        with store.database(f.path,write=True) as db:
            experiments.install(db)
            db.execute("UPDATE org_control SET enabled=1")

    def choices(self):
        with store.database(self.f.path) as db:
            return {m for p in experiments._subjects(db,self.f.now)
                    if p["subject"]==self.project for m in p["metrics"]}

    def test_discovery_limit_counts_eligible_cohorts_only(self):
        f=self.f
        actor="community-spanish"
        with store.database(f.path) as db:
            earlier=agents.packet(db,f.now,actor)[0]
        for person in self.control:
            f.now+=1
            f.invite(person,baseline=self.baseline)
            f.submit(person,"join",consent=True)
            f.submit(person,"attempt")
            f.submit(person,"question",body="Which network should I choose?")
        store.init(f.path,f.now)
        with store.database(f.path,write=True) as db:
            for member in (actor,"coordinator"):
                info=agents.packet(db,f.now,member)[0]["experiments"]
                self.assertEqual([p["subject"] for p in info["cohorts"]],[self.project])
            design=dict(agents.DESIGN,source="community",subject=self.project)
            for key in ("baseline","baseline_ref","direction"):
                del design[key]
            result=experiments.apply(db,store.member(db,actor),f.now,earlier,dict(study=design))
            self.assertIn("recorded",result)
        newest=[]
        for person in self.control:
            f.now+=1
            newest.append(f.invite(person,baseline=self.baseline))
        with store.database(f.path) as db:
            self.assertEqual([p["subject"] for p in experiments._subjects(db,f.now)],newest[::-1])
            named=experiments._subjects(db,f.now,self.project)
            self.assertEqual([p["subject"] for p in named],[self.project,*newest[:0:-1]])

    def test_consent_is_not_an_attempt_but_a_pending_attempt_closes_registration(self):
        f=self.f
        self.assertEqual(self.choices(),set(studies.METRICS))
        f.submit(self.people[0],"join",consent=True)
        self.assertEqual(self.choices(),set(studies.METRICS))
        # A first action in the very same second already counts, even without an outcome.
        f.submit(self.people[0],"attempt")
        self.assertEqual(self.choices(),{"question_resolution","repeat_questions"})
        for metric in ("onboarding_completion","return_7d"):
            self.assertFalse(self.fixture.begin(self.project,metric)["predeclared"])
        f.submit(self.people[0],"outcome",step="network")
        self.assertEqual(self.choices(),{"question_resolution","repeat_questions"})

    def test_one_pending_question_counts_before_feedback_but_is_not_an_onboarding_attempt(self):
        f=self.f
        f.submit(self.people[0],"join",consent=True)
        f.submit(self.people[0],"question",body="Which network should I choose?")
        self.assertEqual(self.choices(),{"onboarding_completion"})
        for metric in ("question_resolution","repeat_questions"):
            self.assertFalse(self.fixture.begin(self.project,metric)["predeclared"])
        row=self.fixture.begin(self.project)
        self.assertTrue(row["predeclared"])
        f.now=row["end"]
        with store.database(f.path) as db:
            final=studies.get(db,f.now,row["id"])
            self.assertEqual(final["status"],"inconclusive")
            self.assertEqual((final["observed"]["missing"],final["observed"]["denominator"]),(1,0))

    def test_start_offer_survives_join_only_and_expires_on_first_attempt(self):
        f=self.f
        leader="spanish-examples"
        design=dict(agents.DESIGN,source="community",subject=self.project)
        for field in ("baseline","baseline_ref","direction"):
            del design[field]
        with store.database(f.path,write=True) as db:
            ctx,schema,_=agents.packet(db,f.now,leader)
            self.assertTrue(model._matches({"study":design},schema))
            self.assertIn("recorded",experiments.apply(db,store.member(db,leader),f.now,ctx,{"study":design}))
            ctx=agents.packet(db,f.now,leader)[0]
            start=dict(action="start",reviewers=ctx["experiments"]["task"]["candidates"][:1])
        f.submit(self.people[0],"join",consent=True)
        with store.database(f.path) as db:
            self.assertTrue(experiments.current(db,f.now,ctx))
            self.assertEqual(experiments.due(db,f.now),{leader})
        f.submit(self.people[0],"attempt")
        with store.database(f.path,write=True) as db:
            self.assertFalse(experiments.current(db,f.now,ctx))
            self.assertFalse(experiments.due(db,f.now))
            self.assertIn("held",experiments.apply(db,store.member(db,leader),f.now,ctx,{"study":start}))
            self.assertIsNone(studies.get(db,f.now,1)["started"])

    def test_pending_attempt_between_offer_and_proposal_holds_exactly_that_measure(self):
        f=self.f
        actor="spanish-examples"
        design=dict(agents.DESIGN,source="community",subject=self.project)
        for field in ("baseline","baseline_ref","direction"):
            del design[field]
        with store.database(f.path) as db:
            packet,schema,_=agents.packet(db,f.now,actor)
            self.assertTrue(model._matches({"study":design},schema))
        f.submit(self.people[0],"join",consent=True)
        f.submit(self.people[0],"attempt")
        with store.database(f.path,write=True) as db:
            self.assertIn("held",experiments.apply(db,store.member(db,actor),f.now,packet,{"study":design}))
            self.assertFalse(studies.view(db,f.now))
        self.assertEqual(self.choices(),{"question_resolution","repeat_questions"})
        f.submit(self.people[0],"withdraw")
        self.assertFalse(self.choices())

    def begin(self,budget=0,metric="onboarding_completion"):
        design=dict(agents.DESIGN,source="community",subject=self.project,budget_micros=budget,metric=metric)
        for field in ("action","baseline","baseline_ref","direction"):
            del design[field]
        proposed=self.fixture.action("spanish-examples","propose",**design)
        return self.fixture.action("spanish-examples","start",proposed,reviewers=["protocol-research"])

    def finish(self,row,completions=5):
        self.fixture.period(self.people,self.project,completions=completions,resolved=5,returns=4)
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
            reason="Compared the reported stops and completions over both weeks.",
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
        store.init(self.f.path,self.f.now)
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
        self.assertFalse(stopped["verified"])
        self.assertIsNone(stopped["cost_per_success_micros"])
        with store.database(self.f.path) as db:
            self.assertFalse(experiments.due(db,self.f.now))
            self.assertFalse(studies.lessons(db,self.f.now))

    def test_old_review_without_cost_table_and_competing_final_receipts(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        row=self.finish(self.begin(200))
        with store.database(self.f.path,write=True) as db:
            self.assertEqual(studies.tick(db,self.f.now),1)
            # Match the previous installed schema in this disposable workspace.
            db.execute("DROP TABLE org_study_costs")
        self.assertEqual(self.read(row)["receipt"],row["receipt"])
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
            self.assertEqual(experiments.due(db,self.f.now),{"coordinator"})
            context=agents.packet(db,self.f.now,"coordinator")[0]
            self.assertEqual(context["experiments"]["task"]["dissent"],
                             ["The comparison does not isolate just one change."])
        with self.assertRaises(store.Conflict):
            self.fixture.action("spanish-examples","decide",latest,**learning.LEARN)

    def test_negative_findings_do_not_wait_for_spend_and_cannot_be_adopted(self):
        row=self.finish(self.begin(0),completions=1)
        self.assertFalse(row["meets_threshold"])
        with store.database(self.f.path) as db:
            self.assertEqual(experiments.due(db,self.f.now),{"protocol-research"})
        checked=self.vote(row)
        self.assertTrue(checked["verified"])
        with self.assertRaises(store.Conflict):
            self.fixture.action("spanish-examples","decide",checked,**learning.LEARN)
        rejected=self.fixture.action("spanish-examples","decide",checked,decision="reject",
            reason="Completion reports fell from 2/6 to 1/6.",lesson="Try another label.",share=True)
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


class HostedBudget(TestCase):
    def test_two_week_developer_goal_across_restarts_joined_before_start_confirmed_free_after_close(self):
        # Real hosted worker routing and schema checks, synthetic provider and clock.
        host=agents.HostedStudy()
        self.addCleanup(host.doCleanups)
        host.setUp()
        f=host.f
        control,people=f.viewers[:6],f.viewers[6:]
        previous=f.invite(control[0])
        host.outcomes(control,previous,2)
        f.now=host.start_day=agents.NOW+14*store.DAY
        project=f.invite(people[0],baseline=previous)
        f.submit(people[0],"join",consent=True)

        def choose(actor,info):
            task=info.get("task")
            if not task:
                if actor!="spanish-examples" or not info.get("cohorts") or host.moves:
                    return "none"
                self.assertIn("onboarding_completion",info["cohorts"][0]["metrics"])
                design=dict(agents.DESIGN,source="community",subject=project,budget_micros=0)
                for field in ("baseline","baseline_ref","direction"):
                    del design[field]
                return design
            if task["step"]=="start":
                return dict(action="start",reviewers=task["candidates"][:1])
            self.assertEqual(task["cost_source"],"owner")
            self.assertEqual(task["spend_micros"],0)
            self.assertEqual(task["observed"]["attempts"],6)
            self.assertEqual(task["observed"]["first_stops"]["network"],1)
            if task["step"]=="review":
                return agents.GOOD
            self.assertEqual(task["step"],"decide")
            return agents.ADOPT

        host.pick=choose
        host.run_turns(0,50)
        self.assertEqual([m[1] for m in host.moves],["propose","start"])
        with store.database(f.path) as db:
            row=studies.get(db,host.now,1)
            self.assertTrue(row["predeclared"])
            self.assertEqual((row["start"],row["end"]),(host.start_day,host.start_day+14*store.DAY))
            self.assertEqual(row["observed"]["missing"],1)
        f.now=host.now+1
        for index,user in enumerate(people):
            if index:
                f.invite(user,project)
                f.submit(user,"join",consent=True)
            f.submit(user,"attempt")
            f.submit(user,"outcome",step="completed" if index<5 else "network")
        for day in (7,14):
            host.now=host.start_day+day*store.DAY
            host.restart()
            host.run_turns(day,8)
            with store.database(f.path) as db:
                self.assertFalse(experiments.due(db,host.now))
                self.assertFalse(studies.lessons(db,host.now))
                row=studies.get(db,host.now,1)
                self.assertEqual(row["status"],"running" if day==7 else "review")
                self.assertIsNone(row["spend_micros"])
                if day==14:
                    ctx=agents.packet(db,host.now,"coordinator",messages=[{"body":"How is study #1?"}])[0]
                    self.assertEqual(ctx["experiments"]["requested"]["waiting_for"],"owner_final_cost")
        self.assertEqual([m[1] for m in host.moves],["propose","start"])
        with store.database(f.path,write=True) as db:
            cloud_learning.decide(db,host.now,dict(action="observe",id=1,revision=row["revision"],
                source_ref="guide-final-statement",cost_micros=0,request_id="confirmed-free"))
            self.assertEqual(experiments.due(db,host.now),set(row["assigned_reviewers"]))
        host.restart()
        host.run_turns(15,20)
        self.assertEqual([m[1] for m in host.moves],["propose","start","review","decide"])
        self.assertNotIn("guide-final-statement",str(host.snapshots))
        with store.database(f.path) as db:
            kept=studies.get(db,host.now,1)
            self.assertEqual((kept["status"],kept["verified"],kept["cost_per_success_micros"]),("kept",True,0))
            self.assertEqual(studies.summary(db,host.now)["unknown_costs"],0)
            self.assertEqual(len(studies.lessons(db,host.now)),1)
        f.now=host.now+1
        f.submit(people[0],"withdraw")
        host.restart()
        with store.database(f.path) as db:
            self.assertFalse(studies.lessons(db,f.now))
            self.assertEqual(studies.get(db,f.now,1)["status"],"withdrawn")
