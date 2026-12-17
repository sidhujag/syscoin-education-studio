"""A failed draft can lead to one private revision. All external observations are fixtures."""
from hashlib import sha1
import json
import os
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_github, cloud_pull, org_builder, org_ci_followup, org_initiative, org_store as store
from tests import test_org_initiative as fixture
from tests.test_org_grants import payload


REPO,BASE=fixture.REPO,fixture.BASE
PROPOSE=dict(draft_job=1,grant_id=1,observation="The export test loses two trailing zeroes on the smallest value.",
             regression="Keep all eight places in a zero and a fractional amount.")
REVIEW=dict(proposal=1,decision="approve",reason="The documented precision applies to export as well as preview.")


class Followup(TestCase):
    def setUp(self):
        self.setup=setup=fixture.Initiatives()
        self.addCleanup(setup.doCleanups)
        setup.setUp()
        self.f=setup.f
        self.f.update("UPDATE org_minds SET next_at=?,review_at=0",self.f.now+86400)
        os.environ["CLOUD_DRAFT_REPOSITORIES"]=json.dumps({REPO:dict(branch="main",checks={"build":"ci"})})
        self.client=cloud_github.Client(self.get)
        self.enterContext(patch.object(cloud_github,"factory",return_value=self.client))
        self.reopen()
        self.reads=[]

    def reopen(self):
        self.setup.reopen()
        self.f.swarm.org_shutdown=Event()
        self.service=SimpleNamespace(swarm=self.f.swarm,org_pull=self.client)

    def get(self,method,path,body,guard):
        self.reads.append((method,path))
        self.assertEqual(method,"GET")
        self.assertIsNone(body)
        prefix="/repos/"+REPO
        if path==prefix+"/pulls/25":
            return self.pr
        if path.startswith(prefix+"/pulls?"):
            return [self.pr]
        self.assertEqual(path,prefix+"/commits/"+self.head+"/check-runs?filter=latest&per_page=100")
        return self.checks

    def assign(self,*,private=True,unknown=False,attempts=1):
        s=self.setup
        if private:
            s.decide(dict(s.permission(attempts=attempts),actor="engineering",team=True))
        s.decide(payload(scope=s.board()["scope"],request_id="write"))
        s.owner_issue(description="Keep all eight digits of precision in exports.")
        ident="Studio Engineering <studio@example.invalid> 1800000001 +0000"
        raw=f"tree {'d'*40}\nparent {BASE}\nauthor {ident}\ncommitter {ident}\n\nDisplay precision\n"
        self.head=sha1(f"commit {len(raw)}\0".encode()+raw.encode()).hexdigest()
        s.build(head=self.head,draft=raw,diff=b"+  show eight places except for zero\n")
        self.original=s.job()
        self.assertEqual(self.original["status"],"ready",dict(self.original))
        self.pr=dict(number=25,state="open",draft=True,
            head=dict(sha=self.head,repo=dict(full_name=REPO),ref=self.original["branch"]),
            base=dict(sha=BASE,repo=dict(full_name=REPO),ref="main"))
        self.check=dict(name="build",head_sha=self.head,app={"slug":"ci"},status="completed",conclusion="failure")
        self.checks=dict(total_count=1,check_runs=[self.check])
        # Script the original delivery acknowledgement at the worker boundary, never call publish.
        claim=cloud_pull._claim(self.service,self.f.now)
        self.assertEqual(claim["job"],1)
        report=dict(status="draft",ci="pending",head=self.head,number=25,failed=[])
        cloud_pull._save(self.service,claim,self.f.now,None if unknown else report,True)

    def poll(self,after=300):
        self.f.now+=after
        return cloud_pull.tick(self.service,lambda:self.f.now)

    def status(self):
        with store.database(self.f.path) as db:
            return cloud_pull.read(db,self.original,now=self.f.now)

    def propose(self):
        self.assign()
        self.assertTrue(self.poll())
        self.assertIn("recorded",self.status()["followup"])
        self.reopen()
        self.assertTrue(self.f.tick(after=5,report="Engineering is checking the failed build."))
        self.assertEqual(self.f.sent[-1]["you"]["id"],self.original["lead"])
        self.assertTrue(self.f.tick(after=5,repo_change=PROPOSE))
        packet=self.f.sent[-1]
        self.assertEqual(packet["you"]["id"],self.original["engineer_id"])
        self.assertEqual(packet["private_engineering"][0]["failed_draft"],
                        dict(job=1,pull=25,head=self.head,failed=["build"]))
        self.assertEqual(self.setup.job()["id"],1)
        self.assertIn("independent",self.status()["followup"])

    def queue(self):
        self.propose()
        self.reopen()
        self.assertTrue(self.f.tick(after=10,repo_change=REVIEW))
        review=self.f.sent[-1]
        self.assertNotEqual(review["you"]["id"],self.original["engineer_id"])
        self.assertEqual(review["private_engineering"][0]["review"]["failed_draft"]["head"],self.head)
        job=self.setup.job()
        self.assertEqual((job["id"],job["case_id"],job["status"]),(2,2,"queued"))
        self.assertNotEqual(review["you"]["id"],job["engineer_id"])
        self.assertFalse(job["submit_pr"])

    def test_private_repair_uses_fresh_budget_and_review_without_publication(self):
        self.queue()
        self.reopen()
        calls,starts=self.setup.build()
        self.assertEqual((len(calls),len(starts)),(1,5))
        previous=calls[0][0]["previous"]
        self.assertEqual((previous["head"],previous["patch"],previous["ci_failed"]),
                         (self.head,self.original["patch"],["build"]))
        self.assertNotIn("drafts",previous)
        self.assertEqual(self.f.usage()["calls"],5)
        self.assertEqual(self.setup.job()["status"],"ready")
        self.assertNotEqual(self.original["patch"],self.setup.job()["patch"])
        self.assertIn("case #2 · ready",self.status()["followup"])
        self.assertEqual(self.f.one("SELECT count(*) FROM org_drafts")[0],1)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_grant_claims")[0],2)
        self.assertFalse(self.f.rows("SELECT * FROM org_code_reviews"))
        self.assertTrue(self.poll())
        self.assertEqual(len(self.f.rows("SELECT * FROM org_patch_proposals")),1)
        self.assertEqual([m for m,_ in self.reads],["GET"]*4)
        self.setup.owner_review("accept")
        self.assertEqual(self.f.one("SELECT status FROM org_coding WHERE id=1")[0],"ready")

    def test_no_retroactive_access_for_a_new_private_grant(self):
        self.assign(private=False)
        self.setup.decide(dict(self.setup.permission(),actor="engineering",team=True))
        self.assertTrue(self.poll())
        self.assertEqual(self.status()["ci"],"failed")
        self.assertNotIn("followup",self.status())
        with store.database(self.f.path) as db:
            self.assertFalse(org_ci_followup.installed(db))
        self.assertFalse(self.f.rows("SELECT 1 FROM org_patch_proposals"))

    def test_teammates_private_grant_cannot_follow_up_on_my_draft(self):
        self.setup.decide(self.setup.permission())
        self.assign(private=False)
        self.assertNotEqual(self.original["engineer_id"],"rpc")
        self.assertTrue(self.poll())
        self.assertNotIn("followup",self.status())
        self.assertFalse(self.f.rows("SELECT 1 FROM org_patch_proposals"))

    def test_accepting_original_locally_does_not_certify_remote_checks(self):
        self.assign()
        self.setup.owner_review("accept",self.head)
        self.assertTrue(self.poll())
        self.assertEqual(self.status()["ci"],"failed")
        self.assertIn("recorded",self.status()["followup"])
        self.assertEqual(self.setup.job()["status"],"accepted")

    def test_incomplete_cancelled_pending_or_changed_base_cannot_trigger(self):
        self.assign()
        for name,value in (("conclusion","cancelled"),("conclusion","success"),("status","in_progress"),
                           ("app",{"slug":"other"}),("head_sha","c"*40)):
            with self.subTest(name=name,value=value),patch.dict(self.check,{name:value}):
                self.assertTrue(self.poll())
                self.assertNotIn("followup",self.status())
        with patch.dict(self.checks,total_count=2):
            self.assertTrue(self.poll())
            self.assertEqual(self.status()["ci"],"failed")
            self.assertNotIn("followup",self.status())
        with patch.dict(self.pr["base"],sha="e"*40):
            self.assertTrue(self.poll())
            self.assertNotIn("followup",self.status())
        with patch.dict(self.pr,draft=False):
            self.assertTrue(self.poll())
            self.assertNotIn("followup",self.status())
        self.assertTrue(self.poll())
        self.assertIn("recorded",self.status()["followup"])

    def test_unknown_original_waits_for_exact_read_only_reconciliation(self):
        self.assign(unknown=True)
        self.assertEqual(self.status()["state"],"unknown")
        with patch.dict(self.pr["head"],sha="e"*40):
            self.assertTrue(self.poll(60))
            self.assertNotIn("followup",self.status())
        self.reopen()
        self.assertTrue(self.poll(120))
        self.assertEqual(self.status()["ci"],"unknown")
        self.assertNotIn("followup",self.status())
        self.assertTrue(self.poll())
        self.assertIn("recorded",self.status()["followup"])
        self.assertEqual(self.f.one("SELECT count(*) FROM org_grant_claims")[0],1)
        self.assertEqual([r[0] for r in self.reads],["GET"]*4)

    def test_decline_deduplicates_repeated_poll_and_cannot_be_reopened(self):
        self.propose()
        self.assertTrue(self.f.tick(after=10,repo_change=fixture.DECLINE))
        self.assertIn("declined",self.status()["followup"])
        for _ in range(2):
            self.reopen()
            self.assertTrue(self.poll())
            with store.database(self.f.path) as db:
                offer,=org_initiative._available(db,self.original["engineer_id"],self.f.now)
                self.assertFalse({"failed_draft","reconsider","review"} & offer.keys())
        self.assertEqual(self.f.one("SELECT count(*) FROM org_patch_proposals")[0],1)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_coding")[0],1)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_grant_claims")[0],2)

    def test_changed_draft_before_review_and_restoring_it_cannot_revive_the_offer(self):
        self.propose()
        self.pr["head"]["sha"]="e"*40
        self.assertTrue(self.poll())
        self.assertTrue(self.status()["unconfirmed"])
        self.pr["head"]["sha"]=self.head
        self.assertTrue(self.poll())
        self.reopen()
        with store.database(self.f.path) as db:
            self.assertFalse(org_ci_followup.current(db,1,self.f.now))
            self.assertFalse(any("review" in item for item in org_initiative._available(db,"engineering",self.f.now)))
        self.assertFalse(self.f.one("SELECT decision FROM org_patch_proposals")[0])

    def test_green_check_during_independent_review_cannot_queue(self):
        self.propose()
        def green():
            self.check["conclusion"]="success"
            self.assertTrue(self.poll(290))
        self.assertTrue(self.f.tick(after=10,repo_change=REVIEW,during=green))
        self.assertEqual(self.status()["ci"],"passed")
        self.assertIn("stopped",self.status()["followup"])
        private,=[g["initiative"] for g in self.setup.board()["grants"] if g.get("initiative")]
        self.assertIn("CI evidence changed",private["latest"])
        self.assertFalse(self.f.one("SELECT decision FROM org_patch_proposals")[0])
        self.assertEqual(self.setup.job()["id"],1)

    def test_owner_revision_supersedes_the_private_proposal(self):
        self.propose()
        self.setup.owner_review("revise",self.head)
        with store.database(self.f.path) as db:
            self.assertFalse(org_ci_followup.current(db,1,self.f.now))
        self.assertFalse(self.f.one("SELECT decision FROM org_patch_proposals")[0])

    def assert_held(self):
        self.reopen()
        with store.database(self.f.path) as db:
            self.assertFalse(any("review" in o for o in org_initiative._available(db,"engineering",self.f.now)))
        private,=[g["initiative"] for g in self.setup.board()["grants"] if g.get("initiative")]
        self.assertIn("draft or permission no longer current",private["latest"])
        self.assertIn("stopped",self.status()["followup"])
        self.assertEqual(self.setup.job()["id"],1)

    def test_owner_requests_revision_during_review_holds_both_receipts(self):
        self.propose()
        self.assertTrue(self.f.tick(after=10,repo_change=REVIEW,
                                    during=lambda:self.setup.owner_review("revise",self.head)))
        self.assert_held()
        self.poll()
        self.assert_held()

    def test_revoke_original_grant_holds_both_receipts(self):
        self.propose()
        self.setup.decide(dict(action="revoke",id=2,revision=1,request_id="withdraw-original"))
        self.assert_held()
        self.poll()
        self.assert_held()
        self.f.now+=601
        self.assert_held()
        self.assertIn("no longer current",self.status()["followup"])

    def test_fresh_ci_review_returns_after_a_newer_team_proposal_is_declined(self):
        self.propose()
        self.f.now+=601
        self.reopen()
        self.assertIn("CI refresh required",self.status()["followup"])
        self.setup.wake("rpc")
        self.assertTrue(self.f.tick(after=5,repo_change=fixture.PROPOSE))
        self.assertTrue(self.poll(1))
        self.reopen()
        self.assertTrue(self.f.tick(after=5,repo_change=dict(fixture.DECLINE,proposal=2)))
        self.assertEqual(self.f.sent[-1]["private_engineering"][0]["review"]["id"],2)
        self.reopen()
        private,=[g["initiative"] for g in self.setup.board()["grants"] if g.get("initiative")]
        self.assertIn("Proposal #1",private["latest"])
        self.assertIn("awaiting review",private["latest"])
        self.assertEqual(private["used"],2)
        self.setup.wake(self.original["lead"])
        self.assertTrue(self.f.tick(after=5,repo_change=REVIEW))
        self.assertEqual(self.f.sent[-1]["private_engineering"][0]["review"]["id"],1)
        self.assertEqual(self.setup.job()["status"],"queued")
        self.assertEqual(self.f.one("SELECT count(*) FROM org_drafts")[0],1)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_grant_claims")[0],3)

    def test_no_review_from_an_expired_check_observation(self):
        self.propose()
        with store.database(self.f.path) as db:
            self.assertTrue(org_ci_followup.current(db,1,self.f.now))
            self.assertFalse(org_ci_followup.current(db,1,self.f.now+601))

    def test_grant_revocation_before_dispatch_cancels_without_an_extra_charge(self):
        self.queue()
        self.setup.decide(dict(action="revoke",id=2,revision=1,request_id="withdraw-draft"))
        self.reopen()
        self.assertFalse(org_builder.process(self.f.swarm,lambda:self.f.now+5))
        self.assertEqual(self.setup.job()["status"],"stale")
        self.assertEqual(self.f.usage()["calls"],4)

    def test_private_grant_revocation_after_work_begins_stops_before_another_sandbox(self):
        self.queue()
        calls,starts=self.setup.build(withdraw_at=1)
        self.assertEqual((len(calls),len(starts),self.setup.job()["status"]),(1,1,"stale"))
        self.assertFalse(self.setup.job()["patch"])

    def test_no_vm_spend_on_unchanged_failing_patch(self):
        self.queue()
        calls,starts=self.setup.build(diff=self.original["patch"].encode())
        self.assertEqual((len(calls),starts,self.setup.job()["status"]),(1,[],"failed"))
        self.assertIn("unchanged",self.setup.job()["detail"])
        self.assertEqual(self.f.one("SELECT count(*) FROM org_drafts")[0],1)

    def test_explicit_revision_of_private_case_cannot_inherit_original_publication(self):
        self.queue()
        self.setup.build()
        self.setup.owner_review("revise")
        self.setup.owner_issue(case_id=2,revision=2,previous_job_id=2,description="Document the zero case.")
        self.reopen()
        calls,starts=self.setup.build(head="c"*40,diff=b"+  Zero also uses eight places\n")
        self.assertEqual((len(calls),len(starts),self.setup.job()["status"]),(1,5,"ready"))
        self.assertIn("review_note",calls[0][0]["previous"])
        self.assertEqual(self.f.one("SELECT count(*) FROM org_drafts")[0],1)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_grant_claims")[0],2)
        self.assertIn("case #2 · ready",self.status()["followup"])

    def test_failed_private_repair_honours_one_attempt_and_never_requeues(self):
        self.queue()
        calls,starts=self.setup.build(failures=1)
        self.assertEqual((len(calls),len(starts),self.setup.job()["status"]),(1,5,"failed"))
        self.reopen()
        self.assertTrue(self.poll())
        self.assertFalse(org_builder.process(self.f.swarm,lambda:self.f.now+10))
        self.assertEqual(self.f.one("SELECT count(*) FROM org_patch_proposals")[0],1)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_drafts")[0],1)

    def test_stop_and_start_retire_the_old_proposal(self):
        self.propose()
        self.f.owner_action("stop")
        self.assertFalse(self.poll())
        self.f.owner_action("start",budget=96)
        self.assertFalse(self.poll())
        self.assertEqual(self.setup.job()["id"],1)
        self.assertFalse(self.f.one("SELECT decision FROM org_patch_proposals")[0])

    def test_full_private_job_headroom_required_before_review_can_commit(self):
        self.f.update("UPDATE org_control SET budget=8")
        self.f.update("UPDATE org_api_start SET budget=8")
        self.propose()
        self.assertTrue(self.f.tick(after=10,repo_change=REVIEW))
        self.assertEqual(self.f.usage()["calls"],4)
        self.assertEqual(self.setup.job()["id"],1)
        self.assertFalse(self.f.one("SELECT decision FROM org_patch_proposals")[0])

    def test_lost_paid_review_needs_explicit_resume_and_deduplicates(self):
        from studio import org_dispatch, organization, org_runtime
        class WorkerLost(BaseException): pass
        def drop():
            raise WorkerLost
        self.propose()
        f=self.f
        with self.assertRaises(WorkerLost):
            f.tick(after=10,during=drop,repo_change=REVIEW)
        self.assertTrue(self.poll(org_runtime.LEASE+1))
        self.reopen()
        with store.database(f.path) as db:
            held,=org_dispatch.held(db,f.now)
            request=dict(action="resume_turn",turn_id=held["turn_id"],request_id="resume",
                         version=store.settings(db)["version"],confirm_spend=True)
        self.assertEqual(held["member_id"],self.original["lead"])
        self.assertFalse(f.tick())
        self.assertEqual(self.setup.job()["id"],1)
        receipt=organization.act(f.swarm,request,now=f.now)
        self.reopen()
        self.assertEqual(receipt,organization.act(f.swarm,request,now=f.now))
        self.assertTrue(f.tick(after=10,repo_change=REVIEW))
        self.assertEqual(receipt,organization.act(f.swarm,request,now=f.now))
        self.assertEqual(self.setup.job()["id"],2)
        self.assertEqual(f.one("SELECT count(*) FROM org_patch_proposals")[0],1)
        self.assertEqual(f.one("SELECT count(*) FROM org_grant_claims")[0],2)

    def test_changed_scope_or_source_before_a_model_call_does_not_spend(self):
        self.propose()
        f=self.f
        calls=f.usage()["calls"]
        def revoke():
            self.setup.decide(dict(action="pause",id=2,revision=1,request_id="pause-draft"))
        f.tick(after=10,repo_change=REVIEW,before=revoke)
        self.assertEqual(f.usage()["calls"],calls)
        self.assertEqual(self.setup.job()["id"],1)
        self.assertFalse(f.one("SELECT decision FROM org_patch_proposals")[0])

    def test_unsettled_or_mismatched_publication_proof_cannot_be_reused(self):
        self.assign()
        self.assertTrue(self.poll())
        with store.database(self.f.path,write=True) as db:
            actor=self.original["engineer_id"]
            self.assertTrue(org_ci_followup.offer(db,actor,1,self.f.now))
            for table,field,value in (("org_grant_claims","outcome","unknown"),("org_grant_claims","receipt","another"),
                                      ("org_coding","patch","different"),("org_drafts","number",26)):
                with self.subTest(field=field):
                    db.execute("SAVEPOINT changed")
                    db.execute(f"UPDATE {table} SET {field}=?",(value,))
                    self.assertFalse(org_ci_followup.offer(db,actor,1,self.f.now))
                    db.execute("ROLLBACK TO changed")
                    db.execute("RELEASE changed")
            self.assertTrue(org_ci_followup.offer(db,actor,1,self.f.now))
