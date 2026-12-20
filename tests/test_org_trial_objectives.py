"""A measurement proves the named objective, not merely a matching number."""
from unittest import TestCase
from unittest.mock import patch

from studio import org_compute, org_evidence, org_fleet, org_research, org_reviews, org_rpc_benchmark as rpc
from studio import org_sessions, org_store as store
from tests import test_org_quality as q, test_org_trial_approval as approvals, test_org_trial_rules as trials


MEET=dict(trials.OBSERVE,trial_check="meet_target")
LIMIT=dict(approvals.TARGET,comparator="gt",target=0.5)
REPEAT="Use two distinct executions with matching outputs."
BOUND="Each output must be above 0.5."
LOOKUP="Run lookup-v1 twice in the Studio compute pool."
RPC="Run zksys-rpc-v1 twice in the Studio compute pool."
CRITERION="Both runs must meet their targets. Cite the documentation."


class Objectives(TestCase):
    def setUp(self):
        self.f=f=approvals.Approved()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.lab=f.lab

    def lookup(self,db):
        db.execute("UPDATE org_control SET enabled=1")
        for i,actor in enumerate(("engineering","marketing","marketing"),1):
            now=q.NOW+2*i
            org_fleet.sample(db,"fixture",1,"Offline CPU",now,{},offer=True)
            who=store.member(db,actor)
            context={}
            org_compute.attach(db,who,now,context,dict(properties={},required=[]))
            request=dict(action="cpu",job=0,purpose="Measure speed",program="lookup-v1",
                         seed=42,inputs=[2],fresh=i==3)
            job=org_compute.stage(db,who,i,now,context,request)
            if i==2:
                continue
            self.assertEqual(org_compute.exchange(db,now,actor,"cpu",{})["job"],job)
            output=[42,4096,256,7660639,7660639,3,12,0,1]+[4,2]*5
            org_compute.exchange(db,now+1,actor,"cpu",dict(job=job,output=store.compact(output)))
        context,schema=self.lab.fixture.offer(db,q.AUTHOR)
        who=store.member(db,q.AUTHOR)
        org_compute.attach(db,who,now+2,context,schema)
        org_sessions.attach(db,who,now+2,context,schema)
        return context

    def test_wrong_benchmark_cannot_reserve_and_scope_stays_open(self):
        with self.lab.write() as db:
            task=self.f.task(db,MEET,brief=RPC,criterion=CRITERION)
            context=self.lookup(db)
            for title in ("Check the receipt","Run lookup-v1"):
                with self.subTest(title=title),self.assertRaises(store.Conflict):
                    self.lab.trial_task(db,context,[1,3],**task,title=title)
            self.assertEqual(org_sessions.reserved(db,q.NOW+12),0)
            self.assertEqual(org_research.board(db)[0]["brief"],RPC)

    def test_retitling_cannot_hide_the_approved_objective(self):
        with self.lab.write() as db:
            task=self.f.task(db,MEET,title="Check zksys-rpc-v1")
            context=self.lookup(db)
            with self.assertRaises(store.Conflict):
                self.lab.trial_task(db,context,[1,3],**task,title="Check the receipt")
            self.assertEqual(org_sessions.reserved(db,q.NOW+12),0)

    def test_each_run_must_have_the_required_identity_metric_and_unit(self):
        with self.lab.write() as db:
            approved=self.f.task(db,MEET,brief=LOOKUP,criterion=CRITERION)
            context=self.lookup(db)
            receipt=org_compute.evidence(db,1)
            task=dict(kind="research",brief=LOOKUP,verify=CRITERION,evidence_jobs=[1,3],**MEET)
            self.assertTrue(org_evidence.prepare(db,context,task))
            labelled=LOOKUP+"\nMetric: lookup speedup\nUnit: "
            self.assertTrue(org_evidence.prepare(db,context,dict(task,brief=labelled+"x")))
            with self.assertRaises(store.Conflict):
                org_evidence.prepare(db,context,dict(task,brief=labelled+"cases"))
            for field,expected,wrong in (("Code SHA-256",receipt["code_sha256"],"a"*64),
                                         ("Metric","lookup speedup","offline zkSYS RPC cases matched"),
                                         ("Unit","x","cases")):
                self.assertTrue(org_evidence.prepare(db,context,dict(task,brief=LOOKUP+f" {field}: {expected}.")))
                with self.subTest(field=field),self.assertRaises(store.Conflict):
                    org_evidence.prepare(db,context,dict(task,brief=LOOKUP+f" {field}: {wrong}."))
            job=self.lab.trial_task(db,context,[1,3],**approved)
            vote=self.f.finish(db,job)
            item,=self.lab.fixture.offer(db,self.lab.boss)[0]["quality_inbox"]
            a,b=item["compute_trials"]
            for change in (dict(benchmark="zksys-rpc-v1"),dict(metric="height"),dict(unit="cases")):
                with self.subTest(change=change):
                    self.assertFalse(org_evidence.satisfied(dict(item,compute_trials=[a,dict(b,**change)])))
            self.assertEqual(self.lab.fixture.review(db,vote),"met")

    def test_extra_trial_cannot_broaden_the_owner_subject(self):
        with self.lab.write() as db:
            task=self.f.task(db,MEET,subjects=["lookup-v1"],criterion=CRITERION)
            task["targets"][0]["subject"]="lookup-v1"
            self.lookup(db)
            who=store.member(db,q.AUTHOR)
            now=q.NOW+8
            org_fleet.sample(db,"fixture",1,"Offline CPU",now,{},offer=True)
            def offer():
                context,schema=self.lab.fixture.offer(db,q.AUTHOR)
                org_compute.attach(db,who,now,context,schema)
                org_sessions.attach(db,who,now,context,schema)
                return context
            pick=dict(action="cpu",job=0,purpose="Check the reader",program=rpc.NAME,seed=42,
                      inputs=[rpc.GENESIS],fresh=True)
            job=org_compute.stage(db,who,4,now,offer(),pick)
            self.assertEqual(org_compute.exchange(db,now,"cpu","cpu",{})["job"],job)
            heights=[r["expected_height"] for r in rpc.fixture(42)["cases"]]
            output=[42,rpc.GENESIS,3,12,0,1]+[-1 if h is None else h for h in heights]
            org_compute.exchange(db,now+1,"cpu","cpu",dict(job=job,output=store.compact(output)))
            self.assertEqual(org_compute.evidence(db,job)["outcome"],"positive")
            context=offer()
            with self.assertRaises(store.Conflict):
                self.lab.trial_task(db,context,[1,3,job],**task,title="Review lookup-v1 and zksys-rpc-v1")
            self.assertEqual(org_sessions.reserved(db,q.NOW+10),0)
            self.assertTrue(self.lab.trial_task(db,context,[1,3],**task))

    def test_compound_and_contradictory_rules_are_held_before_reservation(self):
        with self.lab.write() as db:
            for phrase in (BOUND,"Require values >= 0.5.","Outputs must exceed 0.5.",
                           "Each value must be at least 0.5."):
                for brief,criterion in ((REPEAT,phrase),(phrase,REPEAT)):
                    for rule in (None,trials.EQUAL,LIMIT):
                        with self.subTest(criterion=criterion,rule=rule),self.assertRaises(org_evidence.TrialRuleError):
                            org_research._requirement("Measure",brief,criterion,rule)
            for rule in (trials.OBSERVE,dict(LIMIT,comparator="gte"),dict(LIMIT,target=0.1)):
                with self.subTest(rule=rule),self.assertRaises(org_evidence.TrialRuleError):
                    org_research._requirement("Measure","Use two distinct executions.",BOUND,rule)
            self.assertFalse(org_research.board(db))
            self.assertEqual(org_sessions.reserved(db,q.NOW),0)
            self.f.task(db,LIMIT,brief="Use two distinct executions.",criterion=BOUND)
            self.assertEqual(org_research.board(db)[0]["trial_rule"],LIMIT)

    def test_threshold_in_title_or_criterion_cannot_be_inferred_as_observation(self):
        runs="Use two distinct executions."
        target=dict(LIMIT,target=0.75)
        for bound in ("Results exceeding 0.75","Both outputs must top 0.75","Results must be above 0.75"):
            for title,criterion in ((bound,"Report the results."),("Measure",bound)):
                with self.subTest(title=title,criterion=criterion):
                    for rule in (None,trials.OBSERVE,dict(target,comparator="gte")):
                        with self.assertRaises(org_evidence.TrialRuleError):
                            org_research._requirement(title,runs,criterion,rule)
                    self.assertEqual(org_research._requirement(title,runs,criterion,target),target)
        self.assertEqual(org_research._requirement("Report whether outputs exceed 0.75",
            runs,"Show even negative results.",trials.OBSERVE),trials.OBSERVE)

    def test_observing_a_threshold_does_not_require_meeting_it(self):
        with self.lab.write() as db:
            task=self.f.task(db,trials.OBSERVE,brief="Use at least two distinct executions.",
                             criterion="Report whether each output was above 0.5.")
            context=self.lab.runs(db)
            job=self.lab.trial_task(db,context,[1,3],**task)
            self.assertEqual(self.lab.fixture.review(db,self.f.finish(db,job,"no")),"met")

    def test_yes_no_questions_do_not_erase_separate_requirements(self):
        brief="Use two distinct executions."
        for question in ("Are both outputs above 0.5?", "Did both outputs exceed 0.5?", "• Are both above 0.5?",
                         "Did the results match and exceed 0.5?", "Were both scores at least 0.5?"):
            with self.subTest(question=question):
                self.assertEqual(org_research._requirement("Verify",brief,question+" Accept either answer.",
                    trials.OBSERVE),trials.OBSERVE)
                for rule in (BOUND+" "+question,question+" "+BOUND,question+" Outputs must match."):
                    with self.assertRaises(org_evidence.TrialRuleError):
                        org_research._requirement("Verify",brief,rule,trials.OBSERVE)
        for requirement in ("Both outputs must be above 0.5?", "Is it acceptable only if above 0.5?",
                            "Outputs must\nmatch.","Both outputs must be greater\nthan 0.5.",
                            "Each output must be above\n0.5.","Report whether both match — both must exceed 0.5.",
                            "Are both outputs positive and must both exceed 0.5?"):
            with self.assertRaises(org_evidence.TrialRuleError):
                org_research._requirement("Verify",brief,requirement,trials.OBSERVE)

    def test_an_observation_cannot_hide_the_next_requirement(self):
        for first in ("Report whether both results matched","Identify if the outputs agree",
                      "Report whether both results matched exactly","Report whether the test succeeded",
                      "Report whether both outputs exceeded 0.4"):
            for second in ("Both outputs above 0.5.","Each result >= 0.5.","Values above 0.5.",
                           "Pass condition: Each result >= 0.5.",
                           ">= 0.5.", "Pass condition: ≥ 0.5.", "Pass only\nif >= 0.5."):
                with self.subTest(first=first,second=second),self.assertRaises(org_evidence.TrialRuleError):
                    org_research._requirement("Measure",REPEAT,first+"\n"+second,trials.EQUAL)
        for first in ("Report whether both outputs match","Do both results match?"):
            for sep in ("\n","\r\n","\u2028","; "):
                for bullet in ("- ","• ",""):
                    criterion=bullet+first+sep+bullet+BOUND
                    with self.subTest(criterion=criterion),self.assertRaises(org_evidence.TrialRuleError):
                        org_research._requirement("Measure",REPEAT,criterion,trials.EQUAL)

    def test_wrapping_an_observation_or_a_required_comparison_preserves_its_meaning(self):
        brief="Use two distinct executions."
        self.assertEqual(org_research._requirement("Measure",brief,
            "Are both results greater than or equal\nto\n0.5?",trials.OBSERVE),trials.OBSERVE)
        for sentence in ("Are both outputs above 0.5?", "Did both outputs exceed 0.5?",
                         "Did both outputs exceed 0.5 during replication? Accept either answer.",
                         "Were both values ≥ 0.5 during replication?",
                         "Report whether both output values exceeded 0.5. Accept either answer.",
                         "Report whether each measured output value was above 0.5.",
                         "Report whether both results were >= 0.5.",
                         "Report whether both outputs were no less than 0.5.",
                         "Log results. Did both outputs match and exceed 0.5 in these runs?",
                         "Are both results greater than or equal to 0.5?",
                         "Report whether both outputs are greater than 0.5.", BOUND, "Both outputs must match."):
            words=sentence.split()
            for offset in range(1,len(words)):
                text=" ".join(words[:offset])+"\n"+" ".join(words[offset:])
                with self.subTest(text=text):
                    if "must" in sentence:
                        with self.assertRaises(org_evidence.TrialRuleError):
                            org_research._requirement("Measure",brief,text,trials.OBSERVE)
                    else:
                        self.assertEqual(org_research._requirement("Measure",brief,text+" Accept either answer.",
                            trials.OBSERVE),trials.OBSERVE)
                        with self.assertRaises(org_evidence.TrialRuleError):
                            org_research._requirement("Measure",brief,text+"\n"+BOUND,trials.OBSERVE)

    def test_same_clause_limits_are_independent_and_reporting_is_optional(self):
        for criterion in ("Results must agree and exceed 0.5.","Matching outputs. Minimum value: 0.5.",
                          "Outputs must be equal and above 0.5.","Results must match. Pass only if above 0.5."):
            with self.subTest(criterion=criterion),self.assertRaises(org_evidence.TrialRuleError):
                org_research._requirement("Measure","Use two distinct runs.",criterion)
        for criterion in ("Cite at least 2 references.","Do not require values above 0.5.",
                          "Report whether both outputs exceed 0.5.","Use seed=42."):
            with self.subTest(criterion=criterion):
                self.assertEqual(org_research._requirement("Measure",REPEAT,criterion,trials.EQUAL),trials.EQUAL)

    def test_old_partial_comparison_cannot_pass_a_pending_vote(self):
        with self.lab.write() as db:
            with patch.object(org_evidence,"_check_bounds"):
                task=self.f.f.owner(db,REPEAT,BOUND)
                job=self.lab.trial_task(db,self.lab.runs(db),[1,3],**task)
                vote=self.f.finish(db,job)
        store.init(self.lab.db,q.NOW+15)
        with self.lab.write() as db:
            self.assertEqual(self.lab.fixture.review(db,vote),"pending")
            self.assertEqual(self.f.f.standing(db),(0,0,70000,0,None))

    def test_rewritten_retry_brief_does_not_erase_a_fixture_requirement(self):
        with self.lab.write() as db:
            task=self.f.task(db,MEET,brief=RPC,criterion=CRITERION)
            context=self.lookup(db)
            with patch.object(org_evidence,"_matching_fixtures",return_value=True):
                job=self.lab.trial_task(db,context,[1,3],**task)
            self.f.finish(db,job)
            vote=q.vote(job,outcome="revise",complete=False,evidence=[],route="max",cents=12)
            self.assertEqual(self.lab.fixture.review(db,vote),"revise")
        store.init(self.lab.db,q.NOW+15)
        with self.lab.write() as db:
            context=self.lab.fixture.offer(db,q.AUTHOR)[0]
            task.update(scope_id=0,scope_revision=0,followup=job,effort="max",brief="Recheck the sources.")
            before=org_sessions.reserved(db,q.NOW+16)
            with self.assertRaises(store.Conflict):
                self.lab.trial_task(db,context,[1,3],**task)
            self.assertEqual(org_sessions.reserved(db,q.NOW+16),before)
            self.assertEqual(db.execute("SELECT count(*) FROM org_sessions").fetchone()[0],1)

    def test_prior_wrong_fixture_credit_is_held_without_rewriting_the_expense_or_vote(self):
        with self.lab.write() as db,patch.object(org_evidence,"_matching_fixtures",return_value=True):
            task=self.f.task(db,MEET,brief=RPC,criterion=CRITERION)
            job=self.lab.trial_task(db,self.lookup(db),[1,3],**task)
            self.assertEqual(self.lab.fixture.review(db,self.f.finish(db,job)),"met")
            self.assertTrue(org_reviews._advance(db,store.member(db,q.AUTHOR),self.lab.boss,q.NOW+20,
                                                org_reviews._proof(db,q.AUTHOR),"Previous approval."))
            self.assertEqual(self.f.f.standing(db),(1,1,70000,1,70000))
            db.execute("DROP TRIGGER org_freeze_research_objective")
            audit="""SELECT q.status,q.reason,q.reviewed,q.checks,s.spent,p.credit,p.trial_rule FROM org_sessions s
                     JOIN org_quality q ON s.id=q.job JOIN org_task_provenance p ON p.job=s.id"""
            original=db.execute(audit).fetchall()
        for stage in ("read","upgrade","restart"):
            if stage!="read":
                store.init(self.lab.db,q.NOW+30)
            with self.subTest(stage=stage),store.database(self.lab.db) as db:
                db.execute("PRAGMA query_only=ON")
                self.assertTrue(org_evidence.route_held(db,job))
                self.assertEqual(self.f.f.standing(db),(0,0,70000,0,None))
                self.assertEqual(db.execute(audit).fetchall(),original)
                self.assertTrue(org_reviews._evidence(db,q.AUTHOR)["reassessment"])
