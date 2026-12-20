"""Owner-approved, versioned compute requirements and legacy award revalidation."""
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import org_evidence, org_knowledge, org_quality, org_research, org_reviews, org_sessions, org_store as store
from tests import test_org_quality as q, test_org_trial_rules as trials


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
    def setUp(self):
        self.f=f=trials.TrialRules()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.lab=f.lab

    def task(self,db,rule=TARGET,**changes):
        grant=decide(db,trial_rule=rule,**changes)
        return dict(kind="research",scope_id=grant["scope_id"],scope_revision=grant["scope_revision"],
                    brief=changes.get("brief",BRIEF),verify=changes.get("criterion",CRITERION),
                    targets=[dict(subject="Replication",test="Did the samples satisfy the test?",accept="either")])

    def finish(self,db,job,result="yes"):
        db.execute("UPDATE org_sessions SET started=?,spent=7 WHERE id=?",(q.NOW,job))
        self.lab.fixture.finish(db,job,f"[1 {result}] {SENTENCE} "+q.PAGES[0],helpers=0)
        return q.vote(job,evidence=[dict(target=1,disposition=result,quote=SENTENCE)])

    def test_owner_rejects_partial_and_incompatible_requirements_at_intake(self):
        with self.lab.write() as db:
            for rule in (None,{},dict(TARGET,minimum_executions=True),dict(TARGET,minimum_executions=9),
                         dict(trials.EQUAL,minimum_executions=1),dict(TARGET,target=True),
                         dict(TARGET,target="0.375"),dict(TARGET,target=float("inf")),dict(TARGET,target=2**53),
                         dict(TARGET,comparator=""),dict(TARGET,other="x"),dict(TARGET,trial_check="observe"),
                         dict(trials.OBSERVE,trial_check="target")):
                with self.subTest(rule=rule),self.assertRaises(org_evidence.TrialRuleError):
                    decide(db,trial_rule=rule)
            for phrase in ("Use two distinct executions with matching outputs.",
                           "Use two distinct executions. Both outputs must be the same.",
                           "Collect three separate runs. Results must agree."):
                with self.subTest(brief=phrase),self.assertRaises(org_evidence.TrialRuleError):
                    decide(db,trial_rule=trials.OBSERVE,brief=phrase)
            self.assertFalse(org_research.board(db))
            self.assertEqual(org_sessions.reserved(db,q.NOW),0)

    def test_ambiguous_local_comparison_needs_an_owner_choice(self):
        with self.lab.write() as db:
            for phrase in ("Re-run the benchmark locally.",
                           "Replicate the result twice.",
                           "Repeat twice and require exact hashes.",
                           "Collect two fresh runs and check for agreement within tolerance.",
                           "Run the simulation twice and confirm consistent readings.",
                           "Use two independent runs. Each must be below the limit."):
                with self.subTest(brief=phrase),self.assertRaises(org_evidence.TrialRuleError):
                    decide(db,brief=phrase)
            self.task(db,brief=phrase)
            card,=org_research.board(db)
            self.assertEqual(card["trial_rule"],TARGET)
            self.assertTrue(card["trial_approved"])

    def test_public_reading_and_a_separate_local_count_remain_distinct(self):
        for phrase in ("Read the published account of four independent runs.",
                       "Compare the authors' published measurements.",
                       "Compare the public report of four runs.",
                       "Use the public report of two clinical trials.",
                       "Do not run anything locally. Use published measurements."):
            task=dict(kind="research",brief=phrase,verify=CRITERION)
            with self.subTest(brief=phrase):
                self.assertEqual(org_evidence._rule(task,False),{})
                task["verify"]="Use two independent runs on the public data set."
                self.assertEqual(org_evidence._rule(task,False),trials.OBSERVE)
        for phrase in ("Report whether both returned the same output.",
                       "Do not require the outputs to be identical.",
                       "No matching outputs required."):
            task=dict(kind="research",brief="Obtain two fresh runs.",verify=phrase)
            self.assertEqual(org_evidence._rule(task,False),trials.OBSERVE)

    def test_plain_run_count_keeps_minimum_without_an_available_pool(self):
        for phrase in ("Use two independent runs.","Conduct two separate runs.",
                       "Collect two fresh trials.","Obtain both completed runs.",
                       "Use two independent runs to document the published result."):
            task=dict(kind="research",brief=phrase,verify=CRITERION)
            with self.subTest(brief=phrase),self.lab.write() as db:
                self.assertEqual(org_evidence._rule(task,False),trials.OBSERVE)
                with self.assertRaises(store.Conflict):
                    org_evidence.prepare(db,{},task)
                self.assertEqual(org_sessions.reserved(db,q.NOW),0)

    def test_comparison_and_repetition_count_survive_paraphrased_requirements(self):
        for phrase in ("Run the simulation three times. Require matching outputs.",
                       "Collect three independent measurements. Only the same value is acceptable.",
                       "Conduct three fresh runs. The results must be identical."):
            task=dict(kind="research",brief=phrase,verify=CRITERION)
            with self.subTest(brief=phrase):
                self.assertEqual(org_evidence._rule(task,False),dict(trials.EQUAL,minimum_executions=3))
                with self.assertRaises(store.Conflict):
                    org_evidence._rule(dict(task,**trials.EQUAL),True)

    def test_explicit_target_binds_launch_review_credit_and_withdrawal(self):
        with self.lab.write() as db:
            task=self.task(db)
        store.init(self.lab.db,q.NOW+1)
        with self.lab.write() as db:
            context=self.lab.runs(db,repeat="0.5")
            self.assertEqual(context["research_assignment"]["trial_rule"],TARGET)
            for refs,change in (([],{}),([1],{}),([1,2],{}),([1,3],trials.OBSERVE),([1,3],trials.EQUAL),
                                ([1,3],dict(minimum_executions=1)),([1,3],dict(target=0.1)),
                                ([1,3],dict(comparator="lt"))):
                with self.subTest(refs=refs,change=change),self.assertRaises(store.Conflict):
                    self.lab.trial_task(db,context,refs,**task,**change)
            self.assertEqual(org_sessions.reserved(db,q.NOW+10),0)
            self.assertFalse(db.execute("SELECT 1 FROM org_sessions").fetchone())
            job=self.lab.trial_task(db,context,[2,3],**task,trial_check="",minimum_executions=0)
            row=db.execute("SELECT * FROM org_sessions WHERE id=?",(job,)).fetchone()
            assignment=org_quality.assignment(db,row)
            self.assertIn(">= 0.375",assignment["brief"])
            self.assertIn(">= 0.375",assignment["outcome"]["input"])
            vote=self.finish(db,job)
        store.init(self.lab.db,q.NOW+11)
        with self.lab.write() as db:
            item,=self.lab.fixture.offer(db,self.lab.boss)[0]["quality_inbox"]
            self.assertEqual(org_evidence.rule_fields(item),TARGET)
            self.assertEqual(item["research_scope"]["trial_rule"],TARGET)
            self.assertFalse(org_evidence.satisfied(dict(item,target=0)))
            self.assertTrue(org_evidence.satisfied(item))
            self.assertEqual(self.lab.fixture.review(db,vote),"met")
            card,=org_sessions.cards(db,q.NOW+20)
            self.assertTrue(card["quality"]["credit"])
            self.assertEqual(card["research_scope"]["trial_rule"],TARGET)
            self.assertEqual(self.f.standing(db),(1,0,70000,1,70000))
            note=db.execute("SELECT note FROM org_compute WHERE id=1").fetchone()[0]
            org_knowledge.withdraw(db,note,now=q.NOW+25)
        store.init(self.lab.db,q.NOW+30)
        with self.lab.write() as db:
            self.assertEqual(self.f.standing(db),(0,0,70000,0,None))
            self.assertEqual(db.execute("SELECT status FROM org_quality").fetchone()[0],"met")

    def test_owner_choice_survives_old_clients_and_requires_a_deliberate_replacement(self):
        with self.lab.write() as db:
            self.task(db)
            context=self.lab.runs(db)
            for rule in (None,trials.OBSERVE,dict(TARGET,target=0),dict(TARGET,minimum_executions=1)):
                with self.subTest(rule=rule),self.assertRaises(org_evidence.TrialRuleError):
                    amend(db,1,trial_rule=rule)
            amend(db,1,criterion="Provide a cited answer.")
            self.assertFalse(org_quality.current(db,context,q.NOW+9))
            self.assertEqual(org_research.board(db)[0]["trial_rule"],TARGET)
            amend(db,2,criterion="Allow different values.",trial_rule=trials.OBSERVE)
            self.assertEqual(org_research.board(db)[0]["trial_rule"],trials.OBSERVE)
            amend(db,3,criterion="Use public sources alone.",trial_rule=None)
            self.assertNotIn("trial_rule",org_research.board(db)[0])
            records=db.execute("SELECT trial_rule,trial_approved FROM org_research_versions ORDER BY revision")
            self.assertEqual([(json.loads(rule),flag) for rule,flag in records],
                             [(TARGET,1),(TARGET,1),(trials.OBSERVE,1),({},0)])

    def test_independent_proposal_can_be_confirmed_with_a_stronger_owner_measurement(self):
        with self.lab.write() as db:
            context=self.lab.runs(db)
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                VALUES(?,1,?,?,'fixture','completed')""",(q.AUTHOR,q.NOW,q.NOW+60)).lastrowid
            proposal=org_sessions.stage(db,store.member(db,q.AUTHOR),turn,q.NOW,context,
                dict(q.TASK,helpers=0,evidence_jobs=[1,3],**trials.OBSERVE))
            self.assertEqual(proposal["decision"],"propose")
            self.assertEqual(org_research.board(db)[0]["trial_rule"],trials.OBSERVE)
            owner=dict(action="research_scope",member_id=q.AUTHOR,request_id="review",version=1,
                       subjects=[t["subject"] for t in q.TARGETS],reason="Check the measured values.")
            owner.update(proposal,decision="confirm")
            with self.assertRaises(org_evidence.TrialRuleError):
                org_research.owner(db,q.NOW,dict(owner,trial_rule=dict(TARGET,minimum_executions=1)))
            org_research.owner(db,q.NOW,dict(owner,trial_rule=TARGET))
            item,=org_research.board(db)
            self.assertEqual((item["scope_revision"],item["trial_rule"],item["trial_approved"]),(2,TARGET,True))
            self.assertEqual(org_sessions.reserved(db,q.NOW+10),0)

    def test_unclear_legacy_assignment_waits_for_owner_amendment(self):
        with self.lab.write() as db:
            brief="Use two independent runs. Results must agree within tolerance."
            with patch.object(org_evidence,"_rule",return_value=trials.OBSERVE):
                task=self.f.owner(db,brief,CRITERION)
            self.assertIn("trial_rule_error",org_research.board(db)[0])
            context=self.lab.runs(db)
            with self.assertRaises(store.Conflict):
                self.lab.trial_task(db,context,[1,3],**task)
            self.assertEqual(org_sessions.reserved(db,q.NOW+10),0)
            amend(db,1,brief=brief,trial_rule=trials.EQUAL)
            self.assertFalse(org_quality.current(db,context,q.NOW+9))
            self.assertNotIn("trial_rule_error",org_research.board(db)[0])

    def test_failed_comparison_cannot_be_overturned_by_a_positive_vote(self):
        with self.lab.write() as db:
            task=self.task(db,dict(TARGET,comparator="gt"))
            context=self.lab.runs(db,repeat="0.5")
            job=self.lab.trial_task(db,context,[1,3],**task,trial_check="target")
            vote=self.finish(db,job)
            self.assertEqual(self.lab.fixture.review(db,vote),"pending")
            self.assertEqual(self.f.standing(db),(0,0,70000,0,None))

    def test_intentional_negative_keeps_credit_after_reopen(self):
        with self.lab.write() as db:
            task=self.task(
                db,trials.OBSERVE,brief="Use two distinct executions. Do not require matching outputs.")
            context=self.lab.runs(db,repeat="0.5")
            job=self.lab.trial_task(db,context,[1,3],**task)
            self.assertEqual(self.lab.fixture.review(db,self.finish(db,job,"no")),"met")
        store.init(self.lab.db,q.NOW+12)
        with self.lab.write() as db:
            self.assertEqual(self.f.standing(db),(1,0,70000,1,70000))

    def test_target_retry_keeps_original_comparator_and_approvals(self):
        with self.lab.write() as db:
            task=self.task(db)
            context=self.lab.runs(db)
            job=self.lab.trial_task(db,context,[1,3],**task)
            self.finish(db,job)
            vote=q.vote(job,outcome="revise",complete=False,evidence=[],route="max",cents=12)
            self.assertEqual(self.lab.fixture.review(db,vote),"revise")
        store.init(self.lab.db,q.NOW+11)
        with self.lab.write() as db:
            context=self.lab.fixture.offer(db,q.AUTHOR)[0]
            retry,=context["quality_followup"]
            self.assertEqual(org_evidence.rule_fields(retry),TARGET)
            task.update(scope_id=0,scope_revision=0,followup=job,effort="max",brief="Check another source.")
            with self.assertRaises(store.Conflict):
                self.lab.trial_task(db,context,[1,3],**task,trial_check="observe")
            with self.assertRaises(store.Conflict):
                self.lab.trial_task(db,context,[1,3],**task,trial_check="target",target=0.25)
            second=self.lab.trial_task(db,context,[1,3],**task,trial_check="target")
            self.assertEqual(org_research.binding(db,second)["trial_rule"],TARGET)
            self.assertEqual(self.lab.fixture.review(db,self.finish(db,second)),"met")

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

    def test_v4_replay_retires_bad_credit_before_writes_and_preserves_audit(self):
        with self.lab.write() as db,patch.object(org_evidence,"_rule",return_value=trials.OBSERVE):
            task=self.f.owner(db,"Use two distinct executions with matching outputs.",trials.GENERIC)
            context=self.lab.runs(db,repeat="0.5")
            job=self.lab.trial_task(db,context,[1,3],**task)
            self.assertEqual(self.lab.fixture.review(db,self.finish(db,job)),"met")
            self.assertTrue(org_reviews._advance(db,store.member(db,q.AUTHOR),self.lab.boss,q.NOW+20,
                                                org_reviews._proof(db,q.AUTHOR),"Original review."))
            self.assertEqual(self.f.standing(db),(1,1,70000,1,70000))
            db.execute("DROP TRIGGER org_freeze_research_trial_v1")
            audit="""SELECT q.status,q.reason,q.reviewed,s.spent,p.credit,p.trial_rule,v.trial_rule
                FROM org_sessions s JOIN org_quality q ON q.job=s.id JOIN org_task_provenance p ON p.job=s.id
                JOIN org_research_versions v ON v.revision=1"""
            original=db.execute(audit).fetchall()
        for phase in ("read","upgrade","reopen"):
            if phase!="read":
                store.init(self.lab.db,q.NOW+30)
            with self.subTest(phase=phase),store.database(self.lab.db) as db:
                db.execute("PRAGMA query_only=ON")
                self.assertEqual(self.f.standing(db),(0,0,70000,0,None))
                self.assertEqual(db.execute(audit).fetchall(),original)
                self.assertTrue(org_reviews._evidence(db,q.AUTHOR)["reassessment"])

    def test_pending_legacy_vote_can_use_the_existing_pair_when_it_proves_equality(self):
        with self.lab.write() as db,patch.object(org_evidence,"_rule",return_value=trials.OBSERVE):
            task=self.f.owner(db,"Use two distinct executions. Both outputs must be the same.",trials.GENERIC)
            context=self.lab.runs(db)
            job=self.lab.trial_task(db,context,[1,3],**task)
            vote=self.finish(db,job)
            db.execute("DROP TRIGGER org_freeze_research_trial_v1")
        store.init(self.lab.db,q.NOW+30)
        with self.lab.write() as db:
            item,=self.lab.fixture.offer(db,self.lab.boss)[0]["quality_inbox"]
            self.assertEqual(org_evidence.rule_fields(item),trials.EQUAL)
            self.assertEqual(self.lab.fixture.review(db,vote),"met")
            self.assertEqual(self.f.standing(db),(1,0,70000,1,70000))
            old,=db.execute("SELECT trial_rule FROM org_task_provenance").fetchone()
            self.assertEqual(json.loads(old),trials.OBSERVE)


class OwnerRequests(TestCase):
    def test_research_api_preserves_owner_choice_and_editable_error(self):
        from tests import test_cloud_portal_requests as portal
        f=portal.PortalRequests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        payload=dict(REQUEST,brief="Run the benchmark locally.")
        f.service.identity.validate.return_value=SimpleNamespace(role="viewer")
        f.post("research-scope",dict(payload,trial_rule=TARGET),403)
        f.service.identity.validate.return_value=f.owner
        self.assertEqual(f.post("research-scope",payload,400)["code"],"trial_rule")
        payload["trial_rule"]=TARGET
        saved=f.post("research-scope",payload)
        self.assertEqual(f.post("research-scope",payload),saved)
        f.post("research-scope",dict(payload,trial_rule=dict(TARGET,target=1)),409)
        item,=f.client.get(portal.API+"briefing").json()["research"]
        self.assertEqual(item["trial_rule"],TARGET)
        self.assertTrue(item["trial_approved"])
