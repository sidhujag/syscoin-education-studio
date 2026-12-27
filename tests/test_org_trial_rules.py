"""A trial rule is part of the approved assignment, including across upgrades."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import org_compute, org_evidence, org_growth, org_knowledge, org_outcome_costs
from studio import org_quality, org_research, org_reviews, org_sessions, org_store as store
from tests import test_org_evidence as evidence, org_quality_fixture as q
from tests import seeded_roster


EQUAL=dict(minimum_executions=2,trial_check="equal_output")
OBSERVE=dict(EQUAL,trial_check="observe")
BRIEF=evidence.TRIAL["verify"]
GENERIC="Report whether the replication succeeded."


class TrialRules(TestCase):
    def test_split_requirements_and_conflicting_measurements(self):
        count="Use **three** distinct successful executions."
        match="Require equal output values."
        contract=dict(EQUAL,minimum_executions=3)
        for brief,verify in ((count,match),(match,count),("Output values must be equal.",count)):
            task=dict(kind="research",brief=brief,verify=verify)
            with self.subTest(brief=brief):
                self.assertEqual(org_evidence._rule(task,False,contract),contract)
                with self.assertRaises(store.Conflict):
                    org_evidence._rule(dict(task,trial_check="observe"),True,contract)
                with self.assertRaises(store.Conflict):
                    org_evidence._rule(dict(task,**EQUAL),True,contract)
        with self.assertRaises(store.Conflict):
            org_evidence._rule(dict(brief=BRIEF,verify="Both runs must meet their targets."),True)


    def test_open_measurement_does_not_waive_an_independent_requirement(self):
        count="Use two distinct successful executions from the Studio compute pool."
        for phrase in ("Do not require equal outputs.", "Don't require identical output values.",
                       "Compare without requiring the same output.", "Equal outputs are not required.",
                       "Identical outputs are optional."):
            for brief,verify in ((count,phrase),(phrase,count)):
                with self.subTest(brief=brief,verify=verify):
                    task=dict(kind="research",brief=brief,verify=verify)
                    self.assertEqual(org_evidence._rule(task,False,OBSERVE),OBSERVE)
                    self.assertEqual(org_evidence._rule(task,False,EQUAL),EQUAL)
                    for field in ("brief","verify"):
                        strict={**task,field:task[field]+" Outputs must match."}
                        self.assertEqual(org_evidence._rule(strict,False,EQUAL),EQUAL)
                        with self.assertRaises(store.Conflict):
                            org_evidence._rule(dict(strict,trial_check="observe"),True,EQUAL)


    def test_public_count_does_not_change_required_local_count_or_comparator(self):
        for public in ("The paper reports four distinct executions.",
                       "Summarize four executions in the published report.",
                       "Cite the study’s four executions.",
                       "The authors described four executions."):
            with self.subTest(public=public):
                task=dict(kind="research",brief=public,criterion="Cite the paper.")
                self.assertEqual(org_evidence._rule(task,False),{})
                self.assertEqual(org_evidence._rule(task,False,EQUAL),EQUAL)
                task["criterion"]="Use two executions from the Studio compute pool."
                self.assertEqual(org_evidence._rule(task,False,OBSERVE),OBSERVE)
                task["brief"]+=" Outputs must match."
                self.assertEqual(org_evidence._rule(task,False,EQUAL),EQUAL)
        for criterion in ("Use two executions.", "Require two independent executions in the report."):
            self.assertEqual(org_evidence._rule(dict(kind="research",criterion=criterion),False,OBSERVE),OBSERVE)


    def test_no_local_reproduction_retains_independent_measurements(self):
        for instruction in ("Do not reproduce them locally.", "Do not use the Studio compute pool.",
                            "Don't repeat the measurements.", "Do not reproduce the four executions locally.",
                            "Do not run four executions.", "Never re-run the four trials."):
            with self.subTest(instruction=instruction):
                task=dict(kind="research",brief="Summarize the four executions described by its authors.",
                          criterion="Cite the published values only. "+instruction)
                self.assertEqual(org_evidence._rule(task,False),{})
                self.assertEqual(org_evidence._rule(task,False,OBSERVE),OBSERVE)
                task["criterion"]+=" Separately, use two independent executions from the Studio compute pool."
                self.assertEqual(org_evidence._rule(task,False,OBSERVE),OBSERVE)
