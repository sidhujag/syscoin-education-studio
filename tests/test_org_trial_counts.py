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
        self.exercise(FOUR)

    def test_an_insufficient_selection_reports_the_required_number_of_runs(self):
        for n in (2, 3, 4):
            brief = f"Run {n} trials each of lookup-v1 and zksys-rpc-v1."
            with self.subTest(count=n), self.assertRaisesRegex(org_evidence.TrialRuleError,
                                                              f"at least {2*n} distinct runs"):
                org_research._requirement("Compare", brief, TARGETS, dict(FOUR, minimum_executions=2*n-1))
        with self.assertRaisesRegex(org_evidence.TrialRuleError, "at least 10 distinct runs.*up to 8"):
            org_research._requirement("Compare", "Run ten trials of lookup-v1.", TARGETS)

    def test_named_counts_and_equal_splits_round_trip(self):
        # Includes the exact breakdown copied from the task receipt.
        for brief in ("Run four trials: lookup-v1 twice and zksys-rpc-v1 twice.",
                      "Run four trials, two lookup-v1 and two zksys-rpc-v1.",
                      "Perform four distinct runs, split equally between lookup-v1 and zksys-rpc-v1.",
                      "Run four trials of lookup-v1 and zksys-rpc-v1, split evenly.",
                      "Use four runs split evenly between lookup-v1 and zksys-rpc-v1.",
                      "Run lookup-v1 and zksys-rpc-v1. Four runs total, evenly split.",
                      "Run lookup-v1 and zksys-rpc-v1. Four runs equally divided.",
                      "Run lookup-v1 and zksys-rpc-v1. Split the four runs evenly.",
                      "Evenly split four runs between lookup-v1 and zksys-rpc-v1.",
                      "Divide four distinct trials equally between lookup-v1 and zksys-rpc-v1.",
                      "Use an equal split of four trials between lookup-v1 and zksys-rpc-v1.",
                      "Minimum distinct runs by benchmark\nlookup-v1 × 2, zksys-rpc-v1 × 2"):
            with self.subTest(brief=brief):
                self.assertEqual(org_research._requirement("Compare",brief,TARGETS),FOUR)
                terms=dict(title="Compare",brief=brief,criterion=TARGETS)
                self.assertEqual(org_evidence.benchmark_minimums(terms),COUNTS)
        for brief in ("Run three trials, split equally between lookup-v1 and zksys-rpc-v1.",
                      "Run lookup-v1 × 2.5, zksys-rpc-v1 × 2.",
                      "Run lookup-v1 × 1, lookup-v1 × 2, zksys-rpc-v1 × 2.",
                      "Run lookup-v1 × 0 and zksys-rpc-v1 × 4."):
            with self.subTest(brief=brief),self.assertRaises(org_evidence.TrialRuleError):
                org_research._requirement("Compare",brief,TARGETS)

    def test_distribution_can_refer_to_an_earlier_total_without_repeating_it(self):
        for directive in ("Split the runs evenly.", "Divide these trials equally.", "Split them evenly.",
                          "Distribute all the distinct executions evenly.", "Split the total equally."):
            with self.subTest(directive=directive):
                row=dict(title="Compare",brief="Run lookup-v1 and zksys-rpc-v1. Four runs total.",
                         criterion=directive+" "+TARGETS)
                self.assertEqual(org_research._requirement(**row,rule=FOUR),FOUR)
                self.assertEqual(org_evidence.benchmark_minimums(row),COUNTS)

    def test_distribution_applies_to_the_whole_quantity_in_either_order(self):
        for directive in ("Four runs in total. Split all four evenly.",
                          "Split four runs in total evenly.",
                          "Split four total runs equally.",
                          "Distribute all four between the benchmarks evenly.",
                          "Allocate the four local runs across both benchmarks equally."):
            with self.subTest(directive=directive):
                terms=dict(title="Compare",brief="Run lookup-v1 and zksys-rpc-v1.",criterion=directive+" "+TARGETS)
                self.assertEqual(org_research._requirement(**terms,rule=FOUR),FOUR)
                self.assertEqual(org_evidence.benchmark_minimums(terms,4),COUNTS)
                self.assertEqual(org_research._requirement(**terms),FOUR)

    def test_equal_distribution_cannot_discard_the_last_named_minimum(self):
        for left,right in (("lookup-v1",rpc.NAME),(rpc.NAME,"lookup-v1")):
            for split in ("split evenly","equally distributed","divide the runs evenly"):
                for n in (1,2,3):
                    with self.subTest(left=left,split=split,n=n):
                        brief=f"Run {left} × {n}, {right} × {4-n}, {split}."
                        if n==2:
                            self.assertEqual(org_research._requirement("Compare",brief,TARGETS,FOUR),FOUR)
                        else:
                            with self.assertRaises(org_evidence.TrialRuleError):
                                org_research._requirement("Compare",brief,TARGETS,FOUR)

    def test_only_splitting_executions_changes_the_per_benchmark_floor(self):
        brief=f"Run at least three trials of {rpc.NAME} and include lookup-v1"
        for instruction in ("split the costs equally", "split the writing equally between two reviewers",
                            "divide the project evenly", "share the results equally",
                            "distribute the four tasks evenly", "expenses are evenly split",
                            "the costs of the trials are split equally", "the work for each run is divided equally"):
            with self.subTest(instruction=instruction):
                terms=dict(title="Compare",brief=f"{brief}, then {instruction}.",criterion=TARGETS)
                self.assertEqual(org_research._requirement(**terms,rule=FOUR),FOUR)
                self.assertEqual(org_evidence.benchmark_minimums(terms,4),{"lookup-v1":1,rpc.NAME:3})

    def test_the_distribution_and_the_next_instruction_have_separate_objects(self):
        for instruction,even in (("Split the runs evenly",True),
                                 ("The trials will be split equally between both benchmarks",True),
                                 ("The costs of the trials will be split equally between both teams",False)):
            for end in (" and report the results.",", then report the results.",". Report the results."):
                terms=dict(title="Compare",brief=f"Run lookup-v1 and {rpc.NAME}. Four runs total.",
                           criterion=instruction+end+" "+TARGETS)
                with self.subTest(**terms):
                    self.assertEqual(org_research._requirement(**terms,rule=FOUR),FOUR)
                    self.assertEqual(org_evidence.benchmark_minimums(terms,4),
                                     COUNTS if even else dict.fromkeys(COUNTS,1))

    def test_split_scope_tracks_the_measured_noun_and_its_quantity(self):
        pair=f"lookup-v1 and {rpc.NAME}"
        for text,even in ((f"Run four trials of {pair}. Split the trials evenly.",True),
                          (f"Split four runs evenly between {pair} and record each result.",True),
                          (f"Run two trials of {pair} each and summarize the results.",True),
                          (f"Run {pair}. Four runs total. The trial costs are split equally.",False),
                          (f"Run {pair}. Four runs total. The trials are split equally.",True)):
            with self.subTest(text=text):
                terms=dict(title="Compare",brief=text,criterion=TARGETS)
                self.assertEqual(org_research._requirement(**terms),FOUR)
                self.assertEqual(org_research._requirement(**terms,rule=FOUR),FOUR)
                self.assertEqual(org_evidence.benchmark_minimums(terms,4),
                                 COUNTS if even else dict.fromkeys(COUNTS,1))

    def test_a_balanced_split_preserves_the_minimum_for_each_named_benchmark(self):
        pair=f"lookup-v1 and {rpc.NAME}"
        for subject in ("each of ", "both ", ""):
            for split in (". Split evenly.",", split evenly.",". The trials need to be split evenly."):
                brief=f"Run {subject}{pair} twice{split}"
                with self.subTest(brief=brief):
                    self.assertEqual(org_research._requirement("Compare",brief,TARGETS),FOUR)
                    with self.assertRaises(org_evidence.TrialRuleError):
                        org_research._requirement("Compare",brief,TARGETS,dict(FOUR,minimum_executions=2))

    def test_both_as_a_subject_keeps_its_floor_when_a_split_is_added(self):
        pair=f"Run lookup-v1 and {rpc.NAME}. "
        two=dict(FOUR,minimum_executions=2)
        for subject in ("Both need", "Both benchmarks require", "All benchmarks require", "Every benchmark needs"):
            terms=dict(title="Compare", brief=pair+subject+" two distinct executions.",
                       criterion="Split the trials evenly. "+TARGETS)
            with self.subTest(subject=subject):
                self.assertEqual(org_research._requirement(**terms),FOUR)
                self.assertEqual(org_evidence.benchmark_minimums(terms),COUNTS)
                with self.assertRaises(org_evidence.TrialRuleError):
                    org_research._requirement(**terms,rule=two)
        for count in ("two runs", "both runs"):
            brief=pair+f"Split {count} evenly between both benchmarks."
            self.assertEqual(org_research._requirement("Compare",brief,TARGETS,two),two)

    def test_a_count_for_every_benchmark_differs_from_a_total_divided_across_them(self):
        pair=f"Compare lookup-v1 and {rpc.NAME}. "
        two=dict(FOUR,minimum_executions=2)
        for noun in ("every benchmark","each benchmark","all benchmarks","both benchmarks"):
            for prep in ("for","on","of"):
                with self.subTest(noun=noun,prep=prep):
                    terms=dict(title="Compare",brief=pair+f"Run two trials {prep} {noun}.",
                               criterion="Split the trials evenly. "+TARGETS)
                    self.assertEqual(org_research._requirement(**terms),FOUR)
                    self.assertEqual(org_evidence.benchmark_minimums(terms),COUNTS)
                    with self.assertRaises(org_evidence.TrialRuleError):
                        org_research._requirement(**terms,rule=two)
            brief=pair+f"Split two trials evenly across {noun}."
            self.assertEqual(org_research._requirement("Compare",brief,TARGETS,two),two)

    def test_fronted_per_benchmark_counts_keep_their_scope(self):
        pair=f"Compare lookup-v1 and {rpc.NAME}. "
        for group in ("each benchmark","every benchmark","both benchmarks"):
            for join in (" ", ", ", ": "):
                terms=dict(title="Compare",brief=pair+"For "+group+join+"run two trials.",
                           criterion=TARGETS)
                with self.subTest(terms=terms):
                    self.assertEqual(org_research._requirement(**terms),FOUR)
                    self.assertEqual(org_evidence.benchmark_minimums(terms,4),COUNTS)
        for instruction in ("Record each result", "Check each result", "For each reviewer"):
            brief=pair+instruction+", split four trials evenly."
            self.assertEqual(org_research._requirement("Compare",brief,TARGETS),FOUR)

    def test_bind_the_count_before_a_line_wrap_or_another_mention_of_the_runs(self):
        pair=f"lookup-v1 and {rpc.NAME}"
        two=dict(FOUR,minimum_executions=2)
        for group in ("each benchmark","every benchmark","each of "+pair):
            for step in (" run two trials and report both runs.", "\ntwo trials are required."):
                terms=dict(title="Compare",brief=f"Run {pair}. For {group},"+step,criterion=TARGETS)
                with self.subTest(terms=terms):
                    self.assertEqual(org_research._requirement(**terms),FOUR)
                    self.assertEqual(org_evidence.benchmark_minimums(terms,4),COUNTS)
                    with self.assertRaises(org_evidence.TrialRuleError):
                        org_research._requirement(**terms,rule=two)
        for group in ("both benchmarks","each of the two reviewers"):
            brief=f"Run {pair}. For {group}, split two trials evenly between the benchmarks."
            self.assertEqual(org_research._requirement("Compare",brief,TARGETS),two)

    def test_word_wrapping_does_not_change_an_individual_floor_or_a_shared_total(self):
        pair=f"Run lookup-v1 and {rpc.NAME}. "
        for instruction,n in (("For each benchmark, two independent runs are required.",4),
                              ("For every benchmark two distinct executions are required.",4),
                              ("Split at least four trials evenly across the two benchmarks.",4),
                              ("Distribute exactly 4 trials evenly across both benchmarks.",4),
                              ("Split exactly 4 distinct trials evenly over the two benchmarks.",4),
                              ("For all benchmarks, the two trials are required to be split evenly between them.",2),
                              ("For all benchmarks, the two trials are to be split evenly between them.",2),
                              ("For both benchmarks, the two trials must be split evenly between them.",2),
                              ("For both benchmarks, please split two trials evenly between them.",2),
                              ("Split two trials evenly between both benchmarks, then cite both runs.",2)):
            words=instruction.split()
            for i in range(1,len(words)+1):
                brief=pair+" ".join(words[:i])+"\n"+" ".join(words[i:])
                terms=dict(title="Compare",brief=brief.rstrip(),criterion=TARGETS)
                with self.subTest(terms=terms):
                    self.assertEqual(org_research._requirement(**terms),dict(FOUR,minimum_executions=n))
                    self.assertEqual(org_evidence.benchmark_minimums(terms,n),dict.fromkeys(COUNTS,n//2))

    def test_the_same_obligation_can_distribute_trials_or_costs(self):
        for noun,expected in (("trials",COUNTS),("trial costs",dict.fromkeys(COUNTS,1))):
            terms=dict(title="Compare",brief=f"Run lookup-v1 and {rpc.NAME}. Four trials total.",
                       criterion=f"The {noun} need to be split evenly. "+TARGETS)
            self.assertEqual(org_evidence.benchmark_minimums(terms,4),expected)

    def test_a_local_quantity_is_not_the_aggregate_for_a_later_split(self):
        for named in (f"at least three trials of {rpc.NAME}", f"{rpc.NAME} × 3",
                      f"three {rpc.NAME} runs", f"{rpc.NAME} three times"):
            for join in (", then ", ". "):
                for instruction in ("split the runs evenly", "divide all four equally", "split evenly"):
                    with self.subTest(named=named,join=join,instruction=instruction):
                        brief=f"Run {named} and include lookup-v1{join}{instruction}."
                        with self.assertRaises(org_evidence.TrialRuleError):
                            org_research._requirement("Compare",brief,TARGETS,FOUR)

    def test_equal_split_keeps_each_named_quantity_and_can_infer_the_total(self):
        for brief in ("Run lookup-v1 twice and zksys-rpc-v1 twice, split evenly.",
                      "Run lookup-v1 × 2, zksys-rpc-v1 × 2. Split evenly.",
                      "Run lookup-v1: 2 runs, zksys-rpc-v1: 2 runs, equally distributed.",
                      "Run lookup-v1 and zksys-rpc-v1 for four runs split evenly.",
                      "Run lookup-v1 & zksys-rpc-v1: four runs split evenly."):
            with self.subTest(brief=brief):
                self.assertEqual(org_research._requirement("Compare",brief,TARGETS),FOUR)
        for brief in ("Run lookup-v1 once and zksys-rpc-v1 thrice, split evenly.",
                      "Run lookup-v1: 3 runs, zksys-rpc-v1: 1 run. Distribute equally.",
                      "Run lookup-v1 for one run, zksys-rpc-v1 for three runs, split evenly."):
            with self.subTest(brief=brief),self.assertRaises(org_evidence.TrialRuleError):
                org_research._requirement("Compare",brief,TARGETS,FOUR)

    def test_a_named_row_keeps_its_minimum_before_an_equal_split_instruction(self):
        table="Run the benchmarks:\nlookup-v1: 2 runs\nzksys-rpc-v1: {}\nSplit the runs evenly."
        for form in ("{} runs","{}\nruns","{} distinct\nruns","at least {} runs"):
            with self.subTest(form=form):
                self.assertEqual(org_research._requirement("Compare",table.format(form.format(2)),TARGETS),FOUR)
                with self.assertRaises(org_evidence.TrialRuleError):
                    org_research._requirement("Compare",table.format(form.format(3)),TARGETS,FOUR)

    def test_reopen_preserves_approved_counts_before_any_worker_reservation(self):
        brief="Run lookup-v1 and zksys-rpc-v1. Split equally between both benchmarks."
        with self.lab.write() as db:
            task=self.c.f.task(db,FOUR,brief=brief,criterion=TARGETS)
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

    def test_copied_rows_bind_each_benchmark_only_when_reproduction_is_requested(self):
        for separator in (", ", "\n", "\n- ", "\n\n", ",\n\n"):
            breakdown=f"lookup-v1 × 1{separator}zksys-rpc-v1 × 3."
            with self.subTest(separator=separator):
                direct=dict(title="Compare",brief="Run "+breakdown,criterion=TARGETS)
                published=dict(direct,brief="The authors reported "+breakdown,
                               criterion="Reproduce those counts locally. "+TARGETS)
                expected={"lookup-v1":1,rpc.NAME:3}
                for row in (direct,published):
                    self.assertEqual(org_research._requirement(**row,rule=FOUR),FOUR)
                    self.assertEqual(org_evidence.benchmark_minimums(row,4),expected)
                # A new local instruction takes precedence over a paper.
                override=dict(published,criterion="Reproduce each benchmark twice locally. "+TARGETS)
                self.assertEqual(org_evidence.benchmark_minimums(override,4),COUNTS)

    def test_wraps_within_a_table_do_not_change_an_adoption_or_a_fresh_local_count(self):
        for columns in (("×", "1"), ("x", "1"), (":", "1", "run"), (":", "at", "least", "1", "run"),
                        (":", "1", "benchmark", "run"), (":", "1", "local", "run")):
            for gap in (" ", "\n", "\n\n"):
                first=gap.join(("lookup-v1", *columns))
                for lead in ("The paper lists ", "The paper lists:\n- "):
                    brief=lead+first+"\n\nzksys-rpc-v1 × 3."
                    with self.subTest(brief=brief):
                        self.assertEqual(org_research._requirement("Compare",brief,"Cite these results."),{})
                        for instruction,expected in (("Reproduce those counts locally.",{"lookup-v1":1,rpc.NAME:3}),
                                                     ("Run two trials of each benchmark locally.",COUNTS)):
                            terms=dict(title="Compare",brief=brief,criterion=instruction+" "+TARGETS)
                            self.assertEqual(org_research._requirement(**terms),FOUR)
                            self.assertEqual(org_evidence.benchmark_minimums(terms,4),expected)

    def test_source_hardware_and_new_obligations_are_separate(self):
        for suffix in ("on a local CPU", "run locally", "on a fresh server", "using Studio",
                       "were run locally", "on a local compute node", "run using the local compute pool",
                       "were needed", "were required", "were\nrun on local compute"):
            brief=f"The authors reported:\n- lookup-v1: 1 run\n- zksys-rpc-v1: 3 trials {suffix}."
            with self.subTest(suffix=suffix):
                self.assertEqual(org_research._requirement("Compare",brief,"Cite the results."),{})
                self.assertEqual(org_evidence.benchmark_minimums(dict(title="Compare",brief=brief,
                    criterion="Run two trials of each benchmark locally. "+TARGETS),4),COUNTS)
        for request in ("we require two runs of each benchmark", "two fresh runs of each benchmark are required",
                        "two runs of each benchmark must be completed",
                        "two runs of each benchmark are mandatory", "two trials per benchmark are needed",
                        "our team needs two trials per benchmark", "measure two runs per benchmark",
                        "for each benchmark, run two local trials", "for both benchmarks, require two trials each",
                        "now for each benchmark, run two local trials", "therefore on each benchmark, run two trials"):
            brief="The paper reports one run of lookup-v1 and three runs of zksys-rpc-v1, but "+request
            with self.subTest(request=request):
                row=dict(title="Compare",brief=brief,criterion=TARGETS)
                self.assertEqual(org_research._requirement(**row),FOUR)
                self.assertEqual(org_evidence.benchmark_minimums(row,4),COUNTS)

    def test_the_source_can_describe_its_own_requirements_and_resources(self):
        for action in ("reported that they needed", "noted using local compute for",
                       "reported that they required", "reported that they ran"):
            brief=f"The authors {action} one run of lookup-v1 and three runs of zksys-rpc-v1."
            with self.subTest(action=action):
                self.assertEqual(org_research._requirement("Compare",brief,"Cite these results."),{})
                for directive,expected in (("Reproduce those counts locally.",{"lookup-v1":1,rpc.NAME:3}),
                                           ("Run two trials of each benchmark locally.",COUNTS)):
                    row=dict(title="Compare",brief=brief,criterion=directive+" "+TARGETS)
                    self.assertEqual(org_research._requirement(**row),FOUR)
                    self.assertEqual(org_evidence.benchmark_minimums(row,4),expected)

    def test_past_verbs_can_have_separate_counts_before_a_local_request(self):
        for verb in ("needed","required","used"):
            brief=f"The authors reported they {verb} one run of lookup-v1 and {verb} three runs of zksys-rpc-v1"
            with self.subTest(verb=verb):
                self.assertEqual(org_research._requirement("Compare",brief,"Cite these results."),{})
                for join in (", so for ", ". Now for ", ", but for "):
                    row=dict(title="Compare",brief=brief+join+"each benchmark, run two trials.",criterion=TARGETS)
                    self.assertEqual(org_research._requirement(**row),FOUR)
                    self.assertEqual(org_evidence.benchmark_minimums(row,4),COUNTS)

    def test_shared_objects_after_coordinated_actions(self):
        for past in ("needed to run", "had to perform", "planned to conduct", "used local compute to run"):
            source=f"The authors reported one run of lookup-v1 and {past} three trials of {rpc.NAME}"
            with self.subTest(past=past):
                self.assertEqual(org_research._requirement("Compare",source+".","Cite the results."),{})
                row=dict(title="Compare",brief=source+".",criterion="Reproduce those counts locally. "+TARGETS)
                self.assertEqual(org_evidence.benchmark_minimums(row,4),{"lookup-v1":1,rpc.NAME:3})
            quoted='The authors reported: “We ran one trial of lookup-v1 and '+past+' three trials of '+rpc.NAME+'.”'
            row=dict(title="Compare",brief=quoted,criterion="Reproduce those counts locally. "+TARGETS)
            self.assertEqual(org_evidence.benchmark_minimums(row,4),{"lookup-v1":1,rpc.NAME:3})
            for action in ("run and record", "execute and then verify", "collect, verify, and submit",
                           "schedule and run", "run then record", "run locally and record",
                           "we intend to run and record"):
                with self.subTest(action=action,past=past):
                    brief=source+", so for each benchmark, "+action+" two distinct trials."
                    row=dict(title="Compare",brief=brief,criterion=TARGETS)
                    self.assertEqual(org_research._requirement(**row),FOUR)
                    self.assertEqual(org_evidence.benchmark_minimums(row,4),COUNTS)

    def test_coordination_respects_the_speaker_and_the_complete_group(self):
        for phrase in ("each", "each of the two benchmarks", "both programs", "every benchmark"):
            row=dict(title="Compare",criterion=TARGETS,
                     brief=f"Compare lookup-v1 and {rpc.NAME}. For {phrase}, schedule and run two trials.")
            with self.subTest(phrase=phrase):
                self.assertEqual(org_research._requirement(**row),FOUR)
                self.assertEqual(org_evidence.benchmark_minimums(row,4),COUNTS)
        for speaker in ("we","they","I"):
            brief=f'The authors reported: “We ran one trial of lookup-v1 and {speaker} went on to run three trials of {rpc.NAME}.”'
            with self.subTest(speaker=speaker):
                self.assertEqual(org_research._requirement("Compare",brief,"Cite their findings."),{})
                for ask,counts in (("Reproduce those counts locally.",{"lookup-v1":1,rpc.NAME:3}),
                                   ("Run two trials per program locally.",COUNTS)):
                    row=dict(title="Compare",brief=brief,criterion=ask+" "+TARGETS)
                    self.assertEqual(org_evidence.benchmark_minimums(row,4),counts)

    def test_owner_counts_before_a_quoted_source_need_no_terminal_punctuation(self):
        instruction = "Run two fresh trials of each benchmark locally"
        for source in ("The paper states", "The authors reported", "The study\nlists"):
            for quote in ("lookup-v1: 1 trial\nzksys-rpc-v1: 3 trials",
                          "We ran one trial of lookup-v1.\nWe ran three trials of zksys-rpc-v1."):
                for boundary in ("\n", "\n\n", "\r\n \t\r\n", ".\n"):
                    brief = f"{instruction}{boundary}{source}:\n“\n{quote}\n”"
                    row = dict(title="Compare", brief=brief, criterion=TARGETS)
                    with self.subTest(brief=brief):
                        self.assertEqual(org_research._requirement(**row), FOUR)
                        self.assertEqual(org_evidence.benchmark_minimums(row, 4), COUNTS)

    def test_the_source_closest_to_the_quote_owns_its_counts(self):
        observations = "We ran one trial of lookup-v1.\nWe ran three trials of zksys-rpc-v1."
        for goal in ("Run two trials of each benchmark", "To verify the study, run two trials of each benchmark",
                     "Run lookup-v1 twice and zksys-rpc-v1 twice"):
            for source in ("The paper states", "The paper states:", "The authors reported"):
                for gap in ("\n", "\n\n", ". "):
                    brief = f"{goal}{gap}{source} “{observations}”"
                    row = dict(title="Compare", brief=brief, criterion=TARGETS)
                    with self.subTest(brief=brief):
                        self.assertEqual(org_research._requirement(**row), FOUR)
                        self.assertEqual(org_evidence.benchmark_minimums(row, 4), COUNTS)

    def test_adverbs_and_coordination_do_not_swap_reporter_and_worker(self):
        quoted = "lookup-v1: 2 trials\nzksys-rpc-v1: 2 trials."
        for lead in ("To verify the paper, please ", "To check the study locally please ",
                     "To verify the study ", "Check the published report and ",
                     "For comparison to the paper ", "To independently check the cited paper ",
                     "To verify the original study above please "):
            for action in ("rerun", "re-run", "independently repeat", "locally run",
                           "perform", "schedule and carry out"):
                row = dict(title="Compare",brief=f'{lead}{action} the trials below: “{quoted}”',criterion=TARGETS)
                with self.subTest(brief=row["brief"]):
                    self.assertEqual(org_research._requirement(**row), FOUR)
                    self.assertEqual(org_evidence.benchmark_minimums(row,4), COUNTS)
        source = "lookup-v1: 1 run\nzksys-rpc-v1: 3 runs."
        for action in ("perform", "schedule and perform", "schedule then perform", "plan, run and document"):
            brief = f"The authors describe how they {action} the trials: “{source}”"
            with self.subTest(brief=brief):
                self.assertEqual(org_research._requirement("Compare",brief,"Cite the results."), {})
                for goal,counts in (("Reproduce those counts locally.",{"lookup-v1":1,rpc.NAME:3}),
                                    ("Run two fresh trials of each benchmark locally.",COUNTS)):
                    row = dict(title="Compare",brief=brief,criterion=goal+" "+TARGETS)
                    self.assertEqual(org_research._requirement(**row), FOUR)
                    self.assertEqual(org_evidence.benchmark_minimums(row,4),counts)

    def test_a_second_quoted_table_has_its_own_speaker_and_counts(self):
        reference = "The authors list times and repeat counts: “We ran one trial of lookup-v1. We ran three trials of zksys-rpc-v1.”"
        local = "To check the study, repeat these measurements: “lookup-v1: 3 trials\nzksys-rpc-v1: 2 trials”."
        for prefix in ("", reference+"\n", reference+"\n"+reference+"\n"):
            row = dict(title="Compare",brief=prefix+local,criterion=TARGETS)
            with self.subTest(brief=row["brief"]):
                self.assertEqual(org_research._requirement(**row),dict(FOUR,minimum_executions=5))
                self.assertEqual(org_evidence.benchmark_minimums(row,5),{"lookup-v1":3,rpc.NAME:2})

    def test_a_caption_describes_the_quoted_measurements(self):
        quote = "We ran one trial of lookup-v1. We also ran three trials of zksys-rpc-v1."
        request = "For each benchmark, schedule and run two fresh trials"
        for intro in ("The authors reported their run counts", "The paper gives the record of both runs",
                      "The study lists the run-by-run results", "Published results",
                      "The authors provide their run totals", "The paper lists timings and run counts",
                      "The authors list times and repeat counts", "The study provides run and repeat totals",
                      "The authors record repeat counts", "The authors compare required run totals",
                      "The study lists methods and required repeat totals",
                      "The paper records the run counts for lookup-v1 and zksys-rpc-v1"):
            source = f"{intro}: “{quote}”"
            with self.subTest(intro=intro):
                self.assertEqual(org_research._requirement("Compare", source, "Cite the results."), {})
                for brief, criterion, minima in (
                        (source, "Reproduce those counts locally. "+TARGETS, {"lookup-v1":1, rpc.NAME:3}),
                        (source, request+". "+TARGETS, COUNTS),
                        (source+"\n"+request, TARGETS, COUNTS),
                        (request+"\n"+source, TARGETS, COUNTS)):
                    row = dict(title="Compare", brief=brief, criterion=criterion)
                    self.assertEqual(org_research._requirement(**row), FOUR)
                    self.assertEqual(org_evidence.benchmark_minimums(row, 4), minima)

    def test_a_quoted_benchmark_is_still_a_subject_of_the_local_request(self):
        for lead in ("To verify the study, ", "Check the published report and "):
            for instruction in ("please run", "run", "schedule and run"):
                brief = f'{lead}{instruction} "lookup-v1" and "zksys-rpc-v1" twice each.'
                row = dict(title="Compare", brief=brief, criterion=TARGETS)
                with self.subTest(brief=brief):
                    self.assertEqual(org_research._requirement(**row), FOUR)
                    self.assertEqual(org_evidence.benchmark_minimums(row, 4), COUNTS)

    def test_a_quoted_list_of_names_is_one_object_of_the_request(self):
        for intro in ("To verify the study, ", "To verify the study ", "Check the paper and "):
            for names in ("lookup-v1 and zksys-rpc-v1", "lookup-v1, zksys-rpc-v1",
                          "lookup-v1; zksys-rpc-v1", "lookup-v1\nzksys-rpc-v1"):
                brief = f"{intro}please run two trials each of “{names}”."
                row = dict(title="Compare", brief=brief, criterion=TARGETS)
                with self.subTest(brief=brief):
                    self.assertEqual(org_research._requirement(**row), FOUR)
                    self.assertEqual(org_evidence.benchmark_minimums(row, 4), COUNTS)

    def test_a_quoted_table_can_be_the_object_of_an_instruction(self):
        table = "lookup-v1: 2 trials\nzksys-rpc-v1: 2 trials"
        for lead in ("To check the study, ", "To verify the paper, ", ""):
            for request in ("repeat these measurements", "perform the trials", "perform the following trials locally"):
                brief = f"{lead}{request}: “{table}”."
                row = dict(title="Compare", brief=brief, criterion=TARGETS)
                with self.subTest(brief=brief):
                    self.assertEqual(org_research._requirement(**row), FOUR)
                    self.assertEqual(org_evidence.benchmark_minimums(row, 4), COUNTS)

    def test_a_wrapped_quote_is_one_object_of_a_coordinated_instruction(self):
        table = "lookup-v1: 2 trials\nzksys-rpc-v1: 2 trials"
        for intro in ("To check the paper, ", "To verify the study ", "To check the report ",
                      "For this paper we need to "):
            for instruction in ("please schedule and perform the trials listed below",
                                "please repeat the trials listed here",
                                "please complete these measurements", "run and log the trials below"):
                row = dict(title="Compare", brief=f"{intro}{instruction}: “{table}”.", criterion=TARGETS)
                with self.subTest(row=row):
                    self.assertEqual(org_research._requirement(**row), FOUR)
                    self.assertEqual(org_evidence.benchmark_minimums(row,4), COUNTS)
        for joiner in (";\n", ",\n", " and\n", "\n and ", ", and\n", "\n\n"):
            brief = f"To check the study, run two trials each of “zksys-rpc-v1{joiner}lookup-v1”."
            row = dict(title="Compare", brief=brief, criterion=TARGETS)
            with self.subTest(brief=brief):
                self.assertEqual(org_research._requirement(**row), FOUR)
                self.assertEqual(org_evidence.benchmark_minimums(row,4), COUNTS)

        for caption in ("distributions and repeat trials", "the runs and repeat measurements"):
            brief = f"The authors describe {caption}: “lookup-v1: 1 run\nzksys-rpc-v1: 3 trials.”"
            row = dict(title="Compare", brief=brief, criterion="Cite this report.")
            with self.subTest(brief=brief):
                self.assertFalse(org_research._requirement(**row))

        for ending in (".”", "!”", "?”", ".” Then report both results."):
            brief = f"Please run two trials each of “lookup-v1; zksys-rpc-v1{ending}"
            row = dict(title="Compare", brief=brief, criterion=TARGETS)
            with self.subTest(brief=brief):
                self.assertEqual(org_research._requirement(**row), FOUR)
                self.assertEqual(org_evidence.benchmark_minimums(row,4), COUNTS)

    def test_a_quotation_has_one_speaker_across_sentence_and_action_boundaries(self):
        for quote in ("lookup-v1: 1 trial\nzksys-rpc-v1: 3 trials.",
                      "\nlookup-v1: 1 trial\nzksys-rpc-v1: 3 trials\n",
                      " \n  lookup-v1: 1 trial\n  zksys-rpc-v1: 3 trials.",
                      "\u00a0lookup-v1: 1 trial\nzksys-rpc-v1: 3 trials.\u00a0",
                      "zksys-rpc-v1: 3 trials\n\nlookup-v1: 1 trial.",
                      "1) lookup-v1: 1 trial.\n2) zksys-rpc-v1: 3 distinct\ntrials.",
                      "lookup-v1 × 1\nzksys-rpc-v1 × 3",
                      "We ran one trial of lookup-v1. We also ran three trials of zksys-rpc-v1.",
                      "One run of lookup-v1. Next, three runs of zksys-rpc-v1.",
                      "We ran one trial of lookup-v1.\nWe also ran three trials of zksys-rpc-v1.",
                      "We ran one trial of lookup-v1 and we needed to run three trials of zksys-rpc-v1."):
            for source in ("The paper states", "The authors reported"):
                brief=f"{source}: “{quote}”"
                with self.subTest(brief=brief):
                    self.assertEqual(org_research._requirement("Compare",brief,"Cite their findings."),{})
                    extended=brief+" For each, schedule and then run two local trials."
                    self.assertEqual(org_research._requirement("Compare",extended,TARGETS),FOUR)
                    self.assertEqual(org_evidence.benchmark_minimums(dict(
                        title="Compare",brief=extended,criterion=TARGETS),4),COUNTS)
                    for ask,counts in (("Reproduce those counts locally.",{"lookup-v1":1,rpc.NAME:3}),
                                       ("Run two trials per program locally.",COUNTS)):
                        row=dict(title="Compare",brief=brief,criterion=ask+" "+TARGETS)
                        self.assertEqual(org_research._requirement(**row),FOUR)
                        self.assertEqual(org_evidence.benchmark_minimums(row,4),counts)

    def test_rows_with_named_counts_stay_with_the_source_that_reported_them(self):
        for lead,gap,detail in (("\n","\n","distinct"),("\n\n- ","\n- ","local"),("\n- ","\n\n- ","studio"),
                                ("\n\n","\n\n","independent"),(" ","\n\n","fresh"),(" ","\n\n- ","distinct")):
            brief=f"The authors reported:{lead}lookup-v1: 1 run.{gap}zksys-rpc-v1: 3 {detail}\nruns."
            with self.subTest(brief=brief):
                self.assertEqual(org_research._requirement("Compare",brief,"Cite these results."),{})
                for directive,expected in (("Reproduce those counts locally.",{"lookup-v1":1,rpc.NAME:3}),
                                           ("Run two trials of each benchmark locally.",COUNTS)):
                    terms=dict(title="Compare",brief=brief,criterion=directive+" "+TARGETS)
                    self.assertEqual(org_research._requirement(**terms),FOUR)
                    self.assertEqual(org_evidence.benchmark_minimums(terms,4),expected)

    def test_amendment_compares_the_original_equal_split_against_its_authorized_total(self):
        brief="Run lookup-v1 and zksys-rpc-v1. Split evenly between both."
        with self.lab.write() as db:
            # Seed an open approval whose stored rule contains only the total.
            with patch.object(org_evidence,"_benchmark_minimums",return_value={}):
                self.c.f.task(db,FOUR,brief=brief,criterion=TARGETS)
            self.assertEqual(org_research.board(db)[0]["benchmark_minimums"],COUNTS)
            revision=approvals.amend(db,1,brief=brief+" Cite the receipt.",criterion=TARGETS,trial_rule=FOUR)
            self.assertEqual(revision["scope_revision"],2)
            self.assertEqual(org_research.board(db)[0]["benchmark_minimums"],COUNTS)

    def test_brief_amendment_compares_each_split_at_its_own_total(self):
        with self.lab.write() as db:
            self.c.f.task(db,FOUR,brief="Run lookup-v1 once and zksys-rpc-v1 three times.",criterion=TARGETS)
            brief="Run lookup-v1 and zksys-rpc-v1. Split evenly."
            with self.assertRaises(org_evidence.TrialRuleError):
                approvals.amend(db,1,brief=brief,criterion=TARGETS,trial_rule=FOUR)
            rule=dict(FOUR,minimum_executions=6)
            revision=approvals.amend(db,1,brief=brief,criterion=TARGETS,trial_rule=rule)
            self.assertEqual(revision["scope_revision"],2)
            self.assertEqual(org_research.board(db)[0]["benchmark_minimums"],dict.fromkeys(COUNTS,3))

    def test_repeat_word_does_not_change_whether_an_approval_is_historical(self):
        for verb in ("Run","Repeat"):
            brief=f"{verb} lookup-v1 twice and zksys-rpc-v1 twice."
            with self.subTest(brief=brief),self.assertRaises(org_evidence.TrialRuleError):
                org_research._requirement("Compare",brief,TARGETS,original.MEET)
            row=dict(title=brief,brief="Compare lookup-v1 and zksys-rpc-v1.",criterion=TARGETS,
                     trial_rule=json.dumps(original.MEET),trial_approved=True)
            self.assertEqual(org_research._scope_rule(row),FOUR)

    def test_mandatory_comparison_cannot_be_satisfied_by_identical_low_values(self):
        for criterion in ("Both outputs must remain higher than 0.5.", "Each must return at least 0.5.",
                          "Both outputs must be within [0.5, 1.5]."):
            with self.subTest(criterion=criterion),self.assertRaises(org_evidence.TrialRuleError):
                org_research._requirement("Study",original.REPEAT,criterion)
        with self.assertRaises(org_evidence.TrialRuleError):
            org_research._requirement("Study","Use two distinct executions.","Each must return at least 0.5.",
                                      dict(minimum_executions=2,trial_check="target",comparator="gte",target=.3))

    def test_inferred_total_keeps_each_count(self):
        self.exercise(None)

    def test_title_requires_receipts_even_if_the_worker_retitles_the_task(self):
        with self.lab.write() as db:
            grant=approvals.decide(db,title=original.LOOKUP,brief="Document the setup.",criterion="Report the results.")
            task=dict(kind="research",title="A new title",scope_id=grant["scope_id"],scope_revision=1,
                      brief="Document the setup.",verify="Report the results.",helpers=0,
                      targets=[dict(subject="Replication",test="Was the setup documented?",accept="either")])
            context=self.lab.fixture.offer(db,q.AUTHOR)[0]
            with self.assertRaises(store.Conflict):
                self.lab.trial_task(db,context,[],**task)
            self.assertEqual(org_sessions.reserved(db,q.NOW+10),0)
            self.assertEqual(context["research_assignment"]["trial_rule"],trials.OBSERVE)
            self.assertTrue(self.lab.trial_task(db,self.c.lookup(db),[1,3],**task))

    def test_multi_subject_boundaries_and_incompatible_units(self):
        ask=org_research._requirement
        for phrase in (PAIR,"Run zksys-rpc-v1 twice and lookup-v1 twice.",
                       "Run lookup-v1 and zksys-rpc-v1 twice each.",
                       "Run lookup-v1 and zksys-rpc-v1 twice.",
                       "Use two measurements of lookup speedup and two measurements of offline zkSYS RPC cases matched.",
                       "Use two lookup-v1 runs and two zksys-rpc-v1 runs.",
                       "Use two runs of lookup-v1 and two runs of zksys-rpc-v1."):
            with self.subTest(phrase=phrase):
                self.assertEqual(ask("Compare",phrase,TARGETS),FOUR)
                scope=dict(title="Compare",brief=phrase,criterion=TARGETS)
                self.assertEqual(org_evidence.benchmark_minimums(scope),COUNTS)
                for rule in (dict(original.LIMIT,minimum_executions=4),dict(trials.EQUAL,minimum_executions=4)):
                    with self.assertRaises(org_evidence.TrialRuleError):
                        ask("Compare",phrase,"Record each.",rule)
        self.assertEqual(ask("Compare",PAIR,"Report both results.",dict(trials.OBSERVE,minimum_executions=4)),
                         dict(trials.OBSERVE,minimum_executions=4))

    def test_ranges_and_mandatory_bounds_remain_separate_from_observations(self):
        ask=org_research._requirement
        for phrase in ("Both outputs must stay above 0.5.","The values must remain strictly below 1.5.",
                       "Both outputs must be between 0.5 and 1.5.","Each must be in the range 0.5 to 1.5.",
                       "Both outputs must lie within the range 0.5 to 1.5.","Both results must fall between 0.5 and 1.5."):
            for i in range(len(phrase.split())):
                wrapped=" ".join(phrase.split()[:i])+"\n"+" ".join(phrase.split()[i:])
                with self.subTest(wrapped=wrapped),self.assertRaises(org_evidence.TrialRuleError):
                    ask("Compare",original.REPEAT,wrapped)
        self.assertEqual(ask("Compare","Use two runs.","Both outputs must stay above 0.5.",original.LIMIT),
                         original.LIMIT)
        for question in ("Did both results stay above 0.5?", "Report whether both were between 0.5 and 1.5."):
            for i in range(1,len(question.split())):
                wrapped=" ".join(question.split()[:i])+"\n"+" ".join(question.split()[i:])
                with self.subTest(wrapped=wrapped):
                    self.assertEqual(ask("Compare","Use two runs.",wrapped,trials.OBSERVE),trials.OBSERVE)
        self.assertEqual(ask("Compare",original.REPEAT,"Cite sources between 2019 and 2022."),trials.EQUAL)
        for title in ("Read the published report on two runs of lookup-v1.","Summarize the paper’s lookup-v1 results.",
                      "Summary of the authors' two published runs","Check reported speedup",
                      "Do not run lookup-v1 twice.","Study the published lookup-v1 benchmark."):
            with self.subTest(title=title):
                self.assertEqual(ask(title,"Read the published report.","Cite the results."),{})
                self.assertEqual(ask("Summarize",title,"Cite the results."),{})

    def test_old_disjoint_award_keeps_the_vote_and_spend_but_loses_standing(self):
        with self.lab.write() as db,patch.object(org_evidence,"_matching_fixtures",return_value=True):
            task=self.c.f.task(db,FOUR,brief=PAIR,criterion=TARGETS)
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

    def test_old_global_minimum_preserves_a_complete_award(self):
        with self.lab.write() as db,patch.object(org_evidence,"_benchmark_minimums",return_value={}):
            task=self.c.f.task(db,original.MEET,brief=PAIR,criterion=TARGETS)
            job=self.lab.trial_task(db,self.samples(db),[1,3,4,5],**task)
            self.assertEqual(self.lab.fixture.review(db,self.finish(db,job)),"met")
            db.execute("DROP TRIGGER org_freeze_trial_objective")
        for phase in ("read-only","upgrade","restart"):
            if phase!="read-only":
                store.init(self.lab.db,q.NOW+31)
            with self.subTest(phase=phase),store.database(self.lab.db) as db:
                self.assertEqual(self.c.f.f.standing(db),(1,0,70000,1,70000))
                self.assertEqual(org_research.binding(db,job)["trial_rule"],FOUR)

    def test_lowering_one_subject_needs_an_explicit_amendment(self):
        with self.lab.write() as db:
            self.c.f.task(db,FOUR,brief=PAIR,criterion=TARGETS)
            changed="Run lookup-v1 once and zksys-rpc-v1 three times."
            with self.assertRaises(org_evidence.TrialRuleError):
                approvals.amend(db,1,brief=changed,criterion=TARGETS)
            approvals.amend(db,1,brief=changed,criterion="Each run must meet its target.")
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

    def test_numeric_target_cannot_relabel_the_measured_unit(self):
        with self.lab.write() as db:
            context=self.c.lookup(db)
            for suffix in (" cases"," ms","%","x","×"):
                task=dict(kind="research",brief=original.LOOKUP,verify=original.BOUND[:-1]+suffix+".",
                          evidence_jobs=[1,3],**original.LIMIT)
                current=dict(context,research_assignment=dict(trial_rule=original.LIMIT))
                if suffix in ("x","×"):
                    self.assertTrue(org_evidence.prepare(db,current,task))
                else:
                    with self.subTest(suffix=suffix),self.assertRaises(store.Conflict):
                        org_evidence.prepare(db,current,task)

    def test_distributed_count_follows_names_across_approved_fields(self):
        names="lookup-v1 and zksys-rpc-v1"
        for title,brief,criterion in (
                ("Compare",f"Run {names}.","Two executions of each benchmark."),
                (names,"Use two runs per benchmark.",""),
                ("Two executions per benchmark",f"Run {names}.",""),
                ("Run both benchmarks twice each",f"Run {names}.",""),
                ("Compare",f"Repeat {names} twice each.",""),
                ("Compare",f"Repeat both benchmarks: {names}.","Two runs each."),
                ("Compare",f"Run {names}. Run each benchmark twice.",""),
                ("Compare",f"Run {names}.","Require two runs per benchmark."),
                ("Run each twice.","Compare the measurements.",names),
                ("Compare","Run each benchmark twice: "+names,""),
                ("Compare",f"Run {names} once each. Repeat both a second time.",""),
                ("Compare",f"Run {names}. Both need two distinct executions.",""),
                ("Compare",f"Run {names} twice each, four runs total.",""),
                ("Compare","Use two runs of lookup-v1, and two of zksys-rpc-v1.","")):
            terms=dict(title=title,brief=brief,criterion=criterion+" "+TARGETS)
            with self.subTest(terms=terms):
                self.assertEqual(org_research._requirement(**terms),FOUR)
                self.assertEqual(org_evidence.benchmark_minimums(terms),COUNTS)

    def test_total_is_separate_from_each_count_and_ambiguous_repeats_need_clarification(self):
        parts="one run of lookup-v1 and three runs of zksys-rpc-v1"
        for brief,total in (("Use four runs in total: "+parts,4),("Use "+parts+". Six runs overall.",6)):
            with self.subTest(brief=brief):
                terms=dict(title="Compare",brief=brief,criterion=TARGETS)
                self.assertEqual(org_research._requirement(**terms),dict(FOUR,minimum_executions=total))
                self.assertEqual(org_evidence.benchmark_minimums(terms),{"lookup-v1":1,rpc.NAME:3})
        for phrase in ("Repeat both.","Run each again.","Repeat one of the benchmarks.",
                       "Repeat each once more.","Use two additional trials of each.",
                       "Repeat both once.","Repeat each benchmark twice."):
            with self.subTest(phrase=phrase),self.assertRaises(org_evidence.TrialRuleError):
                org_research._requirement("Compare",PAIR+" "+phrase,TARGETS,FOUR)
        self.assertEqual(org_research._requirement("Review the published lookup-v1 results.",
            "Summarize the authors’ measurements.","Read the paper only."),{})
        self.assertEqual(org_research._requirement("Review","Read the paper on lookup-v1 and zksys-rpc-v1.",
            "Summarize the two executions reported by the authors."),{})

    def test_overall_total_and_asymmetric_requirements_survive_punctuation(self):
        for brief,expected,total in (
                ("Use four total runs across lookup-v1 and zksys-rpc-v1.",(1,1),4),
                ("Run lookup-v1 twice; zksys-rpc-v1 three times.",(2,3),5),
                ("Run lookup-v1 twice & zksys-rpc-v1 three times.",(2,3),5),
                ("Run lookup-v1 twice, then zksys-rpc-v1 three times.",(2,3),5),
                ("Run lookup-v1 twice. Repeat zksys-rpc-v1 three times.",(2,3),5),
                ("Run lookup-v1 and zksys-rpc-v1. Two per benchmark.",(2,2),4)):
            terms=dict(title="Compare",brief=brief,criterion=TARGETS)
            with self.subTest(brief=brief):
                self.assertEqual(org_evidence.benchmark_minimums(terms),dict(zip(COUNTS,expected)))
                self.assertEqual(org_research._requirement(**terms)["minimum_executions"],total)

    def test_split_requirement_cannot_be_fulfilled_by_an_extra_rpc_run(self):
        with self.lab.write() as db:
            task=self.c.f.task(db,FOUR,brief="Run lookup-v1 and zksys-rpc-v1.",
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

    def test_short_counts_keep_the_split_and_the_overall_floor(self):
        names="lookup-v1 and zksys-rpc-v1"
        for title,brief,criterion,total in (
                ("Compare",f"Run {names}, two each.","",4),
                ("Two apiece",f"Run {names}.","",4),
                (names,"2 each.","",4),
                ("Compare",f"Run {names}.","Require two of each.",4),
                ("Compare",f"Run {names}.","Four runs in total, two per.",4),
                ("Compare",f"Run {names}.","Two runs apiece, five overall.",5),
                ("Compare",f"Run {names}.","Five in total, two each.",5),
                ("Compare",f"Run {names}.","Require ‘two each’.",4)):
            terms=dict(title=title,brief=brief,criterion=criterion+" "+TARGETS)
            with self.subTest(terms=terms):
                self.assertEqual(org_evidence.benchmark_minimums(terms),COUNTS)
                self.assertEqual(org_research._requirement(**terms),dict(FOUR,minimum_executions=total))
        for brief in ("Use two per metric.","Two each."):
            terms=dict(title="Measure lookup speedup",brief=brief,criterion=TARGETS)
            self.assertEqual(org_evidence.benchmark_minimums(terms),{"lookup-v1":2})
            self.assertEqual(org_research._requirement(**terms)["minimum_executions"],2)
        terms=dict(title="Compare",brief=f"Run {names}.",criterion="Four total, two citations each. "+TARGETS)
        self.assertEqual(org_research._requirement(**terms),FOUR)
        self.assertEqual(org_evidence.benchmark_minimums(terms),dict.fromkeys(COUNTS,1))
        terms["criterion"]="Use two each and three of zksys-rpc-v1. "+TARGETS
        self.assertEqual(org_research._requirement(**terms),dict(FOUR,minimum_executions=5))
        self.assertEqual(org_evidence.benchmark_minimums(terms),{"lookup-v1":2,rpc.NAME:3})

    def test_published_distribution_and_local_reproduction_are_distinct(self):
        names="lookup-v1 and zksys-rpc-v1"
        brief=f"Read the authors’ published report on {names}."
        for instruction in ("Cite the two runs per benchmark reported by the authors.",
                            "The authors reported ‘two runs per benchmark.’ Cite the paper.",
                            "Cite the authors’ statement ‘Run each benchmark twice.’",
                            f"The paper says “Run {names} twice each.” Report the findings.",
                            "According to the authors, the counts were two apiece."):
            with self.subTest(instruction=instruction):
                self.assertEqual(org_research._requirement("Summarize published results",brief,instruction),{})
        self.assertEqual(org_research._requirement("Reading","Find examples of both approaches.",
                                                   "Cite two each."),{})
        published="The authors reported ‘two runs per benchmark.’"
        terms=dict(title="Confirm",brief=published,criterion=f"Reproduce those counts for {names}.")
        self.assertEqual(org_evidence.benchmark_minimums(terms),COUNTS)
        self.assertEqual(org_research._requirement(**terms),dict(trials.OBSERVE,minimum_executions=4))
        terms["criterion"]=f"Use four local runs total for {names}."
        self.assertEqual(org_evidence.benchmark_minimums(terms),dict.fromkeys(COUNTS,1))
        for request in ("Reproduce the two runs per benchmark reported by the authors.",
                        "Reproduce the authors’ ‘two each’ locally."):
            terms=dict(title="Confirm",brief=f"Run {names}.",criterion=request)
            self.assertEqual(org_evidence.benchmark_minimums(terms),COUNTS)
            self.assertEqual(org_research._requirement(**terms),dict(trials.OBSERVE,minimum_executions=4))

    def test_unspecified_distribution_needs_clarification_despite_an_approved_total(self):
        for count in ("several per benchmark","a few each","2.5 each","two or three each"):
            with self.subTest(count=count),self.assertRaises(org_evidence.TrialRuleError):
                org_research._requirement("Compare","Run lookup-v1 and zksys-rpc-v1.",
                                         f"Four runs total. Require {count}. "+TARGETS,FOUR)

    def test_short_split_is_enforced_before_reservation_and_after_restart(self):
        with self.lab.write() as db:
            task=self.c.f.task(db,FOUR,brief="Run lookup-v1 and zksys-rpc-v1.",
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

    def test_only_local_counts_bind_the_referenced_benchmarks(self):
        for source in (self.SOURCE, f"Read the paper on {self.NAMES}. It describes five runs per benchmark.",
                       f"The paper reports five runs each for {self.NAMES}.",
                       "Read the paper on lookup speedup and offline zkSYS RPC cases matched."):
            with self.subTest(source=source):
                self.assertEqual(org_research._requirement("Citations",source,
                    "Cite the two runs per benchmark reported by the authors."),{})
            for title,brief,criterion in (
                    ("Compare",source,self.LOCAL+" "+TARGETS),
                    (self.LOCAL,source,TARGETS),
                    (source,self.LOCAL,TARGETS),
                    ("Compare",self.LOCAL,source+" "+TARGETS),
                    ("Compare",source,"Reproduce those two benchmarks locally, two runs apiece. "+TARGETS)):
                row=dict(title=title,brief=brief,criterion=criterion)
                with self.subTest(row=row):
                    self.assertEqual(org_research._requirement(**row),FOUR)
                    self.assertEqual(org_evidence.benchmark_minimums(row),COUNTS)

    def test_explicit_local_selection_overrides_the_list_in_the_paper(self):
        for name in COUNTS:
            criterion=f"Run {name} twice locally. "+TARGETS
            row=dict(title="Compare",brief=self.SOURCE,criterion=criterion)
            with self.subTest(name=name):
                self.assertEqual(org_evidence.benchmark_minimums(row),{name:2})
                self.assertEqual(org_research._requirement(**row)["minimum_executions"],2)

    def test_owner_reads_the_same_split_as_the_worker_and_reviewer(self):
        with self.lab.write() as db:
            task=self.c.f.task(db,FOUR,brief=self.SOURCE,criterion=self.LOCAL+" "+TARGETS)
            self.assertEqual(org_research.board(db)[0].get("benchmark_minimums"),COUNTS)
            context=self.samples(db)
            self.assertEqual(context["research_assignment"]["benchmark_minimums"],COUNTS)
            with self.assertRaises(store.Conflict):
                self.lab.trial_task(db,context,[1,4,5,6],**task)
            self.assertEqual(org_sessions.reserved(db,q.NOW+10),0)
            job=self.lab.trial_task(db,context,[1,3,4,5],**task)
            vote=self.finish(db,job)
            item,=self.lab.fixture.offer(db,self.lab.boss)[0]["quality_inbox"]
            self.assertEqual(item["research_scope"]["benchmark_minimums"],COUNTS)
            self.assertEqual(self.lab.fixture.review(db,vote),"met")
        store.init(self.lab.db,q.NOW+30)
        with store.database(self.lab.db) as db:
            self.assertEqual(self.c.f.f.standing(db),(1,0,70000,1,70000))

    def test_retitling_does_not_broaden_a_local_subset_from_a_paper(self):
        with self.lab.write() as db:
            task=self.c.f.task(db,original.MEET,title="Run only lookup-v1 locally",brief=self.SOURCE,
                               criterion="Two runs per benchmark. "+TARGETS)
            context=self.samples(db)
            self.assertEqual(context["research_assignment"]["benchmark_minimums"],{"lookup-v1":2})
            with self.assertRaises(store.Conflict):
                self.lab.trial_task(db,context,[4,5],title="Review measurements",**task)
            job=self.lab.trial_task(db,context,[1,3],title="Review measurements",**task)
            self.assertEqual(self.lab.fixture.review(db,self.finish(db,job)),"met")
        store.init(self.lab.db,q.NOW+30)
        with store.database(self.lab.db) as db:
            self.assertEqual(self.c.f.f.standing(db),(1,0,70000,1,70000))

    def test_reproduce_the_published_split_before_launch_and_across_reopens(self):
        source="The paper reports two runs of lookup-v1 and three runs of zksys-rpc-v1."
        request="Reproduce those counts locally. "+TARGETS
        with self.lab.write() as db:
            task=self.c.f.f.owner(db,source,request)
            context=self.samples(db)
            scope=context["research_assignment"]
            self.assertEqual(scope["benchmark_minimums"],{"lookup-v1":2,rpc.NAME:3})
            self.assertEqual(scope["trial_rule"],dict(FOUR,minimum_executions=5))
            for ids in ([1,4],[1,3,4,5],[1,2,4,5,6]):
                with self.subTest(ids=ids),self.assertRaises(store.Conflict):
                    self.lab.trial_task(db,context,ids,**task)
            self.assertEqual(org_sessions.reserved(db,q.NOW+10),0)
            job=self.lab.trial_task(db,context,[1,3,4,5,6],**task)
            self.assertEqual(self.lab.fixture.review(db,self.finish(db,job)),"met")
        for delta in (30,31):
            store.init(self.lab.db,q.NOW+delta)
            with store.database(self.lab.db) as db:
                self.assertEqual(self.c.f.f.standing(db),(1,0,70000,1,70000))

    def test_context_is_the_object_of_the_first_command(self):
        table = "“lookup-v1: 3 trials\nzksys-rpc-v1: 2 trials.”"
        counts = {"lookup-v1":3,rpc.NAME:2}
        for lead in ("Use the paper as context", "Read the study first", "Please review this paper",
                     "Check the original paper for background", "Refer to the published study"):
            for join in (" and ", ", then ", " and please "):
                brief = lead+join+"rerun the trials below: "+table
                with self.subTest(brief=brief):
                    row=dict(title="Compare",brief=brief,criterion=TARGETS)
                    self.assertEqual(org_evidence.benchmark_minimums(row),counts)
                    self.assertEqual(org_research._requirement(**row),dict(FOUR,minimum_executions=5))
        for lead in ("The authors read the study and run", "The authors list their timings and repeat"):
            brief=lead+" the trials below: "+table
            self.assertEqual(org_research._requirement("Compare",brief,"Cite the findings."),{})

    def test_a_preface_does_not_turn_quoted_authors_into_the_executor(self):
        for prefix in ("In their study", "In the paper", "For this study", "In the final section"):
            for sep in (" ", ", ", "\n"):
                brief=(prefix+sep+"the authors describe how they schedule and perform the trials: "
                       "“lookup-v1: 1 trial\nzksys-rpc-v1: 3 trials.”")
                with self.subTest(brief=brief):
                    self.assertEqual(org_research._requirement("Compare",brief,"Cite these counts."),{})
                    for action, want in (("Reproduce those counts locally.", {"lookup-v1":1,rpc.NAME:3}),
                                         ("Run two fresh trials for each benchmark locally.",COUNTS)):
                        row=dict(title="Compare",brief=brief,criterion=action+" "+TARGETS)
                        self.assertEqual(org_evidence.benchmark_minimums(row,4),want)
                        self.assertEqual(org_research._requirement(**row),FOUR)

    def test_a_table_can_follow_an_instruction_about_a_reference_work(self):
        table="“lookup-v1: 1 trial\nzksys-rpc-v1: 3 trials.”"
        for prefix in ("Look at the paper", "Study the table in the report", "Read and review the paper",
                       "Use the setup from this study", "Please refer to the original paper"):
            with self.subTest(prefix=prefix):
                request=prefix+" first and run the following trials: "
                orders=dict(title="Compare",brief=request+table,criterion=TARGETS)
                self.assertEqual(org_research._requirement(**orders),FOUR)
                self.assertEqual(org_evidence.benchmark_minimums(orders),{"lookup-v1":1,rpc.NAME:3})
        for prefix in ("In the study the authors read the paper and run",
                       "In their paper and its appendix the authors look at the results and run",
                       "In this study, they describe how they schedule and perform"):
            with self.subTest(prefix=prefix):
                brief=prefix+" the following trials: "+table
                self.assertEqual(org_research._requirement("Compare",brief,"Cite these results."),{})
                row=dict(title="Compare",brief=brief,criterion="Run two trials for each benchmark locally. "+TARGETS)
                self.assertEqual(org_evidence.benchmark_minimums(row),COUNTS)

    def test_the_actor_governs_the_adjoining_table(self):
        counts={"lookup-v1":1,rpc.NAME:3}
        tail=" the following trials: “lookup-v1: 1 trial\nzksys-rpc-v1: 3 trials.”"
        for head in ("Have a look at the paper first and run", "Review the Appendix in the study and run",
                     "Cross-check the paper first and run", "Discuss the paper first and run",
                     "Read the paper, then run", "Please take a closer look at the article and run"):
            with self.subTest(head=head):
                row=dict(title="Compare",brief=head+tail,criterion=TARGETS)
                self.assertEqual(org_research._requirement(**row),FOUR)
                self.assertEqual(org_evidence.benchmark_minimums(row),counts)
        for head in ("The paper describes how they read the paper, then run",
                     "The authors read the paper, then run", "The researchers read the article and run"):
            with self.subTest(head=head):
                self.assertEqual(org_research._requirement("Compare",head+tail,"Cite the results."),{})
                for action,expected in (("For our local trials, use those exact counts.",counts),
                                        ("Run two fresh trials of each benchmark.",COUNTS),
                                        ("Apply their exact reported split to our local runs.",counts),
                                        ("For our next local trials, use exactly those counts.",counts),
                                        ("Apply those counts for each of our local benchmarks.",counts),
                                        ("Use those counts when replicating this study locally.",counts),
                                        ("Use those exact counts as background only. "
                                         "Run two trials of each benchmark.",COUNTS)):
                    row=dict(title="Compare",brief=head+tail,criterion=action+" "+TARGETS)
                    self.assertEqual(org_research._requirement(**row),FOUR,msg=action)
                    self.assertEqual(org_evidence.benchmark_minimums(row),expected,msg=action)

    def test_adopting_a_split_with_the_local_context_first(self):
        brief="The study reports “lookup-v1: 1 trial\nzksys-rpc-v1: 3 trials.”"
        for request in ("For our local trials, use those counts.", "Locally use the reported distribution.",
                        "For this replication, please keep the published split.",
                        "In our new benchmark runs follow those sample sizes.",
                        "Apply these counts to our local runs.", "Use those counts for our local benchmark runs."):
            with self.subTest(request=request):
                row=dict(title="Compare",brief=brief,criterion=request+" "+TARGETS)
                self.assertEqual(org_evidence.benchmark_minimums(row),{"lookup-v1":1,rpc.NAME:3})
                self.assertEqual(org_research._requirement(**row),FOUR)
        for request in ("Locally, do not adopt their split.", "For our runs, use those counts as context."):
            row=dict(title="Compare",brief=brief,criterion=request+" Run two trials of each benchmark. "+TARGETS)
            self.assertEqual(org_evidence.benchmark_minimums(row),COUNTS)

    def test_applying_reported_counts_to_the_local_trials(self):
        brief="The paper lists the following runs: “lookup-v1: 1 trial\nzksys-rpc-v1: 3 trials.”"
        for command in ("Use those counts locally.", "Follow their split for the local runs.",
                        "Use the same run counts on the local compute pool.", "Apply their distribution here."):
            with self.subTest(command=command):
                row=dict(title="Compare",brief=brief,criterion=command+" "+TARGETS)
                self.assertEqual(org_evidence.benchmark_minimums(row),{"lookup-v1":1,rpc.NAME:3})
                self.assertEqual(org_research._requirement(**row),FOUR)
        for command in ("Use those counts in the summary.", "Do not use those counts locally.",
                        "Use those counts as context. Cite their findings."):
            self.assertEqual(org_research._requirement("Compare",brief,command),{},command)
        override="Use those counts as reference. Run two local trials per benchmark."
        self.assertEqual(org_evidence.benchmark_minimums(dict(
            title="Compare",brief=brief,criterion=override+" "+TARGETS)),COUNTS)

    def test_reported_counts_are_context_until_adopted(self):
        source="The paper reports one run of lookup-v1 and three runs of zksys-rpc-v1."
        self.assertEqual(org_research._requirement("Review",source,"Cite these results."),{})
        for request,counts,total in (
                ("Repeat those counts locally.",{"lookup-v1":1,rpc.NAME:3},4),
                ("Reproduce those counts for zksys-rpc-v1 only.",{rpc.NAME:3},3),
                ("Use four local runs total.",dict.fromkeys(COUNTS,1),4),
                ("Run only lookup-v1 twice locally.",{"lookup-v1":2},2),
                ("Reproduce two runs per benchmark locally.",COUNTS,4)):
            with self.subTest(request=request):
                row=dict(title="Compare",brief=source,criterion=request+" "+TARGETS)
                self.assertEqual(org_evidence.benchmark_minimums(row),counts)
                self.assertEqual(org_research._requirement(**row),dict(FOUR,minimum_executions=total))

    def test_reported_lower_bound_does_not_raise_an_independent_local_requirement(self):
        source=f"The paper reports at least three runs each for {self.NAMES}."
        for title,brief in (("Compare",source),(source,"Check the results.")):
            with self.subTest(title=title):
                self.assertEqual(org_research._requirement(title,brief,"Cite the paper."),{})
                self.assertEqual(org_research._requirement(title,brief,self.LOCAL+" "+TARGETS,FOUR),FOUR)
                self.assertEqual(org_research._requirement(title,brief,"Reproduce those counts locally. "+TARGETS),
                                 dict(FOUR,minimum_executions=6))
        self.assertEqual(org_research._requirement("Compare",f"Run at least three runs each for {self.NAMES}.",
                                                   TARGETS),dict(FOUR,minimum_executions=6))

    def test_the_report_and_the_action_can_share_a_sentence(self):
        for report in ("one run of lookup-v1 and three runs of zksys-rpc-v1",
                       "lookup-v1 once and zksys-rpc-v1 three times"):
            for request,expected in (("repeat those counts locally",{"lookup-v1":1,rpc.NAME:3}),
                                     ("run only lookup-v1 twice locally",{"lookup-v1":2})):
                row=dict(title="Compare",brief=f"The paper reports {report}, then {request}.",criterion=TARGETS)
                with self.subTest(row=row):
                    self.assertEqual(org_evidence.benchmark_minimums(row),expected)
                    self.assertEqual(org_research._requirement(**row)["minimum_executions"],sum(expected.values()))
        self.assertEqual(org_research._requirement("Compare",f"Run {self.NAMES}.",
            "At least two each to check the study’s reported result. "+TARGETS),FOUR)

    def test_restating_the_total_preserves_the_requested_counts(self):
        source="The paper reports one run of lookup-v1 and three runs of zksys-rpc-v1."
        request="Reproduce those counts locally (four runs total). "+TARGETS
        with self.lab.write() as db:
            task=self.c.f.task(db,FOUR,brief=source,criterion=request)
            context=self.samples(db)
            self.assertEqual(context["research_assignment"]["benchmark_minimums"],{"lookup-v1":1,rpc.NAME:3})
            with self.assertRaises(store.Conflict):
                self.lab.trial_task(db,context,[1,3,4,5],**task)
            self.assertEqual(org_sessions.reserved(db,q.NOW+10),0)
            job=self.lab.trial_task(db,context,[1,4,5,6],**task)
            self.assertEqual(self.lab.fixture.review(db,self.finish(db,job)),"met")
        store.init(self.lab.db,q.NOW+30)
        with store.database(self.lab.db) as db:
            self.assertEqual(self.c.f.f.standing(db),(1,0,70000,1,70000))

    def test_only_an_explicit_count_reference_can_adopt_a_split_with_a_total(self):
        source=f"The paper reports two runs each for {self.NAMES}."
        any_split=dict.fromkeys(COUNTS,1)
        for request,expected,total in (
                ("Repeat the reported split. Four runs in total.",COUNTS,4),
                ("Reproduce both benchmarks locally (4 runs total).",any_split,4),
                ("Reproduce both and report the counts. Four runs total.",any_split,4),
                ("Reproduce both with any split (four runs total).",any_split,4),
                ("Reproduce those counts. Use five runs total.",any_split,5),
                ("Reproduce those counts for lookup-v1 only (two runs total).",{"lookup-v1":2},2),
                ("Reproduce those counts. Use one run of lookup-v1 and three runs of zksys-rpc-v1.",
                 {"lookup-v1":1,rpc.NAME:3},4)):
            with self.subTest(request=request):
                row=dict(title="Confirm",brief=source,criterion=request+" "+TARGETS)
                self.assertEqual(org_evidence.benchmark_minimums(row),expected)
                self.assertEqual(org_research._requirement(**row),dict(FOUR,minimum_executions=total))
