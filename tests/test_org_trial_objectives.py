"""A measurement proves the named objective, not merely a matching number."""
from unittest import TestCase
from unittest.mock import patch

from studio import org_compute, org_evidence, org_fleet, org_research, org_reviews, org_rpc_benchmark as rpc
from studio import org_sessions, org_store as store
from tests import org_quality_fixture as q, test_org_trial_approval as approvals, test_org_trial_rules as trials
from tests import seeded_roster


MEET=dict(trials.OBSERVE,trial_check="meet_target")
LIMIT=dict(approvals.TARGET,comparator="gt",target=0.5)
REPEAT="Use two distinct executions with matching outputs."
BOUND="Each output must be above 0.5."
LOOKUP="Run lookup-v1 twice in the Studio compute pool."
RPC="Run zksys-rpc-v1 twice in the Studio compute pool."
CRITERION="Both runs must meet their targets. Cite the documentation."


class Objectives(TestCase):
    def test_different_measurement_instructions_cannot_change_an_approved_check(self):
        rule=dict(LIMIT,benchmark_minimums={"lookup-v1":2})
        for brief in (LOOKUP, RPC, REPEAT, "Observe only."):
            choice=dict(brief=brief,verify=CRITERION,research_scope=dict(trial_rule=rule))
            self.assertEqual(org_evidence._rule(choice,True,rule),rule)
            for incompatible in (dict(trial_check="observe"),dict(target=0.1),
                                 dict(comparator="gte"),dict(minimum_executions=1),
                                 dict(benchmark_minimums={rpc.NAME:2})):
                with self.subTest(brief=brief,change=incompatible),self.assertRaises(org_evidence.TrialRuleError):
                    org_evidence._rule(dict(choice,**incompatible),True,rule)
        for malformed in (dict(minimum_executions=1),dict(trial_check="equal_output")):
            with self.assertRaises(org_evidence.TrialRuleError):
                org_evidence._rule(choice,True,malformed)
        with self.assertRaises(org_evidence.TrialRuleError):
            org_evidence._rule(dict(choice,research_scope=dict(benchmark_minimums={rpc.NAME:2})),True,rule)
