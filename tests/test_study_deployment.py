"""A checked PR, deployment observation and two-week trial. No Git, PG, providers or sockets."""
from hashlib import sha256
import json
import os
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_github, cloud_learning, cloud_pull, org_engineering
from studio import org_experiments, org_learning, org_store as store, org_study_evidence as pins
from tests import test_org_experiments as agents, test_org_grants as grants, test_org_initiative as coding
from tests import test_org_learning as trials


class Deployment(TestCase):
    def setUp(self):
        self.host=t=coding.Initiatives()
        self.addCleanup(t.doCleanups)
        t.setUp() # All sockets, name resolution and subprocesses are blocked.
        self.f=f=t.f
        f.swarm.org_shutdown=Event()
        self.service=SimpleNamespace(swarm=f.swarm)
        os.environ["CLOUD_DRAFT_REPOSITORIES"]=json.dumps({
            coding.REPO:dict(branch="main",checks={"test":"checks"},environment="staging")})
        with store.database(f.path,write=True) as db:
            org_experiments.install(db)
            grants.issue(db)
        with patch.object(cloud_github,"factory",return_value=True):
            t.owner_issue(description="Keep this issue text private.")
        self.job=t.job()
        # The checkout, five log receipts and PR opening are synthetic. All subsequent
        # GitHub reads use Client.observe with a scripted, read-only transport.
        evidence=dict(automated=True)
        for phase in org_engineering._LOCAL:
            status=int(phase=="reproduction")
            evidence[phase]=dict(status="passed",expected=status,exit=status,log_sha256="3"*64,
                                 commit=coding.BASE if status else coding.HEAD)
        text="+ local patch text"
        with store.database(f.path,write=True) as db:
            receipt=db.execute("""INSERT INTO org_engineering_receipts
                (case_id,case_revision,lead_id,at,repo_digest,base,head,patch_sha256,plan_sha256,phase,evidence)
                SELECT case_id,revision,lead,?,(SELECT identity FROM org_repositories),base,?,?,?,'tested',?
                FROM org_coding WHERE id=1""",(f.now,coding.HEAD,sha256(text.encode()).hexdigest(),
                "2"*64,store.compact(evidence))).lastrowid
            db.execute("UPDATE org_coding SET receipt_id=?,head=?,patch=?,status='ready',updated_at=?",
                       (receipt,coding.HEAD,text,f.now))
            db.execute("UPDATE org_drafts SET head=?,state='queued',due=?",(coding.HEAD,f.now))
        task=cloud_pull._claim(self.service,f.now)
        cloud_pull._save(self.service,task,f.now,dict(number=5,head=coding.HEAD,status="draft",ci="unknown"),True)
        self.release="d"*40
        self.merge="c"*40
        self.environment_status="success"

    def transport(self,method,path,body,guard):
        self.assertEqual(method,"GET")
        repo=dict(full_name=coding.REPO)
        responses={
            "/pulls/5":dict(number=5,head=dict(sha=coding.HEAD,ref=self.job["branch"],repo=repo),
                base=dict(sha=coding.BASE,ref="main",repo=repo),state="closed",merged=True,merge_commit_sha=self.merge),
            f"/commits/{coding.HEAD}/check-runs?filter=latest&per_page=100":dict(total_count=1,check_runs=[
                dict(name="test",app=dict(slug="checks"),head_sha=coding.HEAD,status="completed",conclusion="success")]),
            "/releases/latest":dict(tag_name="v0.7.1",draft=False,prerelease=False,published_at="2026-02-19"),
            "/git/ref/tags/v0.7.1":dict(object=dict(type="commit",sha=self.release)),
            f"/compare/{self.merge}...{self.release}?per_page=1":dict(status="ahead",merge_base_commit=dict(sha=self.merge)),
            "/deployments?environment=staging&per_page=1":[dict(id=54,environment="staging",sha=self.release)],
            "/deployments/54/statuses?per_page=1":[dict(state=self.environment_status)]}
        return responses[path.removeprefix("/repos/"+coding.REPO)]

    def poll(self,after=300):
        self.f.now+=after
        task=cloud_pull._claim(self.service,self.f.now)
        self.assertTrue(task)
        report=cloud_github.Client(self.transport).observe(task,self.assertFalse)
        cloud_pull._save(self.service,task,self.f.now,report,False)

    def begin(self):
        self.poll()
        self.actor=self.job["engineer_id"]
        self.now=self.f.now
        db=self.enterContext(store.database(self.f.path,write=True))
        self.db=db
        self.offer,=pins.deployments(db,self.now,self.actor)
        self.version=self.offer["deployment"]
        self.design=trials.with_control(db,self.now,dict(agents.DESIGN,artifact=self.offer["artifact"]),self.actor)
        return db

    def act(self,who,choice):
        context,_,guide=agents.packet(self.db,self.now,who)
        packet=context["experiments"]
        if choice["action"]=="start":
            choice["reviewers"]=packet["task"]["candidates"][:1]
        self.assertNotIn("local patch text",str(packet))
        self.assertIn("causation",guide)
        result=org_experiments.apply(self.db,store.member(self.db,who),self.now,context,dict(study=choice))
        self.assertNotIsInstance(result,store.Held,result)
        return packet

    def review(self,**method):
        self.begin()
        self.design.update(method)
        proposal=self.act(self.actor,self.design)
        self.assertEqual(proposal["deployments"],[self.offer])
        task=self.act(self.actor,dict(action="start"))["task"]
        self.assertEqual(task["deployment"],self.version)
        study=org_learning.get(self.db,self.now,task["id"])
        self.assertNotIn("deployment",str(agents.packet(self.db,self.now,"marketing")[0]))
        self.assertEqual(cloud_learning.view(self.db,self.now)["studies"][0]["deployment"],self.version)
        org_learning.act(self.db,self.now+1,"owner",dict(action="observe",id=study["id"],
            revision=study["revision"],numerator=5,denominator=6,source_ref="cohort delta"))
        self.now=study["end"]
        self.db.commit()
        org_learning.tick(self.db,self.now)
        reviewer,=org_experiments.due(self.db,self.now)
        self.assertNotEqual(reviewer,self.actor)
        vote=self.act(reviewer,agents.GOOD)["task"]
        self.assertEqual(vote["deployment"],self.version)
        self.assertEqual((vote["observed"]["numerator"],vote["baseline"]["numerator"]),(5,2))
        self.act(self.actor,agents.ADOPT)
        self.db.commit()
        return study["id"]

    def test_independent_member_repeats_only_the_offered_deployment_method_after_restart(self):
        key=self.review(tools=["Checklist"],cases=["Check the selected network label"])
        f=self.f
        f.now=self.now+1
        self.host.wake("operations")
        request="Check the study on "+self.design["subject"]+" for an independent repeat."
        f.ask("operations",request)
        f.restart()
        with store.database(f.path) as db:
            ctx,_,guide=agents.packet(db,f.now,"operations",messages=[dict(sender="owner",body=request)])
            info=ctx["experiments"]
            self.assertNotIn("deployments",info)
            self.assertIn("prior_id",guide)
            lesson=info["lessons"][0]
            self.assertEqual(lesson["id"],key)
            control=info["owner_controls"][0]
            repeat=dict(self.design,prior_id=lesson["id"],baseline=control["baseline"],baseline_ref=control["baseline_ref"])
            for field in ("artifact","method","cases","tools","consequential","minimum","threshold","stop_rule","stop_loss"):
                self.assertEqual(lesson[field],repeat[field])
        self.assertTrue(f.tick(study=repeat))
        sent,=f.sent
        self.assertEqual(sent["you"]["id"],"operations")
        self.assertEqual(sent["experiments"]["lessons"][0],lesson)
        self.assertNotIn("deployments",sent["experiments"])
        f.restart()
        new=f.one("SELECT id FROM org_studies WHERE author='operations' AND status='proposed'")[0]
        with store.database(f.path) as db:
            prior=org_learning.get(db,f.now,key)
            proposal=org_learning.get(db,f.now,new)
            self.assertEqual((proposal["reused_from"],proposal["method_digest"],proposal["deployment"]),
                             (key,prior["method_digest"],self.version))
            self.assertFalse(proposal["verified"])

    def test_visible_lesson_is_not_general_deployment_permission(self):
        key=self.review()
        with store.database(self.f.path,write=True) as db:
            who=store.member(db,"operations")
            ctx=agents.packet(db,self.now,"operations")[0]
            control=ctx["experiments"]["owner_controls"][0]
            repeat=dict(self.design,prior_id=key,baseline=control["baseline"],baseline_ref=control["baseline_ref"])
            for change in [dict(prior_id=0),dict(prior_id=key-1),dict(method="Another test"),dict(tools=["Other"]),
                           dict(cases=["Different sample"]),dict(artifact=repeat["artifact"]+"0"),dict(threshold=1)]:
                with self.subTest(change=change):
                    result=org_experiments.apply(db,who,self.now,ctx,dict(study=dict(repeat,**change)))
                    self.assertIsInstance(result,store.Held)
            db.execute("UPDATE org_drafts SET tries=1")
            self.assertFalse(org_experiments.current(db,self.now,ctx))
            self.assertIsInstance(org_experiments.apply(db,who,self.now,ctx,dict(study=repeat)),store.Held)
            self.assertFalse(db.execute("SELECT 1 FROM org_studies WHERE author='operations'").fetchone())

    def test_screened_deployment_method_cannot_be_selected_by_guess(self):
        key=self.review(cases=["Contact admin@example.invalid"])
        with store.database(self.f.path,write=True) as db:
            ctx=agents.packet(db,self.now,"operations")[0]
            self.assertNotIn("admin@example.invalid",str(ctx))
            self.assertNotIn("method",ctx["experiments"]["lessons"][0])
            repeat=dict(self.design,prior_id=key)
            result=org_experiments.apply(db,store.member(db,"operations"),self.now,ctx,dict(study=repeat))
            self.assertIsInstance(result,store.Held)

    def test_withheld_deployment_never_updates_shared_outcomes_or_weekly_priorities(self):
        key=self.review()
        with store.database(self.f.path) as db:
            def packet(**scope):
                return agents.packet(db,self.now,"coordinator",messages=[dict(sender="owner",body=f"Study #{key}")],
                    shared_outcome=dict(priority="Test one quickstart"),
                    studio=dict(signals=dict(weekly=dict(adoption=dict(priority="Test one quickstart")))),**scope)[0]
            for scope in (dict(group_request=True),dict(meet=True),dict(voice_request=dict(source="Google Meet"))):
                with self.subTest(scope=scope):
                    shared=packet(**scope)
                    self.assertNotIn("experiments",shared)
                    for target in (shared["shared_outcome"],shared["studio"]["signals"]["weekly"]["adoption"]):
                        self.assertEqual(target,dict(priority="Test one quickstart"))
            private=packet(voice_request=dict(source="Studio call"))
            self.assertIn(self.design["subject"],private["shared_outcome"]["priority"])
            self.assertIn("5/6",private["studio"]["signals"]["weekly"]["adoption"]["measure"])

    def test_real_observation_chain_to_measured_comparison_and_withdrawal(self):
        key=self.review()
        self.assertEqual(self.version,dict(repo=coding.REPO,pull=5,tag="v0.7.1",release=self.release,
                                          id=54,environment="staging",observed_at=self.f.now))
        with store.database(self.f.path) as cold:
            card=next(r for r in cloud_learning.view(cold,self.now)["studies"] if r["id"]==key)
            self.assertTrue(card["verified"] and card["meets_threshold"])
            self.assertEqual((card["change_pp"],card["method"]),(50,self.design["method"]))
            self.assertEqual(card["deployment"],self.version)
            for hidden in ("local patch text","issue text private","cohort delta","work_pin","method_digest"):
                self.assertNotIn(hidden,str(card))
            ctx=agents.packet(cold,self.now,"community")[0]
            lesson=ctx["experiments"]["lessons"][0]
            self.assertEqual(lesson["deployment"],self.version)
            self.assertEqual((lesson["observed"]["numerator"],lesson["baseline"]["numerator"]),(5,2))
            focus=agents.packet(cold,self.now,"coordinator",messages=[dict(sender="owner",body=f"Study #{key}")])[0]
            self.assertEqual(focus["experiments"]["requested"]["deployment"],self.version)
            for channel in ("group_request","meet"):
                public=agents.packet(cold,self.now,"coordinator",messages=[dict(sender="owner",body=f"Study #{key}")],
                                     **{channel:True})[0]
                self.assertNotIn("deployment",str(public))
        self.environment_status="failure"
        self.poll(3600)
        with store.database(self.f.path) as cold:
            self.assertFalse(org_experiments.current(cold,self.now,ctx))
            self.assertFalse(org_experiments.current(cold,self.now,focus))
            self.assertFalse(org_learning.lessons(cold,self.now))
            with self.assertRaises(store.Conflict):
                org_learning.get(cold,self.now,key,"marketing")
            card=next(r for r in cloud_learning.view(cold,self.now)["studies"] if r["id"]==key)
            self.assertEqual(card["status"],"withdrawn")
            self.assertFalse(card["verified"] or card["lesson"] or card.get("deployment") or card.get("method"))
            self.assertEqual(card["observed"]["denominator"],0)
        self.assertEqual(org_learning.tick(self.db,self.now),1)
        self.assertEqual(org_learning.tick(self.db,self.now),0)

    def worker(self,mutation):
        self.begin().commit()
        self.host.wake(self.actor)
        self.f.ask(self.actor,"What onboarding experiment is worth running?")
        self.f.restart()
        change=lambda: self.f.update("UPDATE org_drafts SET tries=1")
        self.assertTrue(self.f.tick(study=self.design,**({mutation:change} if mutation else {})))
        self.assertEqual(len(self.f.sent),int(mutation!="before"))
        if self.f.sent:
            self.assertEqual(self.f.sent[0]["experiments"]["deployments"],[self.offer])
        self.assertEqual(self.f.one("SELECT status FROM org_turns")[0],"interrupted" if mutation else "completed")
        self.assertEqual(self.f.one("SELECT count(*) FROM org_studies WHERE status='proposed'")[0],
                         int(not mutation))

    def test_worker_proposal_after_restart(self):
        self.worker(None)

    def test_worker_checks_before_provider_authorization(self):
        self.worker("before")

    def test_worker_checks_before_saving_the_proposal(self):
        self.worker("during")

    def test_open_or_tag_alone_and_an_unrelated_role_cannot_propose(self):
        f=self.f
        with store.database(f.path) as db:
            self.assertFalse(pins.deployments(db,f.now,"coordinator"))
        self.environment_status="failure"
        self.poll()
        with store.database(f.path) as db:
            self.assertFalse(pins.deployments(db,f.now,"coordinator"))
        self.environment_status="success"
        self.poll(3600)
        with store.database(f.path,write=True) as db:
            offered,=pins.deployments(db,f.now,"coordinator")
            self.assertEqual(pins.deployments(db,f.now,self.job["lead"]),[offered])
            self.assertFalse(pins.deployments(db,f.now,"marketing"))
            for actor,source,ref in (("marketing","owner",offered["artifact"]),
                    ("coordinator","simulation",offered["artifact"]),("coordinator","owner","deployment:1/v:fake")):
                with self.subTest(actor=actor,source=source),self.assertRaises(store.Conflict):
                    org_learning.act(db,f.now,actor,dict(agents.DESIGN,source=source,artifact=ref))

    def test_repeated_matching_observation_preserves_version_and_policy_revocation_withholds_it(self):
        db=self.begin()
        db.commit()
        self.poll(3600)
        self.assertEqual(pins.deployments(db,self.f.now,self.actor),[self.offer])
        with patch.dict(os.environ,{"CLOUD_DRAFT_REPOSITORIES":"{}"}):
            self.assertFalse(pins.deployments(db,self.f.now,self.actor))
            with self.assertRaises(store.Conflict):
                org_learning.act(db,self.f.now,self.actor,self.design)

    def test_retag_before_proposal_rejects_stale_offer(self):
        db=self.begin()
        ctx=agents.packet(db,self.now,self.actor)[0]
        db.commit()
        self.release="e"*40
        self.poll(3600)
        self.now=self.f.now
        self.assertFalse(org_experiments.current(db,self.now,ctx))
        self.assertIsInstance(org_experiments.apply(db,store.member(db,self.actor),self.now,ctx,
                              dict(study=self.design)),store.Held)
        with self.assertRaises(store.Conflict):
            org_learning.act(db,self.now,self.actor,self.design)
        current,=pins.deployments(db,self.now,self.actor)
        self.assertNotEqual(current["artifact"],self.offer["artifact"])
        self.assertEqual(current["deployment"]["release"],self.release)

    def test_receipt_ledger_drift_blocks_review_even_before_tick(self):
        db=self.begin()
        self.act(self.actor,self.design)
        role=self.act(self.actor,dict(action="start"))["task"]
        org_learning.act(db,self.now+1,"owner",dict(action="observe",id=role["id"],revision=2,
                         numerator=5,denominator=6,source_ref="completed count"))
        self.now=role["end"]
        reviewer,=org_experiments.due(db,self.now)
        ctx=agents.packet(db,self.now,reviewer)[0]
        self.assertEqual(ctx["experiments"]["task"]["deployment"],self.version)
        for change in (
                "UPDATE org_drafts SET tries=1",
                "UPDATE org_drafts SET binding='stale'",
                "UPDATE org_drafts SET scope='changed'",
                "UPDATE org_drafts SET updated=updated+1",
                "UPDATE org_drafts SET report=json_set(report,'$.environment','prod')",
                "UPDATE org_drafts SET report=json_set(report,'$.tag','v0.7.2')",
                "UPDATE org_drafts SET report=json_set(report,'$.deployment',55)",
                "UPDATE org_drafts SET report=json_set(report,'$.release',head)",
                "UPDATE org_drafts SET report=json_set(report,'$.ci','failed')",
                "UPDATE org_drafts SET report=json_remove(report,'$.release')",
                "UPDATE org_grant_claims SET outcome='unknown'",
                "UPDATE org_grant_claims SET receipt='unrelated'",
                "UPDATE org_coding SET patch='corrected diff'",
                "UPDATE org_engineering_receipts SET phase='stale'",
                "UPDATE org_engineering_receipts SET evidence=json_set(evidence,'$.full.log_sha256',plan_sha256)",
                "UPDATE org_cases SET revision=revision+1"):
            with self.subTest(change=change):
                db.execute("SAVEPOINT change")
                try:
                    db.execute(change)
                    self.assertFalse(org_experiments.current(db,self.now,ctx))
                    self.assertIsInstance(org_experiments.apply(db,store.member(db,reviewer),self.now,ctx,
                                                               dict(study=agents.GOOD)),store.Held)
                    self.assertEqual(org_learning.get(db,self.now,role["id"])["status"],"withdrawn")
                finally:
                    db.execute("ROLLBACK TO change")
                    db.execute("RELEASE change")
        self.assertTrue(org_experiments.current(db,self.now,ctx))

    def test_loaned_deployment_is_not_independent_evidence_from_its_author(self):
        db=self.begin()
        proposal=org_learning.act(db,self.now,"coordinator",dict(self.design,consequential=True))
        with self.assertRaises(store.Conflict):
            org_learning.get(db,self.now,proposal["id"],"marketing")
        task=agents.packet(db,self.now,"coordinator")[0]["experiments"]["task"]
        self.assertNotIn(self.actor,task["candidates"])
        with self.assertRaises(store.Conflict):
            org_learning.act(db,self.now,"coordinator",dict(action="start",id=proposal["id"],revision=1,
                             reviewers=[self.actor,"developers"]))


class OwnerEvidence(TestCase):
    def test_guide_reference_and_historical_title_omit_source_and_body(self):
        from tests import test_org_guide_methods as guides, test_org_guides
        g=guides.GuideMethods()
        self.addCleanup(g.doCleanups)
        g.setUp()
        kept=g.adopt(1)
        g.card("trial_revision",1,title="Draft replacement")
        report=org_learning.get(g.db,g.t.now,kept["id"])
        card=cloud_learning._study(report,g.db)
        self.assertEqual(card["deliverable"],dict(kind="Reference guide",title="Word counts",version=1))
        for private in (test_org_guides.URL,"Draft replacement",test_org_guides.CARD["example"],"work_pin"):
            self.assertNotIn(private,str(card))
        g.card("withdraw",2)
        after=cloud_learning._study(org_learning.get(g.db,g.t.now,kept["id"]),g.db)
        self.assertNotIn("deliverable",after)
        self.assertNotIn("method",after)

    def test_calculation_and_method_are_scoped_and_screened(self):
        from studio import org_work
        t=trials.Learning()
        self.addCleanup(t.doCleanups)
        t.setUp()
        def calculation(title,prior=0):
            prepared=org_work.prepare(dict(kind="program",title=title,body="Do not copy this data.",
                code="return sum(data['numbers'])",fixture='{"numbers":[3,4]}',revision_of=prior),{})
            return org_work.save(t.db,t.now,store.member(t.db,"rpc"),prepared,[])
        first=calculation("Count independent results")
        active=t.propose(artifact=f"work:{first}/v:1")
        card=cloud_learning._study(active,t.db)
        self.assertEqual(card["deliverable"],dict(kind="Checked calculation",title="Count independent results",version=1))
        self.assertEqual(card["method"],trials.DESIGN["method"])
        self.assertNotIn("Do not copy",str(card))
        self.assertNotIn("numbers",str(card))
        other=calculation("Private address user@example.invalid",first)
        self.assertNotIn("deliverable",cloud_learning._study(t.read(active),t.db))
        redacted=t.propose(artifact=f"work:{other}/v:2",method="Private contacts user@example.invalid")
        card=cloud_learning._study(redacted,t.db)
        self.assertEqual(card["deliverable"],dict(kind="Checked calculation",version=2))
        self.assertNotIn("method",card)
        self.assertNotIn("example.invalid",str(card))

    def test_current_project_title_and_withheld_source(self):
        from tests import test_storyboard
        from studio import org_briefs
        b=test_storyboard.Board()
        self.addCleanup(b.doCleanups)
        b.setUp()
        b.save(links=org_briefs.marketing(None,test_storyboard.NOW)["sources"])
        b.attach()
        b.manager()
        now=test_storyboard.NOW+20
        with b.db() as db:
            row=org_learning.act(db,now,"marketing",dict(trials.DESIGN,action="propose",
                artifact=f"project:{b.project}/work:{b.work}/v:1"))
            current=cloud_learning._study(row,db)
            self.assertEqual(current["deliverable"]["kind"],"Accepted project")
            self.assertEqual(current["deliverable"]["version"],1)
            self.assertNotIn("PRIVATE_",str(current))
        b.action(b.args(),"hold")
        with b.db() as db:
            self.assertNotIn("deliverable",cloud_learning._study(org_learning.get(db,now,row["id"]),db))
