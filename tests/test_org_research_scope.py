"""Research scope decisions, migration and canonical observations, all offline."""
from tests import historical_session_fixture as historical_sessions
from copy import deepcopy
from unittest import TestCase

from studio import org_capacity, org_compute, org_growth, org_knowledge, org_quality, org_research, org_reviews
from studio import org_sessions, org_store as store
from tests import test_org_quality as q
from tests.test_org_reviews import assess, packet, submit
from tests import seeded_roster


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
        seeded_roster.init(self.path,T+9)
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
            self.assertEqual(historical_sessions.reserved(db,T),0)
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
