"""The approved objective determines how many distinct samples each benchmark needs."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import org_compute, org_evidence, org_fleet, org_research, org_reviews, org_rpc_benchmark as rpc
from studio import org_quality, org_sessions, org_store as store
from tests import test_org_quality as q, test_org_trial_approval as approvals
from tests import test_org_trial_objectives as original, test_org_trial_rules as trials


PAIR="Run lookup-v1 twice. Run zksys-rpc-v1 twice."
TARGETS="All runs must meet their targets."
COUNTS={"lookup-v1":2,rpc.NAME:2}
FOUR=dict(original.MEET,minimum_executions=4)


BALANCED=dict(FOUR,benchmark_minimums=COUNTS)


class Counts(TestCase):
    def setUp(self):
        self.c=c=original.Objectives()
        self.addCleanup(c.doCleanups)
        c.setUp()
        self.lab=c.lab

    def samples(self,db):
        self.c.lookup(db)  # 1 and 3 are distinct. 2 reuses 1.
        now=q.NOW+8
        who=store.member(db,q.AUTHOR)
        def offer():
            context,schema=self.lab.fixture.offer(db,q.AUTHOR)
            org_compute.attach(db,who,now,context,schema)
            org_sessions.attach(db,who,now,context,schema)
            return context
        org_fleet.sample(db,"fixture",1,"Offline CPU",now,{},offer=True)
        heights=[r["expected_height"] for r in rpc.fixture(42)["cases"]]
        output=[42,rpc.GENESIS,3,12,0,1]+[-1 if h is None else h for h in heights]
        for i in range(4,7):
            pick=dict(action="cpu",job=0,purpose="Check reader",program=rpc.NAME,seed=42,
                      inputs=[rpc.GENESIS],fresh=True)
            self.assertEqual(org_compute.stage(db,who,i,now,offer(),pick),i)
            self.assertEqual(org_compute.exchange(db,now,"cpu","cpu",{})["job"],i)
            org_compute.exchange(db,now+1,"cpu","cpu",dict(job=i,output=store.compact(output)))
        return offer()

    def finish(self,db,job):
        with patch.object(approvals,"SENTENCE","Replication recorded positive results for both benchmarks."):
            return self.c.f.finish(db,job)

    def exercise(self,rule):
        with self.lab.write() as db:
            task=(self.c.f.task(db,rule,brief=PAIR,criterion=TARGETS) if rule
                  else self.c.f.f.owner(db,PAIR,TARGETS))
            context=self.samples(db)
            for ids in ([],[1,3],[1,4],[1,2,4,5],[1,4,5,6]):
                with self.subTest(ids=ids), self.assertRaises(store.Conflict):
                    self.lab.trial_task(db,context,ids,**task)
            self.assertEqual(org_sessions.reserved(db,q.NOW+10),0)
            scope=context["research_assignment"]
            self.assertEqual(scope["benchmark_minimums"],COUNTS)
            self.assertEqual(scope["trial_rule"]["minimum_executions"],4)
            job=self.lab.trial_task(db,context,[2,3,4,5],**task)
            session=db.execute("SELECT * FROM org_sessions WHERE id=?",(job,)).fetchone()
            plan=org_quality.assignment(db,session)
            for name in COUNTS:
                self.assertIn(name+" × 2",plan["brief"])
                self.assertIn(name+" × 2",str(plan["outcome"]))
            vote=self.finish(db,job)
            item,=self.lab.fixture.offer(db,self.lab.boss)[0]["quality_inbox"]
            self.assertEqual(item["research_scope"]["benchmark_minimums"],COUNTS)
            self.assertTrue(org_evidence.satisfied(item))
            one,_,third,fourth=item["compute_trials"]
            other=org_compute.evidence(db,6)
            self.assertFalse(org_evidence.satisfied(dict(item,compute_trials=[one,third,fourth,other])))
            self.assertEqual(self.lab.fixture.review(db,vote),"met")
        store.init(self.lab.db,q.NOW+30)
        with store.database(self.lab.db) as db:
            self.assertEqual(self.c.f.f.standing(db),(1,0,70000,1,70000))

    def test_explicit_total_cannot_replace_a_missing_sample(self):
        self.exercise(BALANCED)

    def test_an_insufficient_selection_reports_the_required_number_of_runs(self):
        for n in (2, 3, 4):
            with self.subTest(count=n), self.assertRaisesRegex(org_evidence.TrialRuleError,
                                                               f"at least {2*n} distinct runs"):
                org_research._requirement("Compare", PAIR, TARGETS, dict(
                    FOUR, minimum_executions=2*n-1, benchmark_minimums=dict.fromkeys(COUNTS, n)))

    def test_each_possible_split_and_total_is_independent_of_layout(self):
        from itertools import product
        names=list(COUNTS)
        for a,b in product(range(1,9),repeat=2):
            counts=dict(zip(names,(a,b)))
            for total in range(1,9):
                rule=dict(FOUR,minimum_executions=total,benchmark_minimums=counts)
                if a+b>total:
                    with self.assertRaises(org_evidence.RunMinimumError) as caught:
                        org_research._requirement("Compare",PAIR,TARGETS,rule)
                    self.assertEqual(caught.exception.field,
                                     "benchmark_minimums" if a+b>8 else "minimum_executions")
                    continue
                for text in (PAIR, "Compare results.", "“\n"+"\n".join(reversed(names))+"\n”"):
                    with self.subTest(counts=counts,total=total,brief=text):
                        self.assertEqual(org_research._requirement("Compare",text,TARGETS,rule),rule)
                # Compare all possible completed sets with the approved counts, including extra runs.
                for n in range(1,9):
                    for first in range(n+1):
                        runs=[]
                        for i in range(n):
                            key=names[i>=first]
                            metric,unit=org_compute.MEASUREMENTS[key]
                            runs.append(dict(benchmark=key,metric=metric,unit=unit,
                                             execution_id=i+1,outcome="positive"))
                        self.assertEqual(org_evidence.proves(rule,runs),
                                         n>=total and first>=a and n-first>=b)

    def test_quoting_a_measurement_is_not_a_compute_grant(self):
        table="The authors reported:\n“\nlookup-v1: 1 run\nzksys-rpc-v1: 3 runs.\n”"
        for brief in (table, table.replace("\n", " "), PAIR):
            for criterion in ("Reproduce those counts locally.", "Cite these results.", TARGETS):
                with self.subTest(brief=brief,criterion=criterion):
                    with self.assertRaises(org_evidence.TrialRuleError):
                        org_research._requirement("Compare",brief,criterion)
                    self.assertEqual(org_research._requirement("Compare",brief,criterion,None),{})
                    for counts in ({}, COUNTS, {"lookup-v1":1,rpc.NAME:3}):
                        declared=dict(FOUR,benchmark_minimums=counts)
                        self.assertEqual(org_research._requirement("Compare",brief,criterion,declared),declared)

    def test_older_unallocated_assignment_requires_confirmation_before_launch(self):
        with self.lab.write() as db:
            self.c.f.task(db,BALANCED,brief=PAIR,criterion=TARGETS)
            db.execute("UPDATE org_research_versions SET trial_rule=?",(store.compact(FOUR),))
            self.assertIn("trial_rule_error",org_research.board(db)[0])
            self.assertNotIn("research_assignment",self.samples(db))
            with self.assertRaises(org_evidence.TrialRuleError):
                approvals.amend(db,1,brief=PAIR+" Cite the receipt.",criterion=TARGETS)
            revision=approvals.amend(db,1,brief=PAIR,criterion=TARGETS,trial_rule=BALANCED)
            self.assertEqual(revision["scope_revision"],2)
            self.assertEqual(org_research.board(db)[0]["benchmark_minimums"],COUNTS)

    def test_unchanged_criterion_preserves_both_names_and_counts_on_revision(self):
        with self.lab.write() as db:
            self.c.f.task(db,dict(FOUR,benchmark_minimums={"lookup-v1":1,rpc.NAME:3}),
                          brief="Run lookup-v1 once and zksys-rpc-v1 three times.",criterion=TARGETS)
            with self.assertRaises(org_evidence.TrialRuleError):
                approvals.amend(db,1,brief=PAIR,criterion=TARGETS,trial_rule=BALANCED)
            rule=dict(FOUR,minimum_executions=6,benchmark_minimums=dict.fromkeys(COUNTS,3))
            self.assertEqual(approvals.amend(db,1,brief=PAIR,criterion=TARGETS,trial_rule=rule)["scope_revision"],2)
            self.assertEqual(org_research.board(db)[0]["benchmark_minimums"],dict.fromkeys(COUNTS,3))

    def test_a_local_quantity_is_not_the_aggregate_for_a_later_split(self):
        for named in (f"at least three trials of {rpc.NAME}", f"{rpc.NAME} × 3",
                      f"three {rpc.NAME} runs", f"{rpc.NAME} three times"):
            for join in (", then ", ". "):
                for instruction in ("split the runs evenly", "divide all four equally", "split evenly"):
                    with self.subTest(named=named,join=join,instruction=instruction):
                        brief=f"Run {named} and include lookup-v1{join}{instruction}."
                        with self.assertRaises(org_evidence.TrialRuleError):
                            org_research._requirement("Compare",brief,TARGETS,FOUR)

    def test_reopen_preserves_approved_counts_before_any_worker_reservation(self):
        brief="Run lookup-v1 and zksys-rpc-v1. Split equally between both benchmarks."
        with self.lab.write() as db:
            task=self.c.f.task(db,BALANCED,brief=brief,criterion=TARGETS)
            saved,=db.execute("SELECT trial_rule FROM org_research_versions").fetchone()
            self.assertEqual(json.loads(saved),dict(FOUR,benchmark_minimums=COUNTS))
        store.init(self.lab.db,q.NOW+1)
        with self.lab.write() as db:
            with patch.object(org_evidence,"benchmark_minimums",side_effect=AssertionError("Reinterpreted text")):
                scope=org_research.board(db)[0]
                self.assertEqual(scope["benchmark_minimums"],COUNTS)
                self.assertEqual(scope["trial_rule"],FOUR)
            context=self.samples(db)
            with self.assertRaises(store.Conflict):
                self.lab.trial_task(db,context,[1,4,5,6],**task)
            self.assertEqual(org_sessions.reserved(db,q.NOW+10),0)
            self.assertTrue(self.lab.trial_task(db,context,[1,3,4,5],**task))

    def test_title_requires_receipts_even_if_the_worker_retitles_the_task(self):
        with self.lab.write() as db:
            grant=approvals.decide(db,trial_rule=dict(trials.OBSERVE,benchmark_minimums={"lookup-v1":2}),
                                   title=original.LOOKUP,brief="Document the setup.",criterion="Report the results.")
            task=dict(kind="research",title="A new title",scope_id=grant["scope_id"],scope_revision=1,
                      brief="Document the setup.",verify="Report the results.",helpers=0,
                      targets=[dict(subject="Replication",test="Was the setup documented?",accept="either")])
            context=self.lab.fixture.offer(db,q.AUTHOR)[0]
            with self.assertRaises(store.Conflict):
                self.lab.trial_task(db,context,[],**task)
            self.assertEqual(org_sessions.reserved(db,q.NOW+10),0)
            self.assertEqual(context["research_assignment"]["trial_rule"],trials.OBSERVE)
            self.assertTrue(self.lab.trial_task(db,self.c.lookup(db),[1,3],**task))

    def test_old_disjoint_award_keeps_the_vote_and_spend_but_loses_standing(self):
        with self.lab.write() as db,patch.object(org_evidence,"_matching_fixtures",return_value=True):
            task=self.c.f.task(db,BALANCED,brief=PAIR,criterion=TARGETS)
            job=self.lab.trial_task(db,self.samples(db),[1,4,5,6],**task)
            self.assertEqual(self.lab.fixture.review(db,self.finish(db,job)),"met")
            self.assertTrue(org_reviews._advance(db,store.member(db,q.AUTHOR),self.lab.boss,q.NOW+20,
                                                org_reviews._proof(db,q.AUTHOR),"Historical vote."))
            self.assertEqual(self.c.f.f.standing(db),(1,1,70000,1,70000))
            db.execute("DROP TRIGGER IF EXISTS org_freeze_trial_objective")
            audit="""SELECT q.status,q.reviewed,q.checks,p.trial_rule,p.credit,s.spent FROM org_sessions s
                     JOIN org_task_provenance p ON p.job=s.id JOIN org_quality q ON q.job=s.id"""
            original_vote=db.execute(audit).fetchall()
        for phase in ("read-only","upgrade","restart"):
            if phase!="read-only":
                store.init(self.lab.db,q.NOW+31)
            with self.subTest(phase=phase),store.database(self.lab.db) as db:
                db.execute("PRAGMA query_only=ON")
                self.assertEqual(db.execute(audit).fetchall(),original_vote)
                self.assertEqual(self.c.f.f.standing(db),(0,0,70000,0,None))
                self.assertTrue(org_reviews._evidence(db,q.AUTHOR)["reassessment"])

    def test_lowering_one_subject_needs_an_explicit_amendment(self):
        with self.lab.write() as db:
            self.c.f.task(db,BALANCED,brief=PAIR,criterion=TARGETS)
            changed="Run lookup-v1 once and zksys-rpc-v1 three times."
            with self.assertRaises(org_evidence.TrialRuleError):
                approvals.amend(db,1,trial_rule=dict(FOUR,benchmark_minimums={"lookup-v1":1,rpc.NAME:3}),
                            brief=changed,criterion=TARGETS)
            approvals.amend(db,1,trial_rule=dict(FOUR,benchmark_minimums={"lookup-v1":1,rpc.NAME:3}),
                            brief=changed,criterion="Each run must meet its target.")
            self.assertEqual(org_research.board(db)[0]["benchmark_minimums"],{"lookup-v1":1,rpc.NAME:3})

    def test_unlabelled_mixed_units_need_separate_comparisons(self):
        with self.lab.write() as db:
            context=self.samples(db)
            for rule in (original.LIMIT,trials.EQUAL,trials.OBSERVE,original.MEET):
                choice=dict(kind="research",brief="Use two runs.",verify="Report the result.",
                            evidence_jobs=[1,4],**rule)
                current=dict(context,research_assignment=dict(trial_rule=rule))
                with self.subTest(rule=rule):
                    if rule in (original.LIMIT,trials.EQUAL):
                        with self.assertRaises(store.Conflict):
                            org_evidence.prepare(db,current,choice)
                    else:
                        self.assertTrue(org_evidence.prepare(db,current,choice))

    def test_split_requirement_cannot_be_fulfilled_by_an_extra_rpc_run(self):
        with self.lab.write() as db:
            task=self.c.f.task(db,BALANCED,brief="Run lookup-v1 and zksys-rpc-v1.",
                               criterion="Two executions of each benchmark. "+TARGETS)
            context=self.samples(db)
            with self.assertRaises(store.Conflict):
                self.lab.trial_task(db,context,[1,4,5,6],**task)
            self.assertEqual(org_sessions.reserved(db,q.NOW+10),0)
            job=self.lab.trial_task(db,context,[1,3,4,5],**task)
            self.assertEqual(self.lab.fixture.review(db,self.finish(db,job)),"met")
        store.init(self.lab.db,q.NOW+30)
        with store.database(self.lab.db) as db:
            self.assertEqual(self.c.f.f.standing(db),(1,0,70000,1,70000))

    def test_unspecified_distribution_needs_clarification_despite_an_approved_total(self):
        for count in ("several per benchmark","a few each","2.5 each","two or three each"):
            with self.subTest(count=count),self.assertRaises(org_evidence.TrialRuleError):
                org_research._requirement("Compare","Run lookup-v1 and zksys-rpc-v1.",
                                         f"Four runs total. Require {count}. "+TARGETS,FOUR)

    def test_short_split_is_enforced_before_reservation_and_after_restart(self):
        with self.lab.write() as db:
            task=self.c.f.task(db,BALANCED,brief="Run lookup-v1 and zksys-rpc-v1.",
                               criterion="Four runs in total, two each. "+TARGETS)
            context=self.samples(db)
            with self.assertRaises(store.Conflict):
                self.lab.trial_task(db,context,[1,4,5,6],**task)
            self.assertEqual(org_sessions.reserved(db,q.NOW+10),0)
            job=self.lab.trial_task(db,context,[1,3,4,5],**task)
            self.assertEqual(self.lab.fixture.review(db,self.finish(db,job)),"met")
        for delta in (30,31):
            store.init(self.lab.db,q.NOW+delta)
            with store.database(self.lab.db) as db:
                self.assertEqual(self.c.f.f.standing(db),(1,0,70000,1,70000))

    NAMES="lookup-v1 and zksys-rpc-v1"
    SOURCE=f"Read the authors’ published report on {NAMES}."
    LOCAL="Reproduce two runs per benchmark locally."
