"""Research scope decisions, migration and canonical observations, all offline."""
from copy import deepcopy
from dataclasses import replace
from threading import Event
from types import SimpleNamespace
from unittest import TestCase

from studio import cloud_agents, cloud_briefing, cloud_provider, cloud_sessions, cloud_turn
from studio import org_capacity, org_compute, org_growth, org_knowledge, org_quality, org_research, org_reviews
from studio import org_sessions, org_store as store
from tests import test_org_quality as q, test_org_runtime as turns
from tests.test_org_reviews import assess, packet, submit


NAMES=["Red","Blue","Green","Amber"]
RED=dict(q.TASK,targets=q.TARGETS[:1])
IDLE=dict(kind="",title="",brief="",helpers=0,cents=0,targets=[],verify="")
T=q.NOW
READ_ONLY=dict(trial_check="",minimum_executions=0,benchmark_minimums=dict.fromkeys(org_compute.MEASUREMENTS,0))


def owner(db,decision,**values):
    return org_research.owner(db,T,dict(action="research_scope",decision=decision,member_id=q.AUTHOR,
                                         request_id="local",version=1,**values))


def count(db):
    return dict(org_growth._at_work(db,q.AUTHOR)).get("verified",0)


class Scope(TestCase):
    def setUp(self):
        self.f=f=q.Quality()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.path=f.path

    def reopen(self):
        store.init(self.path,T+9)
        return store.database(self.path,write=True)

    def promote(self,db):
        db.execute("UPDATE org_minds SET review_at=? WHERE id=?",(T+10,self.f.boss))
        context=packet(db,self.f.boss,T+10)
        row=next(r for r in context["review_cycle"]["reports"] if r["id"]==q.AUTHOR)
        if row["milestone"]:
            submit(db,self.f.boss,T+10,context,[assess(row,"advance")])

    def test_author_cannot_omit_required_subjects_even_before_a_mistaken_pass(self):
        with self.reopen() as db:
            before=org_growth.baseline(db,store.member(db,q.AUTHOR))[0]
            assignment=q.assigned(db)
            for task in (RED,dict(q.TASK,targets=q.TARGETS[:-1]+[dict(q.TARGETS[0],subject="Rose")]),
                         dict(q.TASK,verify="Check Red."),dict(q.TASK,brief="Check Red.")):
                with self.subTest(task=task),self.assertRaises(store.Conflict):
                    self.f.launch(db,choice=task)
            self.assertEqual(org_sessions.reserved(db,T),0)
            self.assertFalse(db.execute("SELECT 1 FROM org_sessions").fetchone())
            self.assertEqual(org_research.board(db)[0]["subjects"],NAMES)
            job=self.f.launch(db)
            self.assertEqual(org_research.binding(db,job)["scope_id"],assignment["scope_id"])
            self.f.finish(db,job,history=q.observed(text=q.REPORT.splitlines()[0],pages=q.PAGES[:1]))
            self.assertEqual(self.f.review(db,q.vote(job,evidence=q.EVIDENCE[:1])),"pending")
            self.promote(db)
        with self.reopen() as db:
            self.assertEqual((count(db),org_reviews.level(db,q.AUTHOR)),(0,0))
            self.assertEqual(org_growth.baseline(db,store.member(db,q.AUTHOR))[0],before)
            self.assertIsNone(org_reviews._proof(db,q.AUTHOR))

    def test_full_scope_and_sourced_negative_survive_review_and_restart(self):
        with self.reopen() as db:
            before=org_growth.baseline(db,store.member(db,q.AUTHOR))[0]
            job=self.f.launch(db)
            self.f.finish(db,job)
            self.assertEqual(self.f.review(db,q.vote(job)),"met")
            self.promote(db)
        with self.reopen() as db:
            self.assertEqual(count(db),1)
            self.assertEqual(org_growth.baseline(db,store.member(db,q.AUTHOR))[0],before+1)
            card,=org_sessions.cards(db,T+10)
            self.assertEqual(card["research_scope"]["subjects"],NAMES)
            self.assertEqual(card["research_scope"]["reviewer"],"owner")
            self.assertEqual(card["quality"]["unknown"],0)
            self.assertTrue(card["quality"]["credit"])

    def test_explicit_narrowing_is_a_new_version_before_execution(self):
        with self.reopen() as db:
            original=q.assigned(db)
            old=self.f.offer(db,q.AUTHOR)
            change=dict(**original,reason="Evaluate the oldest client by itself.",subjects=["Blue"])
            with self.assertRaises(store.Conflict):
                owner(db,"confirm",**change)
            with self.assertRaises(store.Conflict):
                owner(db,"amend",brief=q.BRIEF,criterion=q.CRITERION,**change)
            edited=owner(db,"amend",brief="Check Blue in isolation.",
                         criterion="Give one sourced finding for Blue.",**change)
            self.assertEqual(edited["scope_revision"],2)
            self.assertFalse(org_quality.current(db,old[0],T))
            with self.assertRaises(store.Conflict):
                self.f.launch(db,choice=dict(q.TASK,**original),prior=old)
            with self.assertRaises(store.Conflict):
                owner(db,"decline",**original,reason="Stale tab")
        with self.reopen() as db:
            offered=self.f.offer(db,q.AUTHOR)
            scope=offered[0]["research_assignment"]
            self.assertEqual(scope["subjects"],["Blue"])
            task=dict(q.TASK,helpers=0,targets=[q.TARGETS[1]],scope_id=scope["scope_id"],scope_revision=2,
                      brief=scope["brief"],verify=scope["criterion"])
            job=self.f.launch(db,prior=offered,choice=task)
            self.f.finish(db,job,q.REPORT.splitlines()[1].replace("[2 no]","[1 no]"),helpers=0)
            self.assertEqual(self.f.review(db,q.vote(job,evidence=[dict(q.EVIDENCE[1],target=1)])),"met")
            self.assertEqual(org_research.binding(db,job)["scope_revision"],2)
            with self.assertRaises(store.Conflict):
                self.f.launch(db,prior=offered,choice=task)
        with self.reopen() as db:
            self.assertEqual(count(db),1)
            rows=db.execute("SELECT decision,reviewer,reason FROM org_research_versions ORDER BY revision")
            self.assertEqual([tuple(r) for r in rows],[("assign","owner",""),("amend","owner",change["reason"])])

    def test_author_can_add_a_test_but_extra_rows_cannot_earn_duplicate_credit(self):
        with self.reopen() as db:
            first=self.f.launch(db)
            self.f.finish(db,first)
            self.assertEqual(self.f.review(db,q.vote(first)),"met")
            extra=dict(q.TARGETS[0],subject="Violet")
            job=self.f.launch(db,choice=dict(q.TASK,targets=q.TARGETS+[extra]))
            claim="Violet v7 returned a hash."
            url="https://violet.example/guide"
            observation=q.observed(q.REPORT+"\n[5 yes] "+claim+" "+url,targets=q.TARGETS+[extra],pages=q.PAGES+[url])
            self.f.finish(db,job,history=observation)
            self.assertEqual(self.f.review(db,q.vote(job)),"pending")
            self.assertEqual(self.f.review(db,q.vote(job,evidence=q.EVIDENCE+[
                dict(target=5,disposition="yes",quote=claim)])),"met")
            self.assertEqual(count(db),1)

    def test_unsourced_unknown_duplicate_or_crossed_finding_cannot_advance(self):
        cases=[
            dict(pages=q.PAGES[:-1]),
            dict(text=q.REPORT.replace("[3 yes]","[3 unknown]")),
            dict(text=q.REPORT+"\n"+q.REPORT.splitlines()[0]),
            dict(text=q.REPORT.replace("[2 no] Blue","[2 no] Red"))]
        for details in cases:
            with self.subTest(details=details),self.reopen() as db:
                job=self.f.launch(db)
                self.f.finish(db,job,history=q.observed(**details))
                self.assertEqual(self.f.review(db,q.vote(job)),"pending")
                self.assertEqual(self.f.review(db,q.vote(job,outcome="uncertain",complete=False,evidence=[])),"uncertain")
        with self.reopen() as db:
            self.assertEqual(count(db),0)
            self.assertIsNone(org_reviews._proof(db,q.AUTHOR))

    def test_retry_inherits_original_pin_and_cannot_change_subjects(self):
        with self.reopen() as db:
            job=self.f.launch(db)
            self.f.finish(db,job,q.REPORT.splitlines()[0])
            decision=q.vote(job,outcome="revise",route="helpers",cents=15,complete=False,evidence=q.EVIDENCE[:1])
            self.assertEqual(self.f.review(db,decision),"revise")
        with self.reopen() as db:
            retry=dict(q.TASK,brief="Try another manual.",cents=10,followup=job)
            with self.assertRaises(store.Conflict):
                self.f.launch(db,choice=dict(retry,targets=q.TARGETS[:1]))
            after=self.f.launch(db,choice=retry)
            self.assertEqual(org_research.binding(db,after),org_research.binding(db,job))
            self.f.finish(db,after)
            self.assertEqual(self.f.review(db,q.vote(after)),"met")
            self.assertEqual(count(db),1)

    def test_legacy_milestone_and_promotion_need_new_evidence_after_upgrade(self):
        with self.reopen() as db:
            job=self.f.launch(db)
            self.f.finish(db,job)
            self.assertEqual(self.f.review(db,q.vote(job)),"met")
            self.promote(db)
            self.assertEqual(org_reviews.level(db,q.AUTHOR),1)
            # A previous installation has grades, observations and credit but
            # no assignment provenance. Never grandfather or infer the scope.
            for table in ("claims","tasks","versions","scopes"):
                db.execute("DROP TABLE org_research_"+table)
            self.assertEqual(count(db),0)
        with self.reopen() as db:
            org_quality.install(db)
            org_quality.install(db)
            self.assertEqual(count(db),0)
            self.assertEqual(org_reviews.level(db,q.AUTHOR),0)
            self.assertTrue(org_reviews._evidence(db,q.AUTHOR)["reassessment"])
            card,=org_sessions.cards(db,T+20)
            self.assertEqual((card["quality"]["status"],card["research_scope"]),("unscored",None))
            self.assertEqual(db.execute("SELECT count(*) FROM org_milestones WHERE kind='verified'").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_research_versions").fetchone()[0],0)
            fresh=self.f.launch(db)
            self.f.finish(db,fresh)
            self.assertEqual(self.f.review(db,q.vote(fresh)),"met")
            self.assertEqual(count(db),1)

    def test_reviewer_rechecks_pinned_scope_at_commit_and_after_promotion(self):
        with self.reopen() as db:
            job=self.f.launch(db)
            self.f.finish(db,job)
            inbox=self.f.offer(db,self.f.boss)[0]
            db.execute("DELETE FROM org_research_tasks WHERE job=?",(job,))
            self.assertFalse(org_quality.current(db,inbox,T+5))
            self.assertEqual(self.f.review(db,q.vote(job)),"pending")
            second=self.f.launch(db)
            self.f.finish(db,second)
            self.assertEqual(self.f.review(db,q.vote(second)),"met")
            self.promote(db)
            db.execute("UPDATE org_sessions SET verify='Different criterion' WHERE id=?",(second,))
        with self.reopen() as db:
            self.assertEqual(count(db),0)
            self.assertEqual(org_reviews.level(db,q.AUTHOR),0)

    def test_identical_rephrased_and_reordered_reports_do_not_multiply_credit(self):
        counts=[]
        for order,changed in ((range(4),False),(range(4),False),(range(4),"."),
                              ([3,1,0,2],"reword"),([2,0,1,3],"new")):
            with self.reopen() as db:
                targets=[dict(q.TARGETS[i]) for i in order]
                lines=[]
                evidence=[]
                pages=[]
                for j,i in enumerate(order,1):
                    name=targets[j-1]["subject"]
                    finding=dict(q.EVIDENCE[i],target=j)
                    url=q.PAGES[i]
                    if changed=="reword":
                        targets[j-1]["test"]="Is the method available?"
                        finding["quote"]=name+" produced a positive result." if finding["disposition"]=="yes" else name+" lacked this method."
                        url=url.replace("example","EXAMPLE")+"/?utm_source=copy#section"
                    if changed=="new" and i==1:
                        url="https://independent.example/blue/v8"
                    lines.append(f'[{j} {finding["disposition"]}] {finding["quote"]} {url}')
                    evidence.append(finding)
                    pages.append(url)
                job=self.f.launch(db,choice=dict(q.TASK,targets=targets,helpers=0))
                report="\n".join(lines)+("." if changed=="." else "")
                self.f.finish(db,job,history=q.observed(report,targets=targets,pages=pages,helper=""))
                self.assertEqual(self.f.review(db,q.vote(job,evidence=evidence)),"met")
                counts.append(count(db))
        self.assertEqual(counts,[1,1,1,1,2])
        with self.reopen() as db:
            tasks=sorted(org_sessions.cards(db,T+20),key=lambda row:row["id"])
            self.assertEqual([r["quality"]["credit"] for r in tasks],[True,False,False,False,True])

    def test_inverting_the_question_does_not_create_an_observation(self):
        with self.reopen() as db:
            baseline=self.f.launch(db)
            self.f.finish(db,baseline)
            self.assertEqual(self.f.review(db,q.vote(baseline)),"met")
        with self.reopen() as db:
            tests=[dict(t,test="Is this method missing from the public client?") for t in q.TARGETS]
            inverted=self.f.launch(db,choice=dict(q.TASK,targets=tests,helpers=0))
            evidence=deepcopy(q.EVIDENCE)
            lines=[]
            for finding,url in zip(evidence,q.PAGES,strict=True):
                finding["disposition"]="no" if finding["disposition"]=="yes" else "yes"
                lines.append(f'[{finding["target"]} {finding["disposition"]}] {finding["quote"]} {url}')
            self.f.finish(db,inverted,history=q.observed("\n".join(lines),targets=tests,helper=""))
            self.assertEqual(self.f.review(db,q.vote(inverted,evidence=evidence)),"met")
            self.assertEqual(count(db),1)

    def test_multiple_opened_sources_have_order_independent_identity(self):
        other="https://manual.example/red?a=1&b=2"
        reordered="https://manual.example/red?b=2&a=1"
        with self.reopen() as db:
            for first,second in ((q.PAGES[0],other),(reordered,q.PAGES[0]),(q.PAGES[0],q.PAGES[0])):
                job=self.f.launch(db)
                report=q.REPORT.replace(q.PAGES[0],first+" "+second)
                self.f.finish(db,job,history=q.observed(report,pages=q.PAGES+[other,reordered]))
                self.assertEqual(self.f.review(db,q.vote(job)),"met")
                self.assertEqual(count(db),1)


class IndependentReview(TestCase):
    def setUp(self):
        f=self.f=turns.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.host()
        with store.database(f.path,write=True) as db:
            db.execute("UPDATE org_minds SET next_at=?,review_at=0",(f.now+3600,))
            db.execute("UPDATE org_minds SET next_at=0 WHERE id=?",(q.AUTHOR,))
            self.boss=store.member(db,q.AUTHOR)["parent_id"]
            q.Quality().configure(db,f.swarm.org_api_model)

    def host(self):
        f=self.f
        f.swarm.org_cloud_engineering=True
        f.swarm.org_parallelism=2
        f.swarm.org_shutdown=Event()
        with store.database(f.path,write=True) as db:
            org_capacity.start(db,2,f.now,deployment="",ceiling=2)

    def propose(self):
        f=self.f
        self.assertTrue(f.tick(task=RED))
        self.assertEqual(f.sent[-1]["you"]["id"],q.AUTHOR)
        self.assertIsNone(cloud_sessions._claim(f.swarm,lambda:f.now))
        item,=cloud_briefing.read(f.swarm,f.now)["research"]
        self.assertEqual((item["decision"],item["subjects"]),("propose",["Red"]))
        with store.database(f.path) as db:
            self.assertEqual(org_sessions.reserved(db,f.now),0)
            self.assertFalse(db.execute("SELECT id FROM org_sessions").fetchone())
        return dict(scope_id=item["scope_id"],scope_revision=item["scope_revision"],
                    decision="confirm",subjects=NAMES,reason="The comparison requires all four clients.",**READ_ONLY)

    def test_agent_proposal_then_independent_enumeration_and_execution_across_restart(self):
        f=self.f
        vote=self.propose()
        f.restart()
        self.host()
        self.assertTrue(f.tick(after=5,task=IDLE,research_review=vote))
        offer=f.sent[-1]["research_review"]
        self.assertEqual(f.sent[-1]["you"]["id"],self.boss)
        self.assertEqual(offer["criterion"],q.CRITERION)
        self.assertNotIn("subjects",offer)
        grant,=cloud_briefing.read(f.swarm,f.now)["research"]
        self.assertEqual((grant["subjects"],grant["scope_revision"],grant["reviewer"]),(NAMES,2,self.boss))
        f.restart()
        self.host()
        pin=dict(scope_id=vote["scope_id"],scope_revision=2)
        self.assertTrue(f.tick(after=5,task=dict(RED,**pin)))
        self.assertFalse(f.rows("SELECT id FROM org_sessions"))
        f.ask(q.AUTHOR,"Use all four tests.")
        self.assertTrue(f.tick(after=5,task=dict(q.TASK,**pin)))
        job=cloud_sessions._claim(f.swarm,lambda:f.now+1)
        self.assertTrue(cloud_sessions._begin(SimpleNamespace(swarm=f.swarm),job,lambda:f.now+1))
        self.assertEqual(job["targets"],q.TARGETS)
        self.assertIn(q.CRITERION,cloud_agents.plan(job)["agent"]["instructions"])
        report=replace(q.observed(session_id="trial"),assessment=q.passed("trial"))
        cloud_sessions._record(f.swarm,job,report,lambda:f.now+2)
        f.update("UPDATE org_minds SET next_at=? WHERE id=?",(f.now+3600),q.AUTHOR)
        self.assertTrue(f.tick(after=5,task=IDLE,quality=q.vote(job["id"])))
        self.assertEqual(f.one("SELECT status FROM org_quality")[0],"met")
        self.assertEqual(f.one("SELECT count(*) FROM org_milestones WHERE kind='verified'")[0],1)
        self.assertEqual(cloud_briefing.read(f.swarm,f.now)["research"],[])

    def test_self_foreign_role_and_stale_review_cannot_set_scope(self):
        vote=self.propose()
        f=self.f
        with store.database(f.path,write=True) as db:
            context,schema=q.Quality().offer(db,self.boss)
            cloud_provider._strict(deepcopy(schema["properties"]["research_review"]))
            for actor in (q.AUTHOR,"engineering","marketing"):
                with self.assertRaises(store.Conflict):
                    org_research.review(db,store.member(db,actor),T,context,vote)
            for changes in (dict(scope_id=9),dict(scope_revision=0),dict(subjects=NAMES[1:]),
                            dict(subjects=["Red"," ＲＥＤ "]),dict(decision="amend")):
                with self.subTest(changes=changes),self.assertRaises(ValueError):
                    org_research.review(db,store.member(db,self.boss),T,context,dict(vote,**changes))
            owner(db,"decline",scope_id=1,scope_revision=1,reason="No longer needed.")
            self.assertFalse(org_quality.current(db,context,T))
            with self.assertRaises(store.Conflict):
                org_research.review(db,store.member(db,self.boss),T,context,vote)
            self.assertFalse(org_research.board(db))

    def test_deferral_rotates_two_independent_proposals_without_authorizing_either(self):
        self.propose()
        f=self.f
        with store.database(f.path,write=True) as db:
            other=db.execute("SELECT id FROM org_members WHERE parent_id=? AND active AND id!=? LIMIT 1",
                             (self.boss,q.AUTHOR)).fetchone()[0]
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                VALUES(?,1,?,?,'fixture','completed')""",(other,T,T+60)).lastrowid
            context,_=q.Quality().offer(db,other)
            pending=cloud_turn.stage(db,store.member(db,other),turn,T,context,dict(task=RED))
            self.assertIn("independent",pending.detail)
        idle=dict(scope_id=0,scope_revision=0,decision="",reason="",subjects=[],**READ_ONLY)
        self.assertTrue(f.tick(after=5,task=IDLE,research_review=idle))
        self.assertEqual(f.sent[-1]["research_review"]["author"],q.AUTHOR)
        f.restart()
        self.host()
        with store.database(f.path,write=True) as db:
            item=q.Quality().offer(db,self.boss)[0]["research_review"]
            self.assertEqual(item["author"],other)
            self.assertEqual(len(org_research.board(db)),2)
            for member in (q.AUTHOR,other):
                offer=q.Quality().offer(db,member)[0]
                self.assertIn("research_pending",offer)
                self.assertNotIn("research_assignment",offer)
            self.assertEqual(org_sessions.reserved(db,T),0)

    def test_unfunded_assignment_does_not_wake_the_member_or_start_a_task(self):
        f=self.f
        with store.database(f.path,write=True) as db:
            db.execute("UPDATE org_minds SET next_at=?",(f.now+3600,))
            db.execute("UPDATE org_session_policy SET team_caps=?",(store.compact(
                {store.member(db,q.AUTHOR)["sector"]:0}),))
            q.assigned(db)
        item,=cloud_briefing.read(f.swarm,f.now)["research"]
        self.assertIn("allowance",item["waiting"])
        self.assertFalse(f.tick(after=5))
        self.assertFalse(f.sent)
        self.assertEqual(f.one("SELECT next_at FROM org_minds WHERE id=?",q.AUTHOR)[0],T+3600)
        self.assertFalse(f.rows("SELECT id FROM org_sessions"))

    def test_pre_send_and_in_flight_scope_change_never_launch_old_version(self):
        f=self.f
        with store.database(f.path,write=True) as db:
            pin=q.assigned(db)
        def narrow():
            with store.database(f.path,write=True) as db:
                owner(db,"amend",**pin,brief="Check Red only.",criterion="Report Red support.",
                      subjects=["Red"],reason="Start with one client.")
        self.assertTrue(f.tick(after=5,before=narrow,task=dict(q.TASK,**pin)))
        self.assertFalse(f.sent)
        self.assertFalse(f.rows("SELECT id FROM org_sessions"))
        def close():
            with store.database(f.path,write=True) as db:
                owner(db,"decline",scope_id=pin["scope_id"],scope_revision=2,reason="Stop research.")
        f.ask(q.AUTHOR,"Please start the agreed work.")
        choice=dict(RED,scope_id=pin["scope_id"],scope_revision=2,brief="Check Red only.",verify="Report Red support.")
        self.assertTrue(f.tick(after=5,during=close,task=choice))
        self.assertEqual(len(f.sent),1)
        self.assertFalse(f.rows("SELECT id FROM org_sessions"))
        self.assertEqual(cloud_briefing.read(f.swarm,f.now)["research"],[])

    def test_withdrawn_proposal_input_retires_the_offer_before_commit(self):
        f=self.f
        with store.database(f.path,write=True) as db:
            who=store.member(db,q.AUTHOR)
            note=store.remember(db,T,q.AUTHOR,"personal",who,"note","Source","A relevant finding.","Source")
            context,_=q.Quality().offer(db,q.AUTHOR)
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                VALUES(?,1,?,?,'fixture','completed')""",(q.AUTHOR,T,T+60)).lastrowid
            receipt=cloud_turn.stage(db,who,turn,T,context,dict(task=RED),trace=[("note",note,"full")])
            self.assertEqual(receipt.state,"held")
            offer,_=q.Quality().offer(db,self.boss)
            self.assertIn("research_review",offer)
            org_knowledge.withdraw(db,note,now=T+1)
            self.assertFalse(org_quality.current(db,offer,T+1))
            self.assertNotIn("research_review",q.Quality().offer(db,self.boss)[0])
            card,=org_research.board(db)
            self.assertEqual(card["decision"],"unavailable")
            self.assertNotIn("brief",card)
