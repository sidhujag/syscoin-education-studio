"""The approved objective determines how many distinct samples each benchmark needs."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import org_compute, org_evidence, org_fleet, org_research, org_reviews
from studio import org_quality, org_sessions, org_store as store
from tests import org_quality_fixture as q, test_org_trial_approval as approvals
from tests import test_org_trial_objectives as original, test_org_trial_rules as trials
from tests import seeded_roster


PAIR="Run lookup-v1 twice. Run numeric-test-v1 twice."
TARGETS="All runs must meet their targets."
COUNTS={"lookup-v1":2,"numeric-test-v1":2}
FOUR=dict(original.MEET,minimum_executions=4)


BALANCED=dict(FOUR,benchmark_minimums=COUNTS)


class Counts(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(org_compute.MEASUREMENTS, {"numeric-test-v1": ("matches", "count")}))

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
        table="The authors reported:\n“\nlookup-v1: 1 run\nnumeric-test-v1: 3 runs.\n”"
        for brief in (table, table.replace("\n", " "), PAIR):
            for criterion in ("Reproduce those counts locally.", "Cite these results.", TARGETS):
                with self.subTest(brief=brief,criterion=criterion):
                    with self.assertRaises(org_evidence.TrialRuleError):
                        org_research._requirement("Compare",brief,criterion)
                    self.assertEqual(org_research._requirement("Compare",brief,criterion,None),{})
                    for counts in ({}, COUNTS, {"lookup-v1":1,"numeric-test-v1":3}):
                        declared=dict(FOUR,benchmark_minimums=counts)
                        self.assertEqual(org_research._requirement("Compare",brief,criterion,declared),declared)


    def test_a_local_quantity_is_not_the_aggregate_for_a_later_split(self):
        for named in (f"at least three trials of numeric-test-v1", f"numeric-test-v1 × 3",
                      f"three numeric-test-v1 runs", f"numeric-test-v1 three times"):
            for join in (", then ", ". "):
                for instruction in ("split the runs evenly", "divide all four equally", "split evenly"):
                    with self.subTest(named=named,join=join,instruction=instruction):
                        brief=f"Run {named} and include lookup-v1{join}{instruction}."
                        with self.assertRaises(org_evidence.TrialRuleError):
                            org_research._requirement("Compare",brief,TARGETS,FOUR)


    def test_unspecified_distribution_needs_clarification_despite_an_approved_total(self):
        for count in ("several per benchmark","a few each","2.5 each","two or three each"):
            with self.subTest(count=count),self.assertRaises(org_evidence.TrialRuleError):
                org_research._requirement("Compare","Run lookup-v1 and numeric-test-v1.",
                                         f"Four runs total. Require {count}. "+TARGETS,FOUR)
