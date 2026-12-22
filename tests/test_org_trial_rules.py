"""A trial rule is part of the approved assignment, including across upgrades."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import org_compute, org_evidence, org_growth, org_knowledge, org_outcome_costs
from studio import org_quality, org_research, org_reviews, org_sessions, org_store as store
from tests import test_org_evidence as evidence, test_org_quality as q


EQUAL=dict(minimum_executions=2,trial_check="equal_output")
OBSERVE=dict(EQUAL,trial_check="observe")
BRIEF=evidence.TRIAL["verify"]
GENERIC="Report whether the replication succeeded."


class TrialRules(TestCase):
    def setUp(self):
        self.lab=lab=evidence.Evidence()
        self.addCleanup(lab.doCleanups)
        lab.setUp()

    def finish(self,db,job):
        db.execute("UPDATE org_sessions SET started=?,spent=7 WHERE id=?",(q.NOW,job))
        self.lab.fixture.finish(db,job,"[1 yes] "+evidence.TRIAL_RESULT,helpers=0)

    def standing(self,db):
        charges=org_outcome_costs.snapshot(db,q.NOW+30,members=True)[1]["tasks"]
        return (dict(org_growth._at_work(db,q.AUTHOR)).get("verified",0),org_reviews.level(db,q.AUTHOR),
                charges["reported_micros"],charges["outcomes"],charges["per_outcome_micros"])

    def old_gate(self,db,weak_job=None,*,previous="org_freeze_trial_rule"):
        # Simulate a workspace which already completed the previous replay.
        old=db.execute("SELECT sql FROM sqlite_master WHERE name='org_freeze_trial_rule_v5'").fetchone()[0]
        db.execute("DROP TRIGGER org_freeze_trial_rule_v5")
        if weak_job:
            db.execute("UPDATE org_task_provenance SET trial_rule=? WHERE job=?",(json.dumps(OBSERVE),weak_job))
        db.execute(old.replace("org_freeze_trial_rule_v5",previous))

    def test_incomplete_selections_never_reserve_and_mistaken_pass_stays_pending(self):
        with self.lab.write() as db:
            ctx=self.lab.runs(db,repeat="0.5")
            for changes in ({},dict(trial_check="observe"),dict(minimum_executions=2),
                            dict(EQUAL,minimum_executions=1),dict(EQUAL,minimum_executions=True)):
                with self.subTest(choice=changes),self.assertRaises(ValueError):
                    self.lab.trial_task(db,ctx,[1,3],**changes)
            self.assertFalse(db.execute("SELECT 1 FROM org_sessions").fetchone())
            self.assertEqual(org_sessions.reserved(db,q.NOW+10),0)
            for ids in ([2,3],[1,3]):
                job=self.lab.trial_task(db,ctx,ids,**EQUAL)
                self.finish(db,job)
                self.assertEqual(self.lab.fixture.review(db,evidence.trial_vote(job)),"pending")
            self.assertIsNone(org_reviews._proof(db,q.AUTHOR))
            self.assertEqual(self.standing(db),(0,0,140000,0,None))

    def test_unrelated_wording_and_open_negative_observations_remain_eligible(self):
        with self.lab.write() as db:
            for task in (dict(kind="review",verify="Does the supplied copy mention equal output?"),
                         dict(kind="research",verify="Cite the report's conclusion on equal output.")):
                self.assertEqual(org_evidence.prepare(db,{},task),(True,[]))
            ctx=self.lab.runs(db,repeat="0.5")
            target=dict(subject="Replication",test="Did the observations agree?",accept="either")
            job=self.lab.trial_task(db,ctx,[1,3],verify="Describe both executions.",targets=[target],**OBSERVE)
            text="Replication returned 0.375 and 0.5 on execution IDs 1 and 3."
            self.lab.fixture.finish(db,job,"[1 no] "+text,helpers=0)
            vote=q.vote(job,evidence=[dict(target=1,disposition="no",quote=text)])
            self.assertEqual(self.lab.fixture.review(db,vote),"met")
            self.assertTrue(org_reviews._proof(db,q.AUTHOR))

    def test_owner_assignment_keeps_its_requirement_and_failed_launch_leaves_it_open(self):
        with self.lab.write() as db:
            grant=org_research.owner(db,q.NOW,dict(action="research_scope",member_id=q.AUTHOR,decision="assign",
                request_id="trial",version=1,title=q.TASK["title"],brief=q.BRIEF,
                trial_rule=dict(EQUAL,benchmark_minimums={}),criterion=evidence.TRIAL["verify"],subjects=[t["subject"] for t in q.TARGETS]))
            self.assertEqual(org_research.board(db)[0]["trial_rule"],EQUAL)
        store.init(self.lab.db,q.NOW+1)
        with self.lab.write() as db:
            ctx=self.lab.runs(db)
            task=dict(q.TASK,scope_id=grant["scope_id"],scope_revision=1,verify=evidence.TRIAL["verify"])
            with self.assertRaises(store.Conflict):
                self.lab.trial_task(db,ctx,[1,3],**task,**OBSERVE)
            self.assertEqual(org_sessions.reserved(db,q.NOW+10),0)
            job=self.lab.trial_task(db,ctx,[1,3],**task)
            row=db.execute("SELECT trial_rule FROM org_task_provenance WHERE job=?",(job,)).fetchone()
            self.assertEqual(json.loads(row[0]),EQUAL)
            self.assertEqual(org_research.binding(db,job)["trial_rule"],EQUAL)

    def owner(self,db,brief,criterion,*,rule=org_research._UNSET):
        grant=org_research.owner(db,q.NOW,dict(action="research_scope",member_id=q.AUTHOR,decision="assign",
            request_id="trial",version=1,title="Verify replication",brief=brief,criterion=criterion,
            subjects=["Replication"],**({} if rule is org_research._UNSET else dict(trial_rule=rule))))
        return dict(evidence.TRIAL,kind="research",scope_id=grant["scope_id"],scope_revision=1,
                    brief=brief,verify=criterion)

    def test_approved_rule_prevents_downgrade_before_reservation_and_at_review(self):
        with self.lab.write() as db:
            task=self.owner(db,BRIEF,GENERIC,rule=dict(EQUAL,benchmark_minimums={}))
            ctx=self.lab.runs(db,repeat="0.5")
            self.assertEqual(ctx["research_assignment"]["trial_rule"],EQUAL)
            with self.assertRaises(store.Conflict):
                self.lab.trial_task(db,ctx,[1,3],**task,**OBSERVE)
            self.assertEqual(org_sessions.reserved(db,q.NOW+10),0)
            self.assertFalse(db.execute("SELECT 1 FROM org_sessions").fetchone())
            job=self.lab.trial_task(db,ctx,[1,3],**task)
            self.lab.fixture.finish(db,job,"[1 yes] "+evidence.TRIAL_RESULT+" "+q.PAGES[0],helpers=0)
            self.assertEqual(self.lab.fixture.review(db,evidence.trial_vote(job)),"pending")
            self.assertIsNone(org_reviews._proof(db,q.AUTHOR))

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

    def test_count_without_comparison_requires_receipts_even_before_first_compute_job(self):
        count="Use two distinct successful executions from the Studio compute pool."
        for brief,criterion in ((count,GENERIC),(GENERIC,count)):
            task=dict(kind="research",brief=brief,criterion=criterion,**OBSERVE)
            self.assertEqual(org_evidence._rule(task,False),OBSERVE)
            with self.lab.write() as db,self.assertRaises(store.Conflict):
                org_evidence.prepare(db,{},task)
        with self.lab.write() as db:
            task=self.owner(db,count,"Describe both recorded values. Do not require equal outputs.",rule=dict(OBSERVE,benchmark_minimums={}))
            ctx=self.lab.runs(db,repeat="0.5")
            self.assertEqual(ctx["research_assignment"]["trial_rule"],OBSERVE)
            for ids in ([],[1],[1,2]):
                with self.subTest(ids=ids),self.assertRaises(store.Conflict):
                    self.lab.trial_task(db,ctx,ids,**task,minimum_executions=0,trial_check="")
                self.assertEqual(org_sessions.reserved(db,q.NOW+10),0)
            task["targets"]=[dict(subject="Replication",test="Did the observations agree?",accept="either")]
            job=self.lab.trial_task(db,ctx,[1,3],**task,**OBSERVE)
            text="Replication returned 0.375 and 0.5 on execution IDs 1 and 3."
            self.lab.fixture.finish(db,job,"[1 no] "+text+" "+q.PAGES[0],helpers=0)
            vote=q.vote(job,evidence=[dict(target=1,disposition="no",quote=text)])
            self.assertEqual(self.lab.fixture.review(db,vote),"met")
            self.assertTrue(org_reviews._proof(db,q.AUTHOR))

    def test_public_execution_counts_are_not_local_measurement_requests(self):
        public="Read the published report only. Summarize the two executions described by its authors."
        criterion="Cite the reported values using only the published study."
        with self.lab.write() as db:
            task=self.owner(db,public,criterion,rule=None)
            self.assertIsNone(org_research.board(db)[0]["trial_rule"])
            db.execute("UPDATE org_control SET enabled=1")
            ctx,offer=self.lab.fixture.offer(db,q.AUTHOR)
            org_sessions.attach(db,store.member(db,q.AUTHOR),q.NOW+8,ctx,offer)
            self.assertNotIn("evidence_jobs",offer["properties"]["task"]["properties"])
            task["targets"]=[dict(subject="Replication",test="Does the published report give both values?",accept="yes")]
            job=self.lab.trial_task(db,ctx,[],**task)
            text="Replication reported 0.375 and 0.5 in the published study."
            self.lab.fixture.finish(db,job,"[1 yes] "+text+" "+q.PAGES[0],helpers=0)
            vote=q.vote(job,evidence=[dict(target=1,disposition="yes",quote=text)])
            self.assertEqual(self.lab.fixture.review(db,vote),"met")
            self.assertTrue(org_reviews._proof(db,q.AUTHOR))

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

    def test_published_count_used_as_a_local_reproduction_target(self):
        for brief,criterion in (
                ("Reproduce the paper's two executions using the Studio compute pool.",GENERIC),
                ("Reproduce the paper's two executions using the Studio compute pool and add one run as a control.",GENERIC),
                ("The authors reported two executions.","Repeat them locally."),
                ("The study reports four runs.","Require two local runs."),
                ("Re-run the two trials described by the authors.",GENERIC),
                ("The study reports five runs. Reproduce its authors' two executions locally.",GENERIC),
                ("Report the study's four executions and reproduce the paper's two executions locally.",GENERIC),
                ("The authors reported four executions and we need two local executions from the compute pool.",GENERIC),
                ("Summarize four executions from the paper and use two executions from the Studio compute pool.",GENERIC)):
            with self.subTest(brief=brief):
                task=dict(kind="research",brief=brief,criterion=criterion)
                self.assertEqual(org_evidence._rule(task,False,OBSERVE),OBSERVE)
                with self.assertRaises(store.Conflict):
                    org_evidence._rule(dict(task,minimum_executions=1),True,OBSERVE)
        with self.lab.write() as db:
            task=self.owner(db,"Reproduce the paper's two executions using the Studio compute pool.",GENERIC,rule=dict(OBSERVE,benchmark_minimums={}))
            ctx=self.lab.runs(db,repeat="0.5")
            self.assertEqual(ctx["research_assignment"]["trial_rule"],OBSERVE)
            for refs in ([],[1],[1,2]):
                with self.assertRaises(store.Conflict):
                    self.lab.trial_task(db,ctx,refs,**task,minimum_executions=0,trial_check="")
            self.assertEqual(org_sessions.reserved(db,q.NOW+10),0)
            job=self.lab.trial_task(db,ctx,[1,3],**task)
            self.assertEqual(org_research.binding(db,job)["trial_rule"],OBSERVE)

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

    def test_only_the_approved_rule_applies_to_a_multi_part_request(self):
        no="Do not reproduce the four executions locally"
        yes="Reproduce the paper's two executions using the Studio compute pool"
        for brief in (no+" but "+yes,yes+" and "+no,no+". "+yes,yes+"; "+no):
            with self.subTest(brief=brief):
                task=dict(kind="research",brief=brief,verify="Report both observations.")
                self.assertEqual(org_evidence._rule(task,False,OBSERVE),OBSERVE)
                self.assertEqual(org_evidence._rule(dict(task,verify="Outputs must match."),False,EQUAL),EQUAL)
        task=dict(kind="research",brief="The paper reports two executions. "+no+".",
                  verify="Repeat the reported experiments locally.")
        self.assertEqual(org_evidence._rule(task,False,OBSERVE),OBSERVE)
        with self.lab.write() as db:
            self.owner(db,"The paper reports two executions. Do not reproduce the two executions locally.",
                       "Cite the published values only.",rule=None)
            self.assertIsNone(org_research.board(db)[0]["trial_rule"])

    def test_earlier_unlinked_promotion_loses_credit_but_preserves_vote_and_invoice(self):
        with self.lab.write() as db:
            with patch.object(org_evidence,"_rule",return_value={}):
                task=self.owner(db,"Use two distinct successful executions from the Studio compute pool.",GENERIC,rule=dict(OBSERVE,benchmark_minimums={}))
                ctx=self.lab.runs(db)
                sentence="Replication showed 0.375 on each sample."
                task["targets"]=[dict(subject="Replication",test="Were both values reported?",accept="yes")]
                job=self.lab.trial_task(db,ctx,[],**task)
                db.execute("UPDATE org_sessions SET started=?,spent=7 WHERE id=?",(q.NOW,job))
                self.lab.fixture.finish(db,job,"[1 yes] "+sentence+" "+q.PAGES[0],helpers=0)
                vote=q.vote(job,evidence=[dict(target=1,disposition="yes",quote=sentence)])
                self.assertEqual(self.lab.fixture.review(db,vote),"met")
                self.assertTrue(org_reviews._advance(db,store.member(db,q.AUTHOR),self.lab.boss,q.NOW+20,
                                                     org_reviews._proof(db,q.AUTHOR),"Prior review."))
            self.assertEqual(self.standing(db),(1,1,70000,1,70000))
            self.old_gate(db,previous="org_freeze_trial_rule_v2")
        for phase in ("reading","upgrade","restart"):
            if phase!="reading":
                store.init(self.lab.db,q.NOW+30)
            with store.database(self.lab.db) as db:
                db.execute("PRAGMA query_only=ON")
                self.assertEqual(self.standing(db),(0,0,70000,0,None))
                self.assertTrue(org_reviews._evidence(db,q.AUTHOR)["reassessment"])
                self.assertEqual(db.execute("SELECT status FROM org_quality").fetchone()[0],"met")

    def test_amended_brief_increases_the_minimum_and_invalidates_the_first_offer(self):
        with self.lab.write() as db:
            task=self.owner(db,BRIEF,GENERIC,rule=dict(EQUAL,benchmark_minimums={}))
            ctx=self.lab.runs(db)
            brief="Use three distinct executions."
            org_research.owner(db,q.NOW+8,dict(action="research_scope",member_id=q.AUTHOR,decision="amend",
                request_id="amend",version=1,scope_id=task["scope_id"],scope_revision=1,brief=brief,
                criterion=GENERIC,subjects=["Replication"],reason="Require one extra run.",
                trial_rule=dict(EQUAL,minimum_executions=3,benchmark_minimums={})))
            self.assertFalse(org_quality.current(db,ctx,q.NOW+9))
            self.assertEqual(org_research.board(db)[0]["trial_rule"],dict(EQUAL,minimum_executions=3))
            with self.assertRaises(store.Conflict):
                self.lab.trial_task(db,ctx,[1,3],**task,**EQUAL)
            self.assertEqual(org_sessions.reserved(db,q.NOW+10),0)

    def test_legacy_retry_with_new_instructions_must_still_match_the_original_brief(self):
        with self.lab.write() as db:
            with patch.object(org_evidence,"_rule",return_value=OBSERVE):
                task=self.owner(db,BRIEF,GENERIC,rule=dict(EQUAL,benchmark_minimums={}))
                ctx=self.lab.runs(db,repeat="0.5")
                first=self.lab.trial_task(db,ctx,[1,3],**task,**OBSERVE)
                self.lab.fixture.finish(db,first,"[1 yes] "+evidence.TRIAL_RESULT+" "+q.PAGES[0],helpers=0)
                vote=q.vote(first,outcome="revise",evidence=[],complete=False,route="max",cents=12)
                self.assertEqual(self.lab.fixture.review(db,vote),"revise")
            self.old_gate(db)
        store.init(self.lab.db,q.NOW+12)
        with self.lab.write() as db:
            ctx=self.lab.fixture.offer(db,q.AUTHOR)[0]
            retry,=ctx["quality_followup"]
            self.assertEqual((retry["brief"],retry["trial_check"]),(BRIEF,"equal_output"))
            task.update(scope_id=0,scope_revision=0,followup=first,effort="max",brief="Check another source.")
            with self.assertRaises(store.Conflict):
                self.lab.trial_task(db,ctx,[1,3],**task,**OBSERVE)
            self.assertEqual(org_sessions.reserved(db,q.NOW+12),0)
            job=self.lab.trial_task(db,ctx,[1,3],**task,trial_check="")
            self.lab.fixture.finish(db,job,"[1 yes] "+evidence.TRIAL_RESULT+" "+q.PAGES[0],helpers=0)
            self.assertEqual(self.lab.fixture.review(db,evidence.trial_vote(job)),"pending")
            self.assertFalse(org_reviews._proof(db,q.AUTHOR))

    def test_earlier_release_with_approved_condition_rechecks_approved_raise(self):
        with self.lab.write() as db:
            with patch.object(org_evidence,"_rule",return_value=OBSERVE):
                task=self.owner(db,BRIEF,GENERIC,rule=dict(EQUAL,benchmark_minimums={}))
                ctx=self.lab.runs(db,repeat="0.5")
                job=self.lab.trial_task(db,ctx,[1,3],**task,**OBSERVE)
                db.execute("UPDATE org_sessions SET started=?,spent=7 WHERE id=?",(q.NOW,job))
                self.lab.fixture.finish(db,job,"[1 yes] "+evidence.TRIAL_RESULT+" "+q.PAGES[0],helpers=0)
                self.assertEqual(self.lab.fixture.review(db,evidence.trial_vote(job)),"met")
                self.assertTrue(org_reviews._advance(db,store.member(db,q.AUTHOR),self.lab.boss,q.NOW+20,
                                                     org_reviews._proof(db,q.AUTHOR),"Verified."))
            self.assertEqual(self.standing(db),(1,1,70000,1,70000))
            self.old_gate(db)
        with store.database(self.lab.db) as db:
            db.execute("PRAGMA query_only=ON")
            self.assertEqual(self.standing(db),(0,0,70000,0,None))
        for _ in range(2):
            store.init(self.lab.db,q.NOW+30)
            with self.lab.write() as db:
                self.assertEqual(self.standing(db),(0,0,70000,0,None))
                self.assertTrue(org_reviews._evidence(db,q.AUTHOR)["reassessment"])
                self.assertEqual(db.execute("SELECT status FROM org_quality").fetchone()[0],"met")
                self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())

    def test_measurement_survives_proposal_confirmation_and_retry(self):
        lab=self.lab
        task=dict(q.TASK,helpers=0,evidence_jobs=[1,3],**EQUAL)
        with lab.write() as db:
            ctx=lab.runs(db)
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                VALUES(?,1,?,?,'fixture','completed')""",(q.AUTHOR,q.NOW,q.NOW+60)).lastrowid
            member=store.member(db,q.AUTHOR)
            proposal=org_sessions.stage(db,member,turn,q.NOW,ctx,task)
            self.assertEqual(proposal["decision"],"propose")
            ctx=lab.fixture.offer(db,lab.boss)[0]
            self.assertEqual(ctx["research_review"]["trial_rule"],EQUAL)
            grant=org_research.review(db,store.member(db,lab.boss),q.NOW+1,ctx,
                dict(proposal,decision="confirm",subjects=[t["subject"] for t in q.TARGETS],reason="Use both runs.",
                     **EQUAL,benchmark_minimums=dict.fromkeys(org_compute.MEASUREMENTS,0)))
            self.assertEqual(org_sessions.reserved(db,q.NOW+2),0)
        store.init(lab.db,q.NOW+9)
        with lab.write() as db:
            def offer():
                ctx,schema=lab.fixture.offer(db,q.AUTHOR)
                member=store.member(db,q.AUTHOR)
                org_compute.attach(db,member,q.NOW+10,ctx,schema)
                org_sessions.attach(db,member,q.NOW+10,ctx,schema)
                return ctx
            ctx=offer()
            self.assertEqual(ctx["research_assignment"]["trial_rule"],EQUAL)
            task.update(scope_id=grant["scope_id"],scope_revision=grant["scope_revision"])
            for change in (OBSERVE,dict(minimum_executions=1),dict(evidence_jobs=[],minimum_executions=0,trial_check="")):
                choice=dict(task,**change)
                refs=choice.pop("evidence_jobs")
                with self.subTest(change=change),self.assertRaises(store.Conflict):
                    lab.trial_task(db,ctx,refs,**choice)
            self.assertEqual(org_sessions.reserved(db,q.NOW+10),0)
            task.pop("evidence_jobs")
            first=lab.trial_task(db,ctx,[1,3],**task)
            lab.fixture.finish(db,first,helpers=0)
            vote=q.vote(first,outcome="revise",evidence=[],complete=False,route="max",cents=12)
            self.assertEqual(lab.fixture.review(db,vote),"revise")
            task.update(scope_id=0,scope_revision=0,followup=first,effort="max",cents=12,brief="Check another source.")
            ctx=offer()
            with self.assertRaises(store.Conflict):
                lab.trial_task(db,ctx,[1,3],**dict(task,**OBSERVE))
            job=lab.trial_task(db,ctx,[1,3],**task)
            lab.fixture.finish(db,job,helpers=0)
            item,=lab.fixture.offer(db,lab.boss)[0]["quality_inbox"]
            self.assertEqual(item["research_scope"]["trial_rule"],EQUAL)
            self.assertFalse(org_evidence.satisfied(dict(item,**OBSERVE)))
            self.assertEqual(lab.fixture.review(db,q.vote(job)),"met")
            self.assertTrue(org_reviews._proof(db,q.AUTHOR))

    def legacy(self,db,repeat):
        task=self.owner(db,BRIEF,GENERIC,rule=dict(EQUAL,benchmark_minimums={}))
        ctx=self.lab.runs(db,repeat=repeat)
        # Reproduce the old selector and vote, then reopen without the
        # upgrade marker. Leave all executions, receipts and charges intact.
        with patch.object(org_evidence,"_rule",return_value=OBSERVE):
            job=self.lab.trial_task(db,ctx,[1,3],**task,**OBSERVE)
            db.execute("UPDATE org_sessions SET started=?,spent=7 WHERE id=?",(q.NOW,job))
            self.lab.fixture.finish(db,job,"[1 yes] "+evidence.TRIAL_RESULT+" "+q.PAGES[0],helpers=0)
            self.assertEqual(self.lab.fixture.review(db,evidence.trial_vote(job)),"met")
            proof=org_reviews._proof(db,q.AUTHOR)
            self.assertTrue(org_reviews._advance(db,store.member(db,q.AUTHOR),self.lab.boss,q.NOW+20,proof,"Verified."))
        self.assertEqual(self.standing(db),(1,1,70000,1,70000))
        self.old_gate(db)
        return job

    def test_old_unsupported_raise_and_cost_retire_without_rewriting_audit(self):
        audit="""SELECT s.answer,s.spent,t.trial_rule,t.credit,q.status,q.reason,q.reviewed,a.milestone
                 FROM org_sessions s JOIN org_task_provenance t ON s.id=t.job
                 JOIN org_quality q ON q.job=s.id JOIN org_advances a ON a.actor=s.actor"""
        with self.lab.write() as db:
            job=self.legacy(db,"0.5")
            original=db.execute(audit).fetchall()
        for phase in ("read-only","upgrade","reopen"):
            if phase!="read-only":
                store.init(self.lab.db,q.NOW+30)
            with self.subTest(phase=phase),store.database(self.lab.db) as db:
                db.execute("PRAGMA query_only=ON")
                self.assertEqual(self.standing(db),(0,0,70000,0,None))
                self.assertEqual(db.execute(audit).fetchall(),original)
                self.assertTrue(org_evidence.route_held(db,job))
                self.assertTrue(org_reviews._evidence(db,q.AUTHOR)["reassessment"])
                self.assertEqual(org_sessions.cards(db,q.NOW+30)[0]["quality"]["status"],"unscored")

    def test_old_equal_results_keep_their_award_until_withdrawal(self):
        with self.lab.write() as db:
            self.legacy(db,"0.375")
        with self.lab.write() as db:
            org_quality.install(db)
            self.assertEqual(self.standing(db),(1,1,70000,1,70000))
            note=db.execute("SELECT note FROM org_compute WHERE id=1").fetchone()[0]
            org_knowledge.withdraw(db,note,now=q.NOW+40)
        store.init(self.lab.db,q.NOW+41)
        with self.lab.write() as db:
            self.assertEqual(self.standing(db),(0,0,70000,0,None))

    def test_old_queued_downgrade_is_held_before_dispatch(self):
        with self.lab.write() as db:
            task=self.owner(db,BRIEF,GENERIC,rule=dict(EQUAL,benchmark_minimums={}))
            ctx=self.lab.runs(db)
            job=self.lab.trial_task(db,ctx,[1,3],**task,**EQUAL)
            self.old_gate(db,job)
            self.assertTrue(org_evidence.route_held(db,job))
        store.init(self.lab.db,q.NOW+15)
        with self.lab.write() as db:
            self.assertTrue(org_evidence.route_held(db,job))
            db.execute("DROP TABLE org_review_keys")
            org_evidence.upgrade_claims(db)
            self.assertTrue(org_evidence.route_held(db,job))
