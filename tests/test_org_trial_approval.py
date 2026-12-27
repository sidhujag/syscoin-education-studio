"""Owner-approved, versioned compute requirements and legacy award revalidation."""
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import org_evidence, org_knowledge, org_quality, org_research, org_reviews, org_sessions, org_store as store
from tests import org_quality_fixture as q, test_org_trial_rules as trials
from tests import seeded_roster


TARGET=dict(minimum_executions=2,trial_check="target",comparator="gte",target=0.375)
BRIEF="Investigate the public measurements."
CRITERION="Cite the source and give a definite answer."
REQUEST=dict(decision="assign",member_id=q.AUTHOR,request_id="measure",version=1,title="Compare samples",
             brief=BRIEF,criterion=CRITERION,subjects=["Replication"])
SENTENCE="Replication recorded the values in execution IDs 1 and 3."


def decide(db,**params):
    return org_research.owner(db,q.NOW,dict(REQUEST,action="research_scope",**params))


def amend(db,revision,**params):
    edit=dict(action="research_scope",decision="amend",member_id=q.AUTHOR,request_id="edit",version=1,
              scope_id=1,scope_revision=revision,reason="Clarify the method.",subjects=["Replication"],
              brief=BRIEF,criterion=CRITERION)
    return org_research.owner(db,q.NOW,dict(edit,**params))


class Approved(TestCase):
    def test_read_only_and_explicit_comparison_are_independent_of_wording(self):
        for text in ("Use two independent runs. Results should agree.",
                     "Compare both figures from the source.", "Repite las mediciones."):
            with self.subTest(brief=text):
                self.assertEqual(org_research._requirement("Review",text,CRITERION,None),{})
                for terms in (trials.EQUAL,trials.OBSERVE,TARGET):
                    rule=org_research._requirement("Review",text,CRITERION,dict(terms,benchmark_minimums={}))
                    self.assertEqual(rule,dict(terms,benchmark_minimums={}))
                    self.assertEqual(org_evidence._rule({"brief":text},True,terms),terms)
                with self.assertRaises(store.Conflict):
                    org_evidence._rule(dict(brief=text,**trials.OBSERVE),True,trials.EQUAL)


    def test_numeric_comparison_uses_each_exact_scalar_or_benchmark_metric(self):
        values=[dict(execution_id=1,output="[0.375]"),dict(execution_id=3,output="[0.5]")]
        for comparator,target,ok in (("gt",0.375,False),("gt",0.25,True),("lt",0.5,False),
                                     ("lte",0.5,True),("gte",0.375,True),("eq",0.375,False)):
            rule=dict(TARGET,comparator=comparator,target=target)
            with self.subTest(rule=rule):
                self.assertEqual(org_evidence._measured(rule,values),ok)
        rule=dict(TARGET,minimum_executions=1,comparator="eq")
        for output in ("[0.375,1]","[0.37500000000000000001]","[true]","[]"):
            self.assertFalse(org_evidence._measured(rule,[dict(execution_id=1,output=output)]))
        self.assertTrue(org_evidence._measured(rule,[dict(execution_id=1,output="[9,10]",benchmark="x",value=0.375)]))
