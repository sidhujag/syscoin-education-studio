"""Offline assignment, evidence, retry, promotion and withdrawal checks."""
from copy import deepcopy
from itertools import count
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as N
from unittest import TestCase

from studio import cloud_agents, cloud_provider, model, org_brain, org_capacity, org_coding
from studio import org_evidence, org_growth, org_knowledge, org_lineage, org_quality, org_research, org_reviews
from studio import org_sessions, org_store as store
from tests.test_org_reviews import assess, packet, submit


NOW=1_800_000_000
ASTRA="gpt-6.3-astra"
AUTHOR="protocol-research"
TARGETS=[
    dict(subject=subject,test="Does the client implement the public RPC method?",accept="either")
    for subject in ("Red","Blue","Green","Amber")]
BRIEF="Compare these four public clients against their documented interfaces. Include the version of each."
CRITERION="Give a sourced, definite finding on the method for each of Red, Blue, Green and Amber."
TASK=dict(kind="research",title="Check method support",brief=BRIEF,helpers=1,cents=20,
          verify=CRITERION,targets=TARGETS)
RESULT="""[1 yes] Red v12 returned a block hash.
[2 no] Blue v7 returned method not found.
[3 yes] Green v4 returned an empty block.
[4 no] Amber v9 reports this operation unsupported."""
EVIDENCE=[dict(target=n,disposition="yes" if n in (1,3) else "no",quote=body.split("] ")[1])
          for n,body in enumerate(RESULT.splitlines(),1)]


PAGES=[f"https://{t['subject'].lower()}.example/guide" for t in TARGETS]
REPORT="\n".join(line+" "+url for line,url in zip(RESULT.splitlines(),PAGES,strict=True))
HELPER="[1 yes] Red independently documented method X against v12. "+PAGES[0]
SESSIONS=count(1)


def observed(text=REPORT,*,pages=PAGES,helper=HELPER,child_url=PAGES[0],child_status="completed",
             root_type="open_page",phase="final_answer",child_turn="child",web=True,session_id=None,targets=TARGETS):
    """Drive the real SDK-shaped turn, item and helper collector."""
    session_id=session_id or f"history-{next(SESSIONS)}"
    def listing(records):
        return N(list=lambda *a,**kw:N(data=records,has_more=False))
    def turn(name,agent=None):
        return N(id=name,session_id=session_id,subagent_id=agent,status="completed",created_at=1)
    def message(tid,content,stage):
        return N(id=tid,type="message",turn_id=tid,role="assistant",phase=stage,status="completed",
                 output_text=content)
    def page(name,tid,url,action,state="completed"):
        return N(type="web_search_call",id=name,turn_id=tid,status=state,action=N(type=action,url=url))
    root=[message("root",text,"final_answer")]
    root.extend(page(str(i),"root",url,root_type) for i,url in enumerate(pages))
    agents=listing([N(id="guest",session_id=session_id)])
    agents.turns=listing([turn("child","guest")])
    agents.items=listing([message("child",helper,phase),page("guest_page",child_turn,child_url,"find_in_page",child_status)])
    session=N(id=session_id,metadata={"studio_request":"receipt"},status="idle",
              spend_control=N(limit=20,consumed=7),
              agent=N(tools=[N(type=k,store_id="local-"+k) for k in ("memory","history")]))
    api=N(retrieve=lambda _:session,turns=listing([turn("root")]),items=listing(root),subagents=agents)
    return cloud_agents.observe(api,dict(TASK,targets=targets,session=session_id,nonce="receipt",memory="",history="",
                                 kind="research" if web else "review"),cancel=False)


def vote(job,**changes):
    return {**dict(task_id=job,outcome="met",reason="Each answer gives a version and an observed response.",
                   complete=True,evidence=deepcopy(EVIDENCE),route="",cents=0),**changes}


def passed(session):
    return dict(status="pass",session_id=session,outcome_id="outcome",turn_id="root",
                evaluations=[dict(id="evaluation",turn_id="root",iteration=1,status="completed",verdict="pass")])


def assigned(db,actor=AUTHOR,*,criterion=CRITERION,required=("Red","Blue","Green","Amber")):
    """The assigner names the four clients before seeing the author's test plan."""
    prior=org_research._pending(db,actor)
    if prior:
        return dict(scope_id=prior["id"],scope_revision=prior["revision"])
    grant=org_research.owner(db,NOW,dict(action="research_scope",member_id=actor,decision="assign",
        request_id="fixture",version=1,title=TASK["title"],brief=BRIEF,criterion=criterion,subjects=list(required),trial_rule=None))
    return {k:grant[k] for k in ("scope_id","scope_revision")}


class Quality(TestCase):
    def setUp(self):
        self.path=Path(self.enterContext(TemporaryDirectory()))/"local.db"
        store.init(self.path,NOW)
        with store.database(self.path,write=True) as db:
            org_capacity.start(db,4,NOW,deployment="local",ceiling=4)
            self.configure(db,ASTRA)
            self.boss=store.member(db,AUTHOR)["parent_id"]

    def configure(self,db,model_name):
        policy=org_sessions.policy(db)
        org_sessions.configure(db,NOW,dict(revision=policy["revision"] if policy else 0,daily=1000,
            key_revision=1,model=model_name,confirm_spend=True),model=model_name,key_revision=1)

    def offer(self,db,actor):
        who=store.member(db,actor)
        context,schema,_=org_brain.prepare(db,who,{},NOW+2)
        org_sessions.attach(db,who,NOW+2,context,schema)
        org_quality.offer(db,who,NOW+2,context,schema,org_lineage.Inputs())
        return context,schema

    def launch(self,db,actor=AUTHOR,choice=TASK,prior=None,*,assignment=None):
        task=dict(choice)
        if not prior and task["kind"]=="research" and task.get("verify") and not task.get("followup"):
            task.update(assigned(db,actor,**(assignment or {})))
        context,schema=prior or self.offer(db,actor)
        if "research_assignment" in context:
            task.setdefault("scope_id",0)
            task.setdefault("scope_revision",0)
        fields=schema["properties"]["task"]
        if "effort" in fields["properties"]:
            task.setdefault("effort","")
        if "followup" in fields["properties"]:
            task.setdefault("followup",0)
        self.assertTrue(model._matches(task,fields))
        cloud_provider._strict(deepcopy(fields))
        key=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
            VALUES(?,1,?,?,'fixture','completed')""",(actor,NOW,NOW+60)).lastrowid
        org_sessions.stage(db,store.member(db,actor),key,NOW,context,task)
        return db.execute("SELECT id FROM org_sessions WHERE turn=?",(key,)).fetchone()[0]

    def finish(self,db,job,answer=None,helpers=1,*,evaluated=True,history=None):
        session=f"synthetic-{job}"
        row=db.execute("SELECT * FROM org_sessions WHERE id=?",(job,)).fetchone()
        if history is None and row["kind"]=="research" and row["verify"]:
            history=observed(REPORT if answer is None else answer,session_id=session,
                             targets=org_quality.assignment(db,row)["targets"],helper=HELPER if helpers else "")
        if history is not None:
            self.assertEqual(history.state,"completed")
            answer,helpers,session=history.text,history.helpers,history.session
            org_evidence.save(db,job,history.evidence)
        elif answer is None:
            answer=RESULT
        db.execute("UPDATE org_sessions SET state='completed',answer=?,helper_count=?,updated=?,session=? WHERE id=?",
                   (answer,helpers,NOW+1,session,job))
        row=db.execute("SELECT * FROM org_sessions WHERE id=?",(job,)).fetchone()
        if evaluated:
            org_quality.save_assessment(db,dict(row,**org_quality.assignment(db,row)),passed(session))
        org_sessions.finish(db,row,NOW+1,"completed",answer)
        return db.execute("SELECT note FROM org_sessions WHERE id=?",(job,)).fetchone()[0]

    def review(self,db,decision,actor=None):
        boss=actor or self.boss
        context,schema=self.offer(db,boss)
        fields=schema["properties"]["quality"]
        cloud_provider._strict(deepcopy(fields))
        self.assertTrue(model._matches(decision,fields))
        if decision["task_id"]:
            self.assertIn(decision["task_id"],{row["task_id"] for row in context["quality_inbox"]})
        org_quality.review(db,store.member(db,boss),NOW+3,context,decision)
        if decision["task_id"]:
            return db.execute("SELECT status FROM org_quality WHERE job=?",(decision["task_id"],)).fetchone()[0]

    def test_unscored_old_and_new_helper_work_remains_available_without_credit(self):
        with store.database(self.path,write=True) as db:
            job=self.launch(db,choice=dict(TASK,verify="",targets=[]))
            self.finish(db,job,"Only Red returned a block.")
            # Existing workspaces may already have legacy review rows.
            db.execute("INSERT INTO org_quality(job,reviewer,status,created) VALUES(?,?,'pending',?)",
                       (job,self.boss,NOW))
            context,_=self.offer(db,self.boss)
            self.assertNotIn("quality_inbox",context)
            original=vote(job,evidence="Only Red returned a block.")
            org_quality.review(db,store.member(db,self.boss),NOW+3,context,original)
            db.execute("UPDATE org_quality SET status='met'")
            org_growth._record(db,NOW,AUTHOR,"verified",job,"Old review","Old note")
            self.assertFalse(org_reviews._evidence(db,AUTHOR)["milestone"])
            self.assertNotIn("verified",dict(org_growth._at_work(db,AUTHOR)))
            card,=org_sessions.cards(db,NOW+4)
            self.assertEqual((card["quality"]["status"],card["answer"]),("unscored","Only Red returned a block."))

    def test_each_model_and_manager_can_submit_public_tests_and_earn_independent_credit(self):
        for name,actor in ((ASTRA,AUTHOR),("other-model","protocol"),(ASTRA+"-2026-12-11","engineering")):
            with self.subTest(model=name,actor=actor),store.database(self.path,write=True) as db:
                self.configure(db,name)
                boss=store.member(db,actor)["parent_id"]
                job=self.launch(db,actor)
                row=db.execute("SELECT * FROM org_sessions WHERE id=?",(job,)).fetchone()
                launch=cloud_agents.plan(dict(row,**org_quality.assignment(db,row),history="",memory=""))
                self.assertEqual(launch["input"],BRIEF)
                self.assertIn(CRITERION,launch["agent"]["instructions"])
                self.assertIn("Amber",launch["agent"]["instructions"])
                self.finish(db,job)
                context,_=self.offer(db,boss)
                rec,=context["quality_inbox"]
                self.assertEqual((rec["brief"],rec["criterion"],rec["targets"],rec["result"]),
                                 (BRIEF,CRITERION,TARGETS,REPORT))
                self.assertEqual(self.review(db,vote(job),boss),"met")
                self.assertEqual(org_reviews._evidence(db,actor)["proof"]["kind"],"verified")
                self.assertNotIn("quality_inbox",self.offer(db,boss)[0])
                self.assertNotIn(BRIEF,str(org_sessions.cards(db,NOW+4)))
                self.assertNotIn(BRIEF,str(self.offer(db,"marketing")[0]))
                self.assertEqual(dict(org_growth._at_work(db,actor)),{"verified":1})
                receipt=db.execute("SELECT evidence FROM org_task_tests WHERE job=?",(job,)).fetchone()[0]
                self.assertNotIn("Amber",receipt)
                for entry,source in zip(json.loads(receipt),EVIDENCE,strict=True):
                    self.assertEqual(REPORT[entry["start"]:entry["end"]],source["quote"])

    def test_plan_validation_and_single_member_scoring_are_independent_of_effort(self):
        with store.database(self.path,write=True) as db:
            for changes in (dict(targets=[]),dict(verify=" "),dict(targets=TARGETS*3),
                            dict(targets=[TARGETS[0],dict(TARGETS[0],subject=" ＲＥＤ ")]),
                            dict(targets=[dict(TARGETS[0],test=" ")]),dict(targets=[],verify="",effort="max")):
                with self.subTest(changes=changes),self.assertRaises(ValueError):
                    self.launch(db,choice={**TASK,**changes})
            self.assertEqual(db.execute("SELECT count(*) FROM org_sessions").fetchone()[0],0)
            job=self.launch(db,choice=dict(TASK,helpers=0))
            self.finish(db,job,helpers=0)
            self.assertEqual(self.review(db,vote(job)),"met")

    def test_one_client_and_misassigned_or_unconfirmed_excerpts_do_not_satisfy_the_brief(self):
        with store.database(self.path,write=True) as db:
            job=self.launch(db)
            self.finish(db,job,REPORT.splitlines()[0])
            for attempted in (EVIDENCE[:1],EVIDENCE,[dict(EVIDENCE[0],target=i) for i in range(1,5)]):
                self.assertEqual(self.review(db,vote(job,evidence=attempted)),"pending")
            self.assertIsNone(org_reviews._proof(db,AUTHOR))
            self.assertEqual(self.review(db,vote(job,outcome="uncertain",complete=False,
                                                 evidence=EVIDENCE[:1],reason="Three clients are missing.")),"uncertain")
            card,=org_sessions.cards(db,NOW+4)
            self.assertEqual((card["quality"]["targets"],card["quality"]["unknown"]),(4,3))
            self.assertIsNone(org_reviews._proof(db,AUTHOR))

    def test_missing_unbound_and_incomplete_provider_checks_cannot_be_approved(self):
        with store.database(self.path,write=True) as db:
            task=self.launch(db)
            self.finish(db,task,evaluated=False)
            session=f"synthetic-{task}"
            assessment=passed(session)
            record=assessment["evaluations"][0]
            for receipt in ({},passed("different-session"),dict(assessment,turn_id="not-terminal"),
                            dict(assessment,evaluations=[]),dict(assessment,outcome_id=""),
                            dict(assessment,evaluations=[dict(record,status="queued")]),
                            dict(assessment,evaluations=[dict(record,verdict="needs_revision")])):
                db.execute("UPDATE org_task_outcomes SET receipt=? WHERE job=?",(json.dumps(receipt),task))
                self.assertEqual(self.review(db,vote(task)),"pending")
                self.assertFalse(org_reviews._proof(db,AUTHOR))
            db.execute("UPDATE org_task_outcomes SET receipt=? WHERE job=?",(json.dumps(assessment),task))
            self.assertEqual(self.review(db,vote(task)),"met")

    def test_unknown_mismatch_conflicting_duplicate_and_insufficient_helpers(self):
        with store.database(self.path,write=True) as db:
            variants=[
                (REPORT.replace("[2 no]","[2 unknown]"),1,TARGETS),
                (REPORT+"\n[2 yes] This disagrees with the earlier line.",1,TARGETS),
                (REPORT,0,TARGETS),
                (REPORT,1,[dict(t,accept="yes") for t in TARGETS])]
            for answer,helpers,targets in variants:
                job=self.launch(db,choice=dict(TASK,targets=targets))
                self.finish(db,job,answer,helpers=helpers)
                self.assertEqual(self.review(db,vote(job)),"pending")
                self.assertIsNone(org_reviews._proof(db,AUTHOR))
            job=self.launch(db)
            self.finish(db,job)
            for attempted in (vote(job,complete=False),vote(job,evidence=EVIDENCE[:-1]),
                              vote(job,evidence=[*EVIDENCE[:-1],dict(EVIDENCE[3],quote=EVIDENCE[0]["quote"])]),
                              vote(job,evidence=[*EVIDENCE[:-1],dict(EVIDENCE[3],target=1)]),
                              vote(job,evidence=[*EVIDENCE[:-1],dict(EVIDENCE[3],quote="Absent observation.")])):
                # The first page may have earlier deferred work.
                if job not in {r["task_id"] for r in self.offer(db,self.boss)[0]["quality_inbox"]}:
                    self.review(db,vote(0,outcome="",evidence=[],complete=False))
                self.assertEqual(self.review(db,attempted),"pending")
                self.assertIsNone(org_reviews._proof(db,AUTHOR))

    def test_current_supervisor_only_and_no_self_awards(self):
        with store.database(self.path,write=True) as db:
            job=self.launch(db)
            self.finish(db,job)
            context,_=self.offer(db,self.boss)
            org_quality.review(db,store.member(db,"engineering"),NOW+3,context,vote(job))
            self.assertIsNone(org_reviews._proof(db,AUTHOR))
            new=store.retire(db,NOW+4,store.member(db,self.boss),"Transfer reports.",True,owner=True)
            self.assertFalse(org_quality.current(db,context,NOW+5))
            self.assertEqual(self.review(db,vote(job),new),"met")
            job=self.launch(db,"coordinator")
            self.finish(db,job)
            self.assertEqual(self.review(db,vote(job),"coordinator"),"unscored")
            self.assertIsNone(org_reviews._proof(db,"coordinator"))
            self.assertNotIn("quality_inbox",self.offer(db,"coordinator")[0])

    def test_retry_retains_public_contract_and_withdrawal_hides_both_results(self):
        with store.database(self.path,write=True) as db:
            job=self.launch(db)
            first=self.finish(db,job,REPORT.splitlines()[0])
            directive=vote(job,outcome="revise",route="helpers",cents=15,complete=False,
                           evidence=EVIDENCE[:1],reason="Try another primary source.")
            self.assertEqual(self.review(db,directive),"revise")
        with store.database(self.path,write=True) as db:
            prior=self.offer(db,AUTHOR)
            mandate,=prior[0]["quality_followup"]
            self.assertEqual(mandate["brief"],BRIEF)
            self.assertEqual(mandate["prior_dispositions"],["yes","unknown","unknown","unknown"])
            retry=dict(TASK,brief="Consult the independent reference.",cents=10,followup=job)
            for changes in (dict(targets=TARGETS[:1]),dict(verify="Red only"),dict(kind="check"),
                            dict(cents=16),dict(helpers=0),dict(effort="persistent")):
                with self.assertRaises(store.Conflict):
                    self.launch(db,choice={**retry,**changes},prior=prior)
            new=self.launch(db,choice=retry,prior=prior)
            row=db.execute("SELECT * FROM org_sessions WHERE id=?",(new,)).fetchone()
            actual=org_quality.assignment(db,row)
            self.assertIn(BRIEF,actual["brief"])
            self.assertIn(retry["brief"],actual["brief"])
            self.assertNotIn(directive["reason"],str(actual))
            self.assertEqual(actual["outcome"]["max_iterations"],1)
            self.assertIn(BRIEF,actual["outcome"]["input"])
            self.assertIn(retry["brief"],actual["outcome"]["input"])
            with self.assertRaises(store.Conflict):
                self.launch(db,choice=retry,prior=prior)
            self.finish(db,new)
            item,=self.offer(db,self.boss)[0]["quality_inbox"]
            self.assertEqual((item["brief"],item["additional_instructions"],item["previous"]),
                             (BRIEF,retry["brief"],job))
            self.assertEqual(self.review(db,dict(directive,task_id=new)),"pending")
            self.assertEqual(self.review(db,vote(new)),"met")
            org_knowledge.withdraw(db,first,now=NOW+4)
            self.assertFalse(org_sessions.cards(db,NOW+5))
            self.assertIsNone(org_reviews._proof(db,AUTHOR))

    def test_source_withdrawn_after_offer_and_after_promotion_is_rechecked_on_restart(self):
        with store.database(self.path,write=True) as db:
            job=self.launch(db)
            self.finish(db,job)
            context,_=self.offer(db,self.boss)
            source=db.execute("SELECT note FROM org_sessions WHERE id=?",(job,)).fetchone()[0]
            org_knowledge.withdraw(db,source,now=NOW+5)
            self.assertFalse(org_quality.current(db,context,NOW+6))
            org_quality.review(db,store.member(db,self.boss),NOW+6,context,vote(job))
            self.assertIsNone(org_reviews._proof(db,AUTHOR))
            second=self.launch(db)
            note=self.finish(db,second)
            self.assertEqual(self.review(db,vote(second)),"met")
            db.execute("UPDATE org_minds SET review_at=? WHERE id=?",(NOW+10,self.boss))
            c=packet(db,self.boss,NOW+10)
            report=next(r for r in c["review_cycle"]["reports"] if r["id"]==AUTHOR)
            before=org_growth.baseline(db,store.member(db,AUTHOR))[0]
            submit(db,self.boss,NOW+10,c,[assess(report,"advance")])
            self.assertEqual(org_reviews.level(db,AUTHOR),before+1)
            self.assertFalse(org_reviews._advance(db,store.member(db,AUTHOR),self.boss,NOW+11,
                                                  report["milestone"],"Duplicate."))
            org_knowledge.withdraw(db,note,now=NOW+12)
        with store.database(self.path,write=True) as db:
            self.assertEqual(org_growth.baseline(db,store.member(db,AUTHOR))[0],before)
            self.assertEqual(org_reviews.level(db,AUTHOR),0)
            later=org_reviews._evidence(db,AUTHOR,NOW+14)
            self.assertEqual(later["reassessment"][0]["level"],before+1)
            self.assertNotIn("Amber",str(later))
            self.assertNotIn("Amber",str([tuple(r) for r in db.execute("SELECT * FROM org_events")]))
            self.assertIsNone(later["milestone"])
            self.assertTrue(org_coding._engineer(db,"engineering"))
            new=self.launch(db)
            self.finish(db,new,REPORT.replace("v12","v14"))
            evidence=deepcopy(EVIDENCE)
            evidence[0]["quote"]=evidence[0]["quote"].replace("v12","v14")
            self.assertEqual(self.review(db,vote(new,evidence=evidence)),"met")
            current=org_reviews._evidence(db,AUTHOR,NOW+15)
            self.assertTrue(org_reviews._advance(db,store.member(db,AUTHOR),self.boss,NOW+15,current["milestone"],
                                                "Fresh checks."))
            self.assertEqual(org_reviews.level(db,AUTHOR),before+1)
            self.assertNotIn("reassessment",org_reviews._evidence(db,AUTHOR))
            self.assertEqual(db.execute("SELECT milestone FROM org_advance_history").fetchone()[0],report["milestone"])


class WorkerJourney(TestCase):
    def prepare(self,partial=False):
        from threading import Event
        from types import SimpleNamespace
        from studio import cloud_sessions
        from tests.test_org_runtime import OrganizationRuntime
        f=OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()

        def start(actor, *, schedule=True):
            f.swarm.org_cloud_engineering=True
            f.swarm.org_parallelism=2
            f.swarm.org_shutdown=Event()
            with store.database(f.path,write=True) as db:
                org_capacity.start(db,2,f.now,deployment="",ceiling=2)
                if not schedule:
                    return
                db.execute("UPDATE org_minds SET next_at=?,review_at=0",(f.now+3600,))
                db.execute("UPDATE org_minds SET next_at=0 WHERE id=?",(actor,))

        start(AUTHOR)
        with store.database(f.path,write=True) as db:
            name=f.swarm.org_api_model
            org_sessions.configure(db,NOW,dict(revision=0,daily=100,key_revision=1,
                model=name,confirm_spend=True),model=name,key_revision=1)
            boss=store.member(db,AUTHOR)["parent_id"]
            task=dict(TASK,**assigned(db))
        self.assertTrue(f.tick(task=task))
        self.assertEqual(f.sent[-1]["you"]["id"],AUTHOR)
        job=cloud_sessions._claim(f.swarm,lambda:NOW+1)
        self.assertTrue(cloud_sessions._begin(SimpleNamespace(swarm=f.swarm),job,lambda:NOW+1))
        plan=cloud_agents.plan(job)
        self.assertIn(CRITERION,plan["agent"]["instructions"])
        self.assertNotIn("reasoning",plan["agent"])
        # The hosted path needs actual page and helper receipts. A mock
        # final string and a helper count alone no longer establish credit.
        from dataclasses import replace
        answer=observed(REPORT.splitlines()[0],pages=PAGES[:1],session_id="fixture") if partial else observed(session_id="fixture")
        result=replace(answer,assessment=passed("fixture"))
        cloud_sessions._record(f.swarm,job,result,lambda:NOW+2)
        f.restart()
        start(boss)
        idle=dict(kind="",title="",brief="",helpers=0,cents=0,targets=[],verify="")
        return f,boss,job,idle,start

    def test_unrecorded_approval_never_reaches_private_chat_or_decision_queue(self):
        self.reject_report()

    def test_separate_owner_question_survives_a_rejected_review_and_restart(self):
        self.paired_question()

    def test_new_owner_question_arrives_during_the_recovery_turn(self):
        self.paired_question(add_question=True)

    def test_rejected_vote_does_not_consume_a_directed_group_question(self):
        self.paired_question(group=True)

    def paired_question(self,group=False,add_question=False):
        f,boss,job,idle,start=self.prepare(partial=True)
        name=f.one("SELECT name FROM org_members WHERE id=?",boss)["name"]
        answer=f"Bina Voss reports directly to me, {name}."
        if group:
            room=f.owner_action("create_group",title="Team",members=[boss,"auxpow"])["group_id"]
            q=f.owner_action("group_message",group_id=room,revision=1,
                             body=f"@{name} Who does Bina report to?")["event_id"]
        else:
            q=f.ask(boss,"Who does Bina report to?")
        invalid=vote(job["id"],evidence=EVIDENCE[:1])
        blank=dict(task_id=0,outcome="",reason="",complete=False,evidence=[],route="",cents=0)
        def send(**choices):
            extra=dict(group_reply=answer) if group else {}
            self.assertTrue(f.tick(after=10,task=idle,report=answer,**extra,**choices))
            self.assertEqual(f.sent[-1]["you"]["id"],boss)
        def answers(source=q):
            return [r["body"] for r in f.rows("""SELECT e.body FROM org_events e JOIN org_chat_answers a
                ON a.report=e.id WHERE a.message=?""",source)]
        send(quality=invalid)
        f.restart()
        start(boss,schedule=False)
        self.assertEqual(answers(),[])
        if add_question:
            fresh=f.ask(boss,"What will you do next?")
            answer+=" I will prepare the agenda."
        send()
        self.assertNotIn("quality_inbox",f.sent[-1])
        self.assertEqual(f.one("SELECT status FROM org_quality")[0],"pending")
        self.assertEqual(f.one("SELECT unread FROM org_events WHERE id=?",q)[0],0)
        if add_question:
            self.assertEqual(answers(fresh),[answer])
        self.assertEqual(answers(),[answer])
        self.assertFalse(f.tick(after=10))
        start(boss)
        self.assertTrue(f.tick(after=10,task=idle,quality=blank))
        self.assertEqual(f.sent[-1]["quality_inbox"][0]["task_id"],job["id"])

    def test_partial_vote_without_outcome_is_not_a_deferral(self):
        self.reject_report(outcome="")

    def test_deferral_cannot_claim_approval_of_the_same_pending_task(self):
        self.reject_report(task_id=0,outcome="",reason="",complete=False,evidence=[])
        self.assertFalse(org_quality.attempted(dict(quality_inbox=[dict(task_id=1)]),{},
                                              "Which reviewer is free for task #1?"))

    def reject_report(self,**changes):
        from studio import org_chat, org_decisions
        f,boss,job,idle,_=self.prepare(partial=True)
        with store.database(f.path,write=True) as db:
            org_decisions.configure(db,f.now,dict(enabled=True))
        f.ask(boss,"Were all four clients verified?")
        claim=f"All four clients passed. I approved task #{job['id']}."
        decision=vote(job["id"],evidence=EVIDENCE[:1])
        self.assertTrue(f.tick(after=10,quality=dict(decision,**changes),task=idle,
                               report=claim,signal="delegate",memory=claim,team_lesson=claim))
        f.restart()
        with store.database(f.path) as db:
            self.assertIsNone(org_decisions.pending(db,f.now))
            answer=org_chat.history(db,f.now,"dm:"+boss)["items"][-1]["body"]
            self.assertIn("could not record",answer)
            self.assertNotIn(claim,answer)
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE body=?",(claim,)).fetchone())
            self.assertEqual(db.execute("SELECT status FROM org_quality").fetchone()[0],"pending")

    def test_withdrawal_removes_a_review_based_escalation_and_invalidates_old_detail(self):
        from studio import org_decisions
        f,boss,job,idle,start=self.prepare()
        with store.database(f.path,write=True) as db:
            org_decisions.configure(db,f.now,dict(enabled=True))
        self.assertTrue(f.tick(after=10,quality=vote(job["id"]),task=idle,signal="delegate",
                               report="Should we include the four verified results in our guide?"))
        start("coordinator")
        self.assertTrue(f.tick(after=5,task=idle,signal="owner",report="Awaiting a decision.",
            team_decision=dict(action="escalate",body="Should we include these results?")))
        with store.database(f.path,write=True) as db:
            item,=org_decisions.owner_requests(db,f.now)
            note=db.execute("SELECT note FROM org_sessions WHERE id=?",(job["id"],)).fetchone()[0]
            org_knowledge.withdraw(db,note,now=f.now)
        f.restart()
        with store.database(f.path,write=True) as db:
            self.assertFalse(list(org_decisions.owner_requests(db,f.now)))
            with self.assertRaises(store.Conflict):
                org_decisions.owner_answer(db,f.now,dict(event_id=item["id"],revision=item["revision"],
                    member_id=boss,work_id=item["work_id"],work_version=item["work_version"],body="Yes"))

    def test_live_scheduler_and_session_receipt_across_restart_with_non_astra_helper(self):
        from tests.test_org_evidence import REPORT
        f,boss,job,idle,_=self.prepare()
        self.assertTrue(f.tick(after=10,quality=vote(job["id"]),task=idle))
        review,=f.sent[-1]["quality_inbox"]
        self.assertEqual((review["brief"],review["targets"],review["result"]),(BRIEF,TARGETS,REPORT))
        self.assertEqual(review["helper_tests"],[[1]])
        self.assertEqual([r["target"] for r in review["opened_sources"]],[1,2,3,4])
        self.assertEqual(f.one("SELECT status FROM org_quality")[0],"met")
        self.assertEqual(f.one("SELECT count(*) FROM org_milestones WHERE kind='verified'")[0],1)
