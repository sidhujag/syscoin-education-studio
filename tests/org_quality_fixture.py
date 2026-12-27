"""Offline assignment, evidence, retry, promotion and withdrawal checks."""
from tests import historical_session_fixture as historical_sessions
from copy import deepcopy
from itertools import count
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as N
from unittest import TestCase

from tests import historical_brain_fixture as org_brain
from studio import client_agents, cloud_session_outcomes, model, org_capacity
from studio import org_evidence, org_growth, org_knowledge, org_lineage, org_quality, org_research, org_reviews
from studio import org_sessions, org_store as store
from tests.test_org_reviews import assess, packet, submit
from tests import seeded_roster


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
    job=dict(TASK,session=session_id,nonce="receipt",memory="",history="")
    identity=client_agents._identity(session,job)
    stores=client_agents._stores(session,job)
    assert stores and client_agents._capped(session,job)
    report=client_agents._result(api,session,helpers=TASK["helpers"],brief=BRIEF,
            targets=targets,web=web,linked=cloud_session_outcomes.linked,observed=org_evidence.observed)
    return client_agents.Observation(**(report or {"state":"running"}),session=identity,
                                     **stores,**client_agents._usage(session))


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
    # Historical pre-existing research receipt, not a new public assignment.
    # The removed central route remains closed; agents use signed shared work.
    grant=org_research._create(db,NOW,store.member(db,actor),TASK["title"],BRIEF,
                               criterion,list(required),rule=None)
    return {k:grant[k] for k in ("scope_id","scope_revision")}


class Quality(TestCase):
    def setUp(self):
        self.path=Path(self.enterContext(TemporaryDirectory()))/"local.db"
        seeded_roster.init(self.path,NOW)
        with store.database(self.path,write=True) as db:
            org_capacity.start(db,4,NOW,deployment="local",ceiling=4)
            self.configure(db,ASTRA)
            self.boss=store.member(db,AUTHOR)["parent_id"]

    def configure(self,db,model_name):
        policy=org_sessions.policy(db)
        historical_sessions.configure(db,NOW,dict(revision=policy["revision"] if policy else 0,daily=1000,
            key_revision=1,model=model_name,confirm_spend=True),model=model_name,key_revision=1)

    def offer(self,db,actor):
        who=store.member(db,actor)
        context,schema,_=org_brain.prepare(db,who,{},NOW+2)
        historical_sessions.attach(db,who,NOW+2,context,schema)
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
        key=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
            VALUES(?,1,?,?,'fixture','completed')""",(actor,NOW,NOW+60)).lastrowid
        historical_sessions.stage(db,store.member(db,actor),key,NOW,context,task)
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
        historical_sessions.finish(db,row,NOW+1,"completed",answer)
        return db.execute("SELECT note FROM org_sessions WHERE id=?",(job,)).fetchone()[0]

    def review(self,db,decision,actor=None):
        boss=actor or self.boss
        context,schema=self.offer(db,boss)
        fields=schema["properties"]["quality"]
        self.assertTrue(model._matches(decision,fields))
        if decision["task_id"]:
            self.assertIn(decision["task_id"],{row["task_id"] for row in context["quality_inbox"]})
        org_quality.review(db,store.member(db,boss),NOW+3,context,decision)
        if decision["task_id"]:
            return db.execute("SELECT status FROM org_quality WHERE job=?",(decision["task_id"],)).fetchone()[0]
