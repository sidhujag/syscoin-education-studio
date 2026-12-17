"""Independent hosted records and cross-member compute provenance. No live services."""
from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace as N
from unittest import TestCase

from studio import cloud_agents, org_compute, org_evidence, org_fleet, org_growth, org_knowledge
from studio import org_lineage, org_quality, org_reviews, org_sessions, org_store as store
from tests import test_org_quality as f


PAGES=[f"https://{t['subject'].lower()}.example/guide" for t in f.TARGETS]
REPORT="\n".join(line+" "+url for line,url in zip(f.RESULT.splitlines(),PAGES,strict=True))
HELPER="[1 yes] Red independently documented method X against v12. "+PAGES[0]
DIRECTION="Only v23 is current. Add Violet as the fifth client."
LOCAL=dict(f.TASK,kind="review",helpers=0)
TRIAL=dict(kind="review",title="Review the two submitted trials",helpers=0,cents=12,
           brief="Compare the two linked executions and report whether the outputs match.",
           verify="Require two distinct successful executions with equal output values.",
           targets=[dict(subject="Replication",test="Were the trials distinct with equal output?",accept="yes")])
TRIAL_RESULT="Replication had distinct execution IDs 1 and 3. Both returned 0.375."


def trial_vote(job):
    return f.vote(job,reason="The execution IDs differ. The measured numbers match.",
                  evidence=[dict(target=1,disposition="yes",quote=TRIAL_RESULT)])


def observed(text=REPORT,*,pages=PAGES,helper=HELPER,child_url=PAGES[0],child_status="completed",
             root_type="open_page",phase="final_answer",child_turn="child",web=True):
    """Drive the real SDK-shaped turn, item and helper collector."""
    def listing(records):
        return N(list=lambda *a,**kw:N(data=records,has_more=False))
    def turn(name,agent=None):
        return N(id=name,session_id="fixture",subagent_id=agent,status="completed",created_at=1)
    def message(tid,content,stage):
        return N(id=tid,type="message",turn_id=tid,role="assistant",phase=stage,status="completed",
                 output_text=content)
    def page(name,tid,url,action,state="completed"):
        return N(type="web_search_call",id=name,turn_id=tid,status=state,action=N(type=action,url=url))
    root=[message("parent",text,"final_answer")]
    root.extend(page(str(i),"parent",url,root_type) for i,url in enumerate(pages))
    agents=listing([N(id="guest",session_id="fixture")])
    agents.turns=listing([turn("child","guest")])
    agents.items=listing([message("child",helper,phase),page("guest_page",child_turn,child_url,"find_in_page",child_status)])
    session=N(id="fixture",metadata={"studio_request":"receipt"},status="idle",
              spend_control=N(limit=20,consumed=7),
              agent=N(tools=[N(type=k,store_id="local-"+k) for k in ("memory","history")]))
    api=N(retrieve=lambda _:session,turns=listing([turn("parent")]),items=listing(root),subagents=agents)
    return cloud_agents.observe(api,dict(f.TASK,session="fixture",nonce="receipt",memory="",history="",
                                 kind="research" if web else "review"),cancel=False)


class Evidence(TestCase):
    def setUp(self):
        self.fixture=f.Quality()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.db=self.fixture.path
        self.boss=self.fixture.boss

    @contextmanager
    def write(self):
        with store.database(self.db,write=True) as db:
            yield db

    def hosted(self,db,observation,choice=f.TASK):
        job=self.fixture.launch(db,choice=choice)
        db.execute("UPDATE org_sessions SET started=?,session=? WHERE id=?",(f.NOW,"sess_"+str(job),job))
        self.fixture.finish(db,job,observation.text,observation.helpers)
        org_evidence.save(db,job,observation.evidence)
        return job

    def test_web_links_need_actual_opened_pages_and_correct_targets(self):
        bad=(dict(pages=PAGES[:-1]),dict(root_type="search",child_url=""),
             dict(pages=["https://unrelated.example/guide"]),dict(pages=[*PAGES[:-1],PAGES[-1]+"2"]))
        for variant in bad:
            with self.subTest(variant=variant),self.write() as db:
                job=self.hosted(db,observed(**variant))
                self.assertEqual(self.fixture.review(db,f.vote(job)),"pending")
                self.assertIsNone(org_reviews._proof(db,f.AUTHOR))
        with self.write() as db:
            job=self.hosted(db,observed())
            self.assertEqual(self.fixture.review(db,f.vote(job)),"met")
            self.assertIsNotNone(org_reviews._proof(db,f.AUTHOR))
            proof=db.execute("SELECT observed FROM org_task_provenance WHERE job=?",(job,)).fetchone()[0]
            self.assertNotIn("https:",proof)
            self.assertNotIn("Red",proof)

    def test_completed_helper_needs_evidence_in_its_own_turn(self):
        controls=(dict(helper="I could not check these manuals."),dict(helper=REPORT),
                  dict(helper="[2 yes] Red is supported. "+PAGES[0]),dict(child_url=PAGES[1]),
                  dict(child_status="incomplete"),dict(child_turn="unrelated"),dict(phase="commentary"))
        for args in controls:
            with self.subTest(args=args):
                result=observed(**args)
                self.assertEqual(result.evidence["helper_tests"],[])
                self.assertEqual(len(result.evidence["opened"]),4)
        with self.write() as db:
            job=self.hosted(db,observed(helper="I could not read the manuals."))
            self.assertEqual(self.fixture.review(db,f.vote(job)),"pending")
            self.assertIsNone(org_reviews._proof(db,f.AUTHOR))

    def test_subject_binding_survives_case_and_spacing_but_not_prefix_or_crossed_names(self):
        for value in ("Red","Bluebell","Red Blue","Blue-X","Blue.1","https://blue.example Blue"):
            answer=f.RESULT.replace("Blue v7",value+" v7")
            evidence=deepcopy(f.EVIDENCE)
            evidence[1]["quote"]=answer.splitlines()[1].split("] ")[1]
            self.assertIsNone(org_quality._coverage(dict(targets=f.TARGETS,result=answer),f.vote(1,evidence=evidence)))
        targets=[dict(subject="Côté bleu",accept="yes"),dict(subject="Côté bleu clair",accept="yes")]
        answer="[1 yes] CÔTÉ  bleu: v7 returned a hash.\n[2 yes] Côté bleu clair. A hash returned in v4."
        evidence=[dict(target=1,disposition="yes",quote="v7 returned a hash."),
                  dict(target=2,disposition="yes",quote="A hash returned in v4.")]
        self.assertTrue(org_quality._coverage(dict(targets=targets,result=answer),f.vote(1,evidence=evidence)))
        self.assertFalse(org_quality._coverage(dict(targets=targets,result=answer.replace("bleu:","bleu clair:")),
                                               f.vote(1,evidence=evidence)))

    def test_direction_is_private_visible_to_reviewer_and_blocks_obsolete_approval_and_retry(self):
        with self.write() as db:
            job=self.hosted(db,observed())
            before,_=self.fixture.offer(db,self.boss)
            event=store.event(db,f.NOW,"owner","message","Update",DIRECTION,peer=f.AUTHOR)
            db.execute("INSERT INTO org_steers(event,job,nonce,state) VALUES(?,?,'fixture','accepted')",(event,job))
            self.assertFalse(org_quality.current(db,before,f.NOW+2))
        with self.write() as db:
            item,=self.fixture.offer(db,self.boss)[0]["quality_inbox"]
            self.assertTrue(item["superseded"])
            self.assertEqual(item["directions"][0]["text"],DIRECTION)
            self.assertNotIn(DIRECTION,str(self.fixture.offer(db,"marketing")[0]))
            self.assertEqual(self.fixture.review(db,f.vote(job)),"pending")
            retry=f.vote(job,outcome="revise",complete=False,evidence=[],route="helpers",cents=10)
            self.assertEqual(self.fixture.review(db,retry),"pending")
            self.assertEqual(self.fixture.review(db,f.vote(job,outcome="uncertain",complete=False,evidence=[])),"uncertain")
            self.assertIsNone(org_reviews._proof(db,f.AUTHOR))

    def test_local_work_needs_no_web_search_and_repetition_earns_one_credit(self):
        with self.write() as db:
            for _ in range(2):
                job=self.hosted(db,observed(text=f.RESULT,pages=[],child_url="",web=False),choice=LOCAL)
                self.assertEqual(self.fixture.review(db,f.vote(job)),"met")
            self.assertEqual(dict(org_growth._at_work(db,f.AUTHOR)),{"verified":1})

    def test_changed_review_evidence_cannot_retain_credit_on_reopen(self):
        for change in (
            "UPDATE org_task_tests SET evidence=json_remove(evidence,'$[0].disposition') WHERE job=?",
            "UPDATE org_task_tests SET evidence=json_set(evidence,'$[1].target',1) WHERE job=?",
            "UPDATE org_sessions SET answer=substr(answer,1,10) WHERE id=?",
            "UPDATE org_sessions SET helper_count=0 WHERE id=?",
            "UPDATE org_task_provenance SET observed=json_remove(observed,'$.opened') WHERE job=?",
            "UPDATE org_quality SET reviewed=NULL WHERE job=?"):
            with self.subTest(change=change):
                with self.write() as db:
                    job=self.hosted(db,observed())
                    self.assertEqual(self.fixture.review(db,f.vote(job)),"met")
                    db.execute("UPDATE org_sessions SET answer=answer,helper_count=helper_count WHERE id=?",(job,))
                    self.assertEqual(dict(org_growth._at_work(db,f.AUTHOR)),{"verified":1})
                    db.execute(change,(job,))
                with self.write() as db:
                    self.assertNotIn("verified",dict(org_growth._at_work(db,f.AUTHOR)))
                    self.assertFalse(org_reviews._proof(db,f.AUTHOR,f.NOW+90))
                    org_sessions.cards(db,f.NOW+90)

    def runs(self,db):
        db.execute("UPDATE org_control SET enabled=1")
        def run(ident,actor,fresh):
            now=f.NOW+ident*2
            org_fleet.sample(db,"script",1,"Synthetic worker",now,{},offer=True)
            who=store.member(db,actor)
            ctx={}
            org_compute.attach(db,who,now,ctx,dict(properties={},required=[]))
            key=org_compute.stage(db,who,ident,now,ctx,dict(action="cpu",job=0,purpose="Public trial",
                    program="print(INPUTS)",fresh=fresh,seed=103,inputs=[0.375]))
            if ident!=2:
                worker="worker"+str(ident)
                self.assertEqual(org_compute.exchange(db,now,worker,"cpu",{})["job"],key)
                org_compute.exchange(db,now+1,worker,"cpu",dict(job=key,output="0.375"))
        run(1,"engineering",False)
        run(2,"marketing",False)
        run(3,"marketing",True)
        context,schema=self.fixture.offer(db,f.AUTHOR)
        who=store.member(db,f.AUTHOR)
        org_compute.attach(db,who,f.NOW+8,context,schema)
        org_sessions.attach(db,who,f.NOW+8,context,schema)
        self.assertIn("evidence_jobs",schema["properties"]["task"]["properties"])
        return context

    def trial_task(self,db,context,requests,**changes):
        who=store.member(db,f.AUTHOR)
        key=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                     VALUES(?,1,?,?,'fixture','completed')""",(f.AUTHOR,f.NOW,f.NOW+60)).lastrowid
        org_sessions.stage(db,who,key,f.NOW+10,context,
                           dict(TRIAL if requests else LOCAL,evidence_jobs=requests,**changes))
        return db.execute("SELECT id FROM org_sessions WHERE turn=?",(key,)).fetchone()[0]

    def test_missing_or_aliased_executions_cannot_support_replication(self):
        with self.write() as db:
            context=self.runs(db)
            for requests in ([],[2],[1,2]):
                with self.subTest(ids=requests),self.assertRaises(store.Conflict):
                    self.trial_task(db,context,requests,**TRIAL,minimum_executions=0)
            with self.assertRaises(store.Conflict):
                self.trial_task(db,context,[2,3],minimum_executions=3,verify="Compare these results.")
            self.assertFalse(db.execute("SELECT 1 FROM org_sessions").fetchone())
            job=self.trial_task(db,context,[2,3],minimum_executions=2)
            bad=TRIAL_RESULT.replace("1 and 3","1 and 4")
            self.fixture.finish(db,job,"[1 yes] "+bad,helpers=0)
            claim=trial_vote(job)
            claim["evidence"][0]["quote"]=bad
            self.assertEqual(self.fixture.review(db,claim),"pending")
            self.assertFalse(org_reviews._proof(db,f.AUTHOR))

    def test_mandate_survives_phrasing_and_public_research_needs_no_compute(self):
        with self.write() as db:
            context=self.runs(db)
            for text in ("Require two distinct successful runs with equal output values.",
                         "Verify that both executions returned 0.375.",
                         "Comprueba dos ejecuciones independientes con el mismo resultado."):
                for refs in ([],[2]):
                    with self.subTest(criterion=text,ids=refs),self.assertRaises(store.Conflict):
                        self.trial_task(db,context,refs,**dict(TRIAL,verify=text),minimum_executions=0)
            public=dict(kind="research",verify="Compare the results of two trials in the public report.")
            self.assertEqual(org_evidence.prepare(db,{},public),(True,[]))

    def test_editorial_reviews_can_quote_a_verb_count_or_a_technical_noun(self):
        with self.write() as db:
            context=self.runs(db)
            for subject,sentence,test in (
                    ("The caption","The caption states that reverted contract executions still consume gas.",
                     "Does the caption mention the cost?"),
                    ("The release script","The release script runs 3 checks before packaging.",
                     "Does the draft explicitly count the checks?")):
                task=dict(title="Check the supplied wording",brief="Our draft says: "+sentence,
                          verify="Answer only from the supplied copy.",
                          targets=[dict(subject=subject,test=test,accept="yes")])
                self.assertEqual(org_evidence.prepare(db,{},dict(task,kind="review")),(True,[]))
                job=self.trial_task(db,context,[],**task,minimum_executions=0,trial_check="")
                self.fixture.finish(db,job,"[1 yes] "+sentence,helpers=0)
                vote=f.vote(job,evidence=[dict(target=1,disposition="yes",quote=sentence)])
                self.assertEqual(self.fixture.review(db,vote),"met")
            self.assertEqual(dict(org_growth._at_work(db,f.AUTHOR)),{"verified":2})

    def test_copy_review_does_not_excuse_a_trial_or_an_invented_reference(self):
        sentence="The script runs 3 checks."
        task=dict(kind="review",brief="Quote the draft. "+sentence,verify="Use only the supplied copy.")
        with self.write() as db:
            for change in (dict(minimum_executions=1),dict(trial_check="observe"),
                           dict(brief="The draft compares two distinct executions."),
                           dict(brief="Verify the measured executions in the draft."),
                           dict(brief="Quote the report for run #3."),
                           dict(verify="Verify the execution results against the supplied copy.")):
                with self.subTest(change=change),self.assertRaises(store.Conflict):
                    org_evidence.prepare(db,{},dict(task,**change))
        for claim in ("The script runs 4 checks.","The script runs 3 tests.","The worker runs 3 checks.",
                      "The script runs #3 checks.","The script runs 3 and 4.",
                      sentence+" Run# 3 passed.",sentence+" Execution ID: #4 matched.",sentence+" Execution ID4 matched.",
                      sentence+" Ejecución ３ confirmada.",sentence+" Both executions succeeded.",
                      sentence+" The measured executions matched."):
            with self.subTest(claim=claim):
                self.assertFalse(org_evidence.satisfied(dict(task,result=claim)))
        self.assertFalse(org_evidence.satisfied(dict(task,result=sentence,brief="No such quote.")))
        self.assertFalse(org_evidence.satisfied(dict(task,result=sentence,verify="Confirm the results.")))

    def test_rephrasing_the_same_executions_never_adds_a_second_milestone(self):
        with self.write() as db:
            context=self.runs(db)
            for refs,text in (([2,3],TRIAL_RESULT),([1,3],TRIAL_RESULT.rstrip(".")),
                              ([3,1],TRIAL_RESULT.replace("Both returned","Each returned"))):
                job=self.trial_task(db,context,refs,minimum_executions=2,trial_check="equal_output")
                self.fixture.finish(db,job,"[1 yes] "+text,helpers=0)
                vote=trial_vote(job)
                vote["evidence"][0]["quote"]=text
                self.assertEqual(self.fixture.review(db,vote),"met")
                self.assertEqual(dict(org_growth._at_work(db,f.AUTHOR)),{"verified":1})

    def test_measured_requirements_are_checked_separately_from_the_vote(self):
        with self.write() as db:
            ctx=self.runs(db)
            job=self.trial_task(db,ctx,[2,3],minimum_executions=2,trial_check="equal_output")
            self.fixture.finish(db,job,"[1 yes] "+TRIAL_RESULT,helpers=0)
            review,=self.fixture.offer(db,self.boss)[0]["quality_inbox"]
            self.assertEqual((review["minimum_executions"],review["trial_check"]),(2,"equal_output"))
            self.assertTrue(org_evidence.satisfied(review))
            self.assertFalse(org_evidence.satisfied(dict(review,result="Replication had executions #1 and #4.")))
            other=deepcopy(review)
            other["compute_trials"][1]["output"]="0.25"
            self.assertFalse(org_evidence.satisfied(other))
            for r in other["compute_trials"]:
                r.update(outcome="negative",value=1.999999,target=2)
            self.assertFalse(org_evidence.satisfied(dict(other,trial_check="meet_target")))
            self.assertTrue(org_evidence.satisfied(dict(other,trial_check="miss_target")))
            self.assertTrue(org_evidence.satisfied(dict(other,trial_check="observe")))
            other["compute_trials"][1].update(outcome="positive",value=2)
            self.assertFalse(org_evidence.satisfied(dict(other,trial_check="miss_target")))
            self.assertFalse(org_evidence.satisfied(dict(other,trial_check="meet_target")))

    def test_distinct_trials_can_earn_credit_then_withdrawal_revokes_after_restart(self):
        with self.write() as db:
            context=self.runs(db)
            for refs in ([1,2],[1,1],[True,3],[1,999],["1"]):
                with self.subTest(refs=refs),self.assertRaises(store.Conflict):
                    self.trial_task(db,context,refs)
            self.assertEqual(db.execute("SELECT count(*) FROM org_sessions").fetchone()[0],0)
            job=self.trial_task(db,context,[2,3])
            note=db.execute("SELECT note FROM org_compute WHERE id=1").fetchone()[0]
            row=db.execute("SELECT * FROM org_sessions WHERE id=?",(job,)).fetchone()
            task=org_quality.assignment(db,row)
            self.assertEqual([r["execution_id"] for r in task["compute_trials"]],[1,3])
            self.assertNotIn("worker1",str(task))
            self.assertNotIn("source_note",str(task))
            self.assertIn("0.375",str(task))
            self.fixture.finish(db,job,'[1 yes] '+TRIAL_RESULT,helpers=0)
            rec,=self.fixture.offer(db,self.boss)[0]["quality_inbox"]
            self.assertEqual(rec["compute_trials"],task["compute_trials"])
            self.assertEqual(self.fixture.review(db,trial_vote(job)),"met")
            mark=org_reviews._proof(db,f.AUTHOR)
            self.assertTrue(org_reviews._advance(db,store.member(db,f.AUTHOR),self.boss,f.NOW+20,mark,"Approved."))
        with self.write() as db:
            self.assertEqual(org_reviews.level(db,f.AUTHOR),1)
            org_knowledge.withdraw(db,note,now=f.NOW+30)
        with self.write() as db:
            self.assertFalse(org_evidence.current(db,job))
            self.assertEqual(org_reviews.level(db,f.AUTHOR),0)
            self.assertNotIn("verified",dict(org_growth._at_work(db,f.AUTHOR)))
            self.assertTrue(org_reviews._evidence(db,f.AUTHOR)["reassessment"])
            self.assertEqual(len(org_compute.distinct_evidence(db,[1,2,3])),1)

    def test_threshold_and_negative_observation_survive_alias_and_manager_handoff(self):
        with self.write() as db:
            now=f.NOW
            db.execute("UPDATE org_control SET enabled=1")
            org_fleet.sample(db,"fixture",1,"Fixture CPU",now,{},offer=True)
            samples=[42,4096,256,7660639,7660639,3,12,0,1]+[1_999_999,1_000_000]*5
            who=store.member(db,"engineering")
            for i,target in enumerate((2,2,1.99),1):
                ctx={}
                org_compute.attach(db,who,now,ctx,dict(properties={},required=[]))
                key=org_compute.stage(db,who,i,now,ctx,dict(action="cpu",job=0,purpose="Public trial",
                                      program="lookup-v1",seed=42,inputs=[target]))
                if i!=2:
                    self.assertEqual(org_compute.exchange(db,now,"fixture","cpu",{})["job"],key)
                    org_compute.exchange(db,now+1,"fixture","cpu",dict(job=key,output=store.compact(samples)))
                now+=2
            note=db.execute("SELECT body FROM org_notes WHERE source='Compute receipt' ORDER BY id").fetchone()
            self.assertIn("measured 1.999999× against 2× target",note[0])
            ctx,schema=self.fixture.offer(db,f.AUTHOR)
            actor=store.member(db,f.AUTHOR)
            org_compute.attach(db,actor,now,ctx,schema)
            org_sessions.attach(db,actor,now,ctx,schema)
            job=self.trial_task(db,ctx,[2,3])
            row=db.execute("SELECT * FROM org_sessions WHERE id=?",(job,)).fetchone()
            trials=org_quality.assignment(db,row)["compute_trials"]
            self.assertEqual([(r["execution_id"],r["target"],r["value"],r["outcome"]) for r in trials],
                             [(1,2,1.999999,"negative"),(3,1.99,1.999999,"positive")])
            self.fixture.finish(db,job,"[1 yes] "+TRIAL_RESULT,helpers=0)
            review,=self.fixture.offer(db,self.boss)[0]["quality_inbox"]
            self.assertEqual(review["compute_trials"],trials)

    def test_missing_declaration_is_unscored_empty_declaration_is_independent(self):
        with self.write() as db:
            ctx=self.runs(db)
            self.assertEqual(org_evidence.prepare(db,ctx,{}),(False,[]))
            job=self.trial_task(db,ctx,[])
            self.fixture.finish(db,job,helpers=0)
            self.assertEqual(self.fixture.review(db,f.vote(job)),"met")

    def test_withdrawn_and_changed_trials_block_stage_launch_review_and_advance(self):
        with self.write() as db:
            ctx=self.runs(db)
            job=self.trial_task(db,ctx,[1,3])
            self.fixture.finish(db,job,'[1 yes] '+TRIAL_RESULT,helpers=0)
            context,_=self.fixture.offer(db,self.boss)
            note=db.execute("SELECT note FROM org_compute WHERE id=1").fetchone()[0]
            db.execute("UPDATE org_compute SET output='[2]' WHERE id=3")
            self.assertFalse(org_quality.current(db,context,f.NOW+12))
            self.assertFalse(org_evidence.current(db,job))
            org_knowledge.withdraw(db,note,now=f.NOW+13)
            self.assertRaises(store.Conflict,self.trial_task,db,ctx,[2,3])
            self.assertNotIn("quality_inbox",self.fixture.offer(db,self.boss)[0])
            self.assertIsNone(org_reviews._proof(db,f.AUTHOR))

    def test_corrected_execution_invalidates_existing_award_but_feedback_does_not(self):
        with self.write() as db:
            ctx=self.runs(db)
            job=self.trial_task(db,ctx,[2,3])
            self.fixture.finish(db,job,'[1 yes] '+TRIAL_RESULT,helpers=0)
            self.assertEqual(self.fixture.review(db,trial_vote(job)),"met")
            mark=org_reviews._proof(db,f.AUTHOR)
            self.assertTrue(org_reviews._advance(db,store.member(db,f.AUTHOR),self.boss,f.NOW+20,mark,"Approved."))
            db.execute("UPDATE org_compute SET feedback='useful' WHERE id=1")
        with self.write() as db:
            self.assertEqual(org_reviews.level(db,f.AUTHOR),1)
            db.execute("UPDATE org_compute SET output='[1.5]' WHERE id=3")
            self.assertFalse(org_evidence.current(db,job))
        with self.write() as db:
            self.assertEqual(org_reviews.level(db,f.AUTHOR),0)
            self.assertNotIn("verified",dict(org_growth._at_work(db,f.AUTHOR)))
            self.assertTrue(org_reviews._evidence(db,f.AUTHOR)["reassessment"])

    def test_followup_lookup_binds_only_selected_note_ids_to_the_assignment(self):
        from studio import cloud_turn
        with self.write() as db:
            owner=store.member(db,"coordinator")
            def remember(title):
                return store.remember(db,f.NOW-1,"owner","shared",owner,"core",title,
                                      "Yarrow evidence for this brief only.","Owner fixture")
            original,looked_up,unseen=map(remember,("Reference","Extra source","Other"))
            context,_=self.fixture.offer(db,f.AUTHOR)
            context["memory"]=[dict(id=original)]
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                    VALUES(?,1,?,?,'fixture','completed')""",(f.AUTHOR,f.NOW,f.NOW+60)).lastrowid
            cloud_turn.stage(db,store.member(db,f.AUTHOR),turn,f.NOW,context,dict(task=LOCAL),
                             trace=[("note",looked_up,"full"),("note",original,"full"),("event",unseen,"full")])
            row=db.execute("SELECT * FROM org_sessions WHERE turn=?",(turn,)).fetchone()
            self.assertCountEqual(org_sessions.references(db,row),[original,looked_up])
            self.assertNotIn("Yarrow",str(org_quality.assignment(db,row)))
            org_knowledge.withdraw(db,unseen,now=f.NOW+1)
            self.assertTrue(org_sessions.sources_current(db,row,f.NOW+1,org_lineage.Inputs()))
            org_knowledge.withdraw(db,looked_up,now=f.NOW+2)
            self.assertFalse(org_sessions.sources_current(db,row,f.NOW+2,org_lineage.Inputs()))

    def test_assigning_turn_notes_bind_privately_and_exclude_unseen_content(self):
        with self.write() as db:
            source=store.member(db,"coordinator")
            def remember(title):
                return store.remember(db,f.NOW-1,"owner","shared",source,"core",title,
                                      "Private input never sent to the task.","Owner fixture")
            kept=remember("Visible record")
            omitted=remember("Unseen record")
            context,schema=self.fixture.offer(db,f.AUTHOR)
            context["memory"]=[dict(id=kept,body="Private input never sent to the task.")]
            job=self.fixture.launch(db,choice=LOCAL,prior=(context,schema))
            row=db.execute("SELECT * FROM org_sessions WHERE id=?",(job,)).fetchone()
            self.assertEqual(org_sessions.references(db,row),[kept])
            packet=org_quality.assignment(db,row)
            self.assertNotIn("Private input",str(packet))
            org_knowledge.withdraw(db,omitted,now=f.NOW+1)
            self.assertTrue(org_sessions.sources_current(db,row,f.NOW+1,org_lineage.Inputs()))
            self.fixture.finish(db,job,helpers=0)
            self.assertEqual(self.fixture.review(db,f.vote(job)),"met")
            mark=org_reviews._proof(db,f.AUTHOR)
            self.assertTrue(org_reviews._advance(db,store.member(db,f.AUTHOR),self.boss,f.NOW+6,mark,"Approved."))
            org_knowledge.withdraw(db,kept,now=f.NOW+7)
        with self.write() as db:
            self.assertEqual(org_reviews.level(db,f.AUTHOR),0)
            self.assertFalse(org_sessions.cards(db,f.NOW+8))
            self.assertNotIn("verified",dict(org_growth._at_work(db,f.AUTHOR)))

    def test_source_offsets_follow_normalized_text_and_reject_replacement(self):
        result=observed(text="\n \n"+REPORT+"\n")
        for ref,url in zip(result.evidence["opened"],PAGES,strict=True):
            self.assertEqual(REPORT[ref["start"]:ref["start"]+ref["length"]],url)
        with self.write() as db:
            job=self.hosted(db,observed())
            db.execute("UPDATE org_sessions SET answer=replace(answer, 'red.example','stale.example') WHERE id=?",(job,))
            item,=self.fixture.offer(db,self.boss)[0]["quality_inbox"]
            self.assertFalse(item["opened_sources"] or item["helper_tests"])
            self.assertEqual(self.fixture.review(db,f.vote(job)),"pending")
