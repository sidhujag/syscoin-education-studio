"""Private engineering. Real hosted decisions and receipts with no network, Git or VM."""
from contextlib import nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_ci, cloud_engineering, cloud_github, cloud_learning as desk, cloud_pull
from studio import cloud_provider, cloud_snapshot, cloud_source, org_builder, org_coder, org_engineering, org_grants
from studio import org_initiative as patches, org_patch, org_store as store
from studio import organization, org_dispatch, org_runtime
from tests import test_org_runtime as fixtures
from tests.test_org_grants import payload


REPO, BASE, HEAD = "example/guide", "a"*40, "b"*40
PROPOSE = dict(grant_id=1,issue="Lost precision",observation="0.25000000 displays as 0.25.",
               regression="Preserve all eight decimal places in the display.")
APPROVE = dict(proposal=1,decision="approve",reason="The display contract requires eight places even for exact quarters.")
DECLINE = dict(proposal=1,decision="decline",reason="The reproduction only covers a preview.")
REVISE = dict(predecessor=1,grant_id=1,observation="The exported receipt also truncates 0.25000000 to 0.25.",
              regression=PROPOSE["regression"])
ACCEPT_REVISION = dict(proposal=2,decision="approve",reason="The exported receipt now demonstrates the reported loss.")


class Initiatives(TestCase):
    def setUp(self):
        self.f = f = fixtures.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()  # also refuses sockets, DNS and subprocesses
        f.swarm.org_cloud_engineering=True
        f.swarm.org_deployment="build-1"
        f.update("UPDATE org_api_capacity SET deployment='build-1'")
        os.environ.update(CLOUD_REPOSITORIES=REPO+"@"+BASE,VERCEL_ENV="production",
                          VERCEL_DEPLOYMENT_ID="build-1",VERCEL_PROJECT_ID="offline")
        cloud_source.configure(f.swarm)
        self.wake("rpc")

    def wake(self,member):
        self.f.update("UPDATE org_minds SET next_at=?,review_at=0",self.f.now+86400)
        self.f.update("UPDATE org_minds SET next_at=0 WHERE id=?",member)

    def board(self):
        with store.database(self.f.path) as db:
            return desk.view(db,self.f.now)

    def decide(self,body):
        with store.database(self.f.path,write=True) as db:
            return desk.decide(db,self.f.now,body)

    def permission(self,**changes):
        board=self.board()
        target,=[t for t in board["targets"] if t.get("initiative")]
        options=dict(category="Correctness",goal="Keep displayed amounts precise.",proposals=2,attempts=2,
                     confirm_source=True,confirm_sandbox=True)
        return payload(actor="rpc",team=False,target=target["target"],scope=board["scope"],
                       max_micros=0,limit_micros=0,initiative=True,**dict(options,**changes))

    def withdraw(self,action="revoke"):
        self.decide(dict(action=action,id=1,revision=1,request_id="withdraw"))

    def propose(self,**changes):
        self.decide(self.permission(**changes))
        self.assertTrue(self.f.tick(repo_change=PROPOSE))
        self.assertEqual(self.f.one("SELECT actor,reviewer FROM org_patch_proposals")[0],"rpc")
        self.assertFalse(self.f.rows("SELECT * FROM org_coding"))

    def queue(self,**changes):
        self.propose(**changes)
        self.assertTrue(self.f.tick(after=10,repo_change=APPROVE))
        self.assertEqual(self.f.one("SELECT status FROM org_coding")[0],"queued")

    def decline(self,**changes):
        self.propose(**changes)
        self.assertTrue(self.f.tick(after=10,repo_change=DECLINE))
        self.assertEqual(self.f.one("SELECT decision FROM org_patch_proposals")[0],"decline")

    def reopen(self):
        f=self.f
        # No fresh Start or owner permission. Keep the active deployment binding.
        store.init(f.path,f.now)
        worker=fixtures.hosted(f.path,Path(__file__).resolve().parents[1]/"sources")
        worker.org_api_request=f.request
        worker.org_api_model=f.swarm.org_api_model
        worker.org_cloud_engineering=True
        worker.org_deployment="build-1"
        f.swarm=worker

    def job(self):
        return self.f.one("SELECT * FROM org_coding ORDER BY id DESC LIMIT 1")

    def owner_issue(self,**changes):
        reg=self.f.one("SELECT registration FROM org_repositories WHERE name=?",REPO)[0]
        self.f.owner_action("code_issue",repo=REPO,base=BASE,registration=reg,model=self.f.swarm.org_api_model,
                            approved=True,confirm_source=True,confirm_sandbox=True,submit_pr=False,**changes)

    def owner_review(self,decision,head=HEAD):
        job=self.job()
        self.f.owner_action("review_code",approved=True,job_id=job["id"],case_id=job["case_id"],
                            revision=job["revision"],decision=decision,head=head,note="Cover a zero amount too.")

    def build(self, *, failures=0, head=HEAD, withdraw_at=None, timeout=False, draft=None, diff=b"+  show eight places\n"):
        f=self.f
        calls,starts=[],[]
        def provider(name,model,context,schema,instructions,**options):
            self.assertEqual(name,"engineering_issue")
            options["before_send"]()
            return {},fixtures.USAGE
        def solve(work,issue,*,ask,feedback):
            calls.append((issue,feedback))
            ask({},dict(type="object"),"Review the formatting contract.")
            return dict(changes=["format.py"],tests=["test_display.py"],title="Preserve precision",
                        summary="Fixed display precision.",drafts=[])
        def run(work,base,commit,tests,commands,folder,guard,*,on_start,studio,**options):
            self.assertFalse(studio)
            evidence={}
            for phase in org_engineering._LOCAL:
                guard()
                on_start(phase)
                starts.append(phase)
                if len(starts)==withdraw_at:
                    self.withdraw()
                real=1 if phase=="reproduction" else 0
                bad=len(calls)<=failures and phase=="focused"
                log=b"Check failed for zero." if bad else b"Checked."
                (folder/(phase+".log")).write_bytes(log)
                evidence[phase]=dict(status="failed" if bad else "passed",expected=real,exit=1 if bad else real,
                                     commit=base if phase=="reproduction" else commit,log_sha256=sha256(log).hexdigest())
                if timeout and phase=="repeat":
                    evidence[phase].update(status="timeout",exit=None)
            return evidence
        f.now+=10
        with (patch.object(f.swarm,"org_api_request",provider),
              patch.object(cloud_source,"checkout",return_value=nullcontext(f.path.parent)),
              patch.object(cloud_source,"verify",return_value="offline"),
              patch.object(org_patch,"checkout",side_effect=lambda source,base,work:work.mkdir()),
              patch.object(org_patch,"commit",return_value=head),
              patch.object(org_engineering,"_diff",return_value=diff),
              patch.object(cloud_ci,"preflight"),patch.object(cloud_ci,"run",side_effect=run),
              patch.object(org_coder,"solve",side_effect=solve),
              patch.object(cloud_pull,"capture",return_value=draft) as capture,
              patch.object(cloud_pull,"record",wraps=cloud_pull.record) as publish):
            self.assertTrue(org_builder.process(f.swarm,lambda:f.now))
            if draft is None:
                capture.assert_not_called()
                publish.assert_not_called()
            else:
                capture.assert_called_once()
                publish.assert_called_once()
        return calls,starts

    def test_independent_turn_then_reviewable_receipt_after_bounded_repair(self):
        self.propose()
        f=self.f
        store.init(f.path,f.now)
        self.assertTrue(f.tick(after=10,repo_change=APPROVE))
        self.assertEqual([p["you"]["id"] for p in f.sent],["rpc","engineering"])
        self.assertEqual(f.sent[1]["private_engineering"][0]["review"]["observation"],PROPOSE["observation"])
        self.assertNotEqual(self.job()["engineer_id"],"engineering")
        self.assertEqual(self.job()["submit_pr"],0)
        calls,starts=self.build(failures=1)
        self.assertEqual(len(calls),2)
        self.assertIn("Check failed for zero.",calls[-1][1])
        self.assertEqual(starts,list(org_engineering._LOCAL)*2)
        self.assertEqual((self.job()["status"],self.job()["calls"]),("ready",2))
        self.assertEqual(f.usage()["calls"],4)
        self.assertEqual(f.one("SELECT sandbox_starts FROM org_cloud_jobs")[0],10)
        self.assertIn("Case #1 · ready",self.board()["grants"][0]["initiative"]["latest"])
        with store.database(f.path) as db:
            row,=cloud_engineering._rows(db,1)
            job=cloud_engineering._job(db,row,cloud_engineering._repositories(db),detail=True)
            self.assertTrue(job["reviewable"])
            self.assertEqual(job["head"],HEAD)
        with self.assertRaises(ValueError):
            self.owner_review("accept",BASE)
        self.owner_review("accept")
        self.assertEqual(self.job()["status"],"accepted")
        with self.assertRaises(ValueError):
            self.owner_review("accept")
        self.assertEqual(len(f.rows("SELECT * FROM org_code_reviews")),1)

    def test_no_private_or_revision_draft_with_independent_draft_grant(self):
        os.environ["CLOUD_DRAFT_REPOSITORIES"]=json.dumps({REPO:{"branch":"main","checks":{"ci":"checks"}}})
        self.enterContext(patch.object(cloud_github,"factory",return_value=object()))
        self.queue()
        self.assertFalse(self.f.rows("SELECT 1 FROM sqlite_master WHERE name='org_drafts'"))
        self.decide(payload(actor=self.job()["engineer_id"],team=False,scope=self.board()["scope"],request_id="write"))
        self.build()
        self.owner_review("revise")
        self.owner_issue(case_id=1,revision=2,previous_job_id=1,description="Please account for zero.")
        self.assertFalse(self.f.rows("SELECT 1 FROM sqlite_master WHERE name='org_drafts'"))
        calls,_=self.build(head="c"*40)
        self.assertEqual(calls[0][0]["previous"]["review_note"],"Cover a zero amount too.")
        self.assertEqual(self.job()["status"],"ready")
        with self.assertRaises(ValueError):
            self.owner_review("accept")
        self.owner_review("accept","c"*40)
        self.owner_issue(description="Check the documentation separately.")
        self.assertEqual(self.f.one("SELECT job FROM org_drafts")[0],3)

    def test_one_attempt_cap(self):
        self.queue(attempts=1)
        calls,starts=self.build(failures=1)
        self.assertEqual((len(calls),len(starts),self.job()["status"]),(1,5,"failed"))
        self.assertFalse(self.job()["patch"])
        self.assertFalse(org_builder.process(self.f.swarm,lambda:self.f.now+500))

    def test_two_failed_attempts_end_the_job(self):
        self.queue()
        calls,starts=self.build(failures=2)
        self.assertEqual((len(calls),len(starts),self.job()["status"]),(2,10,"failed"))
        self.assertFalse(self.job()["patch"])
        self.assertFalse(org_builder.process(self.f.swarm,lambda:self.f.now+500))

    def test_inconclusive_checks_do_not_start_paid_repair(self):
        self.queue()
        calls,starts=self.build(timeout=True)
        self.assertEqual((len(calls),len(starts),self.job()["status"]),(1,5,"failed"))
        self.assertIn("inconclusive",self.job()["detail"])

    def test_full_job_headroom_required_before_approval(self):
        f=self.f
        f.update("UPDATE org_control SET budget=6")
        f.update("UPDATE org_api_start SET budget=6")
        self.propose()
        f.tick(after=10,repo_change=APPROVE)
        self.assertEqual(f.usage()["calls"],2)
        self.assertFalse(f.rows("SELECT * FROM org_coding"))
        self.assertFalse(f.one("SELECT decision FROM org_patch_proposals")[0])

    def test_stop_and_fresh_start_do_not_renew_the_old_permission(self):
        self.queue()
        f=self.f
        before=self.board()["grants"][0]["target"]
        f.owner_action("stop")
        f.owner_action("start",budget=96)
        self.assertNotEqual(before,self.permission()["target"])
        self.assertFalse(self.board()["grants"][0]["available"])
        self.assertEqual(self.job()["status"],"stale")
        self.assertFalse(org_builder.process(f.swarm,lambda:f.now+100))

    def test_expiry_stops_before_checkout(self):
        self.queue()
        expiry=self.board()["grants"][0]["expires_at"]
        self.assertFalse(org_builder.process(self.f.swarm,lambda:expiry))
        self.assertEqual(self.job()["status"],"stale")

    def test_changed_reporting_line_stops_before_checkout(self):
        self.queue()
        f=self.f
        f.update("UPDATE org_members SET parent_id='engineering' WHERE id='rpc'")
        self.assertFalse(org_builder.process(f.swarm,lambda:f.now+5))
        self.assertEqual(self.job()["status"],"stale")
        self.assertEqual(f.usage()["calls"],2)

    def test_departed_team_author_does_not_consume_the_rest_of_the_grant(self):
        from studio import org_access
        f=self.f
        self.decide(dict(self.permission(proposals=4),actor="engineering",team=True))
        self.assertTrue(f.tick(repo_change=PROPOSE))
        with store.database(f.path,write=True) as db:
            successor=store.retire(db,f.now,store.member(db,"rpc"),"Replacement requested",True,owner=True)
        self.reopen()
        grant,=self.board()["grants"]
        self.assertEqual(grant["initiative"]["used"],1)
        self.assertIn("author no longer eligible",grant["initiative"]["latest"])
        with store.database(f.path) as db:
            self.assertFalse(list(patches._available(db,successor,f.now)))
            self.assertFalse(any("review" in item for item in patches._available(db,"engineering",f.now)))
            member=store.member(db,"auxpow")
            view=org_access.lookup(db,member,"@access",f.now)
            self.assertEqual(view["grants"][0]["state"],"ready")
            self.assertEqual(view["grants"][0]["remaining"],3)
        self.wake("auxpow")
        self.assertTrue(f.tick(after=10,repo_change=dict(PROPOSE,issue="Truncation in the CSV exporter")))
        peer,=f.sent[-1]["private_engineering"]
        self.assertFalse({"review","reconsider"} & peer.keys())
        self.assertEqual(self.board()["grants"][0]["initiative"]["used"],2)
        self.assertTrue(f.tick(after=10,repo_change=dict(APPROVE,proposal=2)))
        self.assertEqual([tuple(row) for row in f.rows(
            "SELECT actor,decision,job FROM org_patch_proposals ORDER BY id")],
            [("rpc","",None),("auxpow","approve",1)])

    def test_manager_cannot_review_own_proposal(self):
        f=self.f
        self.wake("engineering")
        self.decide(dict(self.permission(),actor="engineering"))
        f.tick(repo_change=PROPOSE)
        author,reviewer=f.one("SELECT actor,reviewer FROM org_patch_proposals")
        self.assertNotEqual(author,reviewer)
        self.assertEqual(author,"engineering")
        f.tick(after=10,repo_change=APPROVE)
        self.assertEqual(f.sent[-1]["you"]["id"],reviewer)
        self.assertNotEqual(self.job()["engineer_id"],reviewer)

    def test_revocation_while_preparing_does_not_charge_or_offer_on_restart(self):
        f=self.f
        self.decide(self.permission())
        f.tick(before=self.withdraw,repo_change=PROPOSE)
        self.assertFalse(f.sent)
        self.assertFalse(f.usage()["calls"])
        store.init(f.path,f.now+20)
        self.wake("rpc")
        f.tick(after=60)
        self.assertNotIn("private_engineering",f.sent[-1])
        self.assertFalse(f.rows("SELECT * FROM org_patch_proposals"))

    def test_withdraw_during_checks_stops_before_next_vm(self):
        self.queue()
        calls,starts=self.build(withdraw_at=2)
        self.assertEqual((len(calls),len(starts),self.job()["status"]),(1,2,"stale"))
        self.assertFalse(self.job()["patch"])

    def test_withdraw_after_queue(self):
        self.queue()
        self.withdraw("pause")
        self.assertEqual(self.job()["status"],"stale")
        self.assertFalse(org_builder.process(self.f.swarm,lambda:self.f.now+10))

    def test_withdraw_during_review(self):
        self.propose()
        self.f.tick(after=10,during=self.withdraw,repo_change=APPROVE)
        self.assertFalse(self.f.rows("SELECT * FROM org_coding"))
        self.assertFalse(self.f.one("SELECT decision FROM org_patch_proposals")[0])

    def test_same_owner_assignment_arriving_during_review_wins(self):
        self.propose()
        def owner_first():
            self.owner_issue(description="Lost precision\nVerify the amount display.")
        self.f.tick(after=10,during=owner_first,repo_change=APPROVE)
        self.assertEqual(len(self.f.rows("SELECT * FROM org_coding")),1)
        self.assertEqual(self.job()["description"],"Lost precision\nVerify the amount display.")
        self.assertIsNone(self.f.one("SELECT job FROM org_patch_proposals")[0])

    def test_pending_private_assignment_is_not_duplicated_by_a_new_owner_issue(self):
        self.queue()
        self.reopen()
        with self.assertRaisesRegex(ValueError,"case #1"):
            self.owner_issue(description=" LOST   precision\nTest this too.")
        self.assertEqual(len(self.f.rows("SELECT * FROM org_coding")),1)
        self.owner_issue(description="Lost precision in a separate feature")
        self.assertEqual(len(self.f.rows("SELECT * FROM org_coding")),2)

    def _cancel_and_retry(self,private_first):
        if private_first:
            self.queue()
        else:
            self.owner_issue(description="Lost precision\nReview the receipt.")
        old=self.job()
        self.f.owner_action("cancel_coding",job_id=old["id"],case_id=old["case_id"],revision=old["revision"])
        if private_first:
            self.owner_issue(description="Lost precision\nCheck the full amount.")
        else:
            self.wake("rpc")
            self.decide(self.permission())
            self.assertTrue(self.f.tick(after=10,repo_change=PROPOSE))
            self.assertTrue(self.f.tick(after=10,repo_change=APPROVE))
        self.reopen()
        with self.assertRaisesRegex(ValueError,"case #2"):
            self.owner_issue(case_id=old["case_id"],revision=old["revision"],previous_job_id=old["id"],
                             description="Also check the decimal places.")
        self.assertEqual([r[0] for r in self.f.rows("SELECT id FROM org_coding WHERE status='queued'")],[2])

    def test_retry_after_owner_replaced_cancelled_private_case(self):
        self._cancel_and_retry(True)

    def test_retry_after_private_work_replaced_cancelled_owner_case(self):
        self._cancel_and_retry(False)

    def test_previous_registration_local_owner_patch_allows_fresh_proposal(self):
        self.owner_issue(description="Lost precision\nCheck the receipt.")
        self.build(draft="")
        self.assertEqual(self.job()["status"],"ready")
        os.environ["CLOUD_ENGINEERING_PROFILES"]=json.dumps({REPO:dict(profile="pali-ts",snapshot="new")})
        cloud_source.configure(self.f.swarm)
        self.reopen()
        self.wake("rpc")
        self.decide(self.permission())
        self.assertTrue(self.f.tick(after=10,repo_change=PROPOSE))
        self.assertTrue(self.f.tick(after=10,repo_change=APPROVE))
        self.assertEqual(self.job()["case_id"],2)

    def test_stale_review_and_duplicate_proposal_cannot_queue(self):
        self.queue()
        f=self.f
        earlier=f.sent[1]
        self.build()
        self.wake("engineering")
        f.tick(after=10,during=lambda:self.repeat(earlier,APPROVE))
        self.assertEqual(f.sent[-1]["you"]["id"],"engineering")
        self.assertEqual(len(f.rows("SELECT * FROM org_coding")),1)
        self.owner_review("accept")
        self.wake("rpc")
        f.tick(after=10,repo_change=dict(PROPOSE,issue="  LOST  precision "))
        self.assertEqual(len(f.rows("SELECT * FROM org_patch_proposals")),1)
        self.assertEqual(len(f.rows("SELECT * FROM org_grant_claims")),1)

    def repeat(self,context,choice):
        with store.database(self.f.path,write=True) as db:
            turn=db.execute("SELECT id FROM org_turns WHERE status='working'").fetchone()[0]
            self.assertIsInstance(patches.apply(db,context["you"],context,dict(repo_change=choice),
                                                self.f.now,turn),store.Held)

    def test_decision_requires_independent_finding_and_decline_uses_one_slot(self):
        self.propose(proposals=1)
        f=self.f
        f.tick(after=10,repo_change=dict(APPROVE,reason=PROPOSE["observation"]))
        self.assertFalse(f.one("SELECT decision FROM org_patch_proposals")[0])
        self.wake("engineering")
        f.tick(after=10,repo_change=dict(APPROVE,decision="decline",reason="The reproduction only covers a preview."))
        self.assertEqual(f.one("SELECT decision FROM org_patch_proposals")[0],"decline")
        self.assertFalse(f.rows("SELECT * FROM org_coding"))
        self.wake("rpc")
        f.tick(after=10)
        self.assertNotIn("private_engineering",f.sent[-1])
        self.assertEqual(self.board()["grants"][0]["initiative"]["used"],1)

    def test_revision_after_decline_keeps_history_and_waits_for_a_fresh_review(self):
        f=self.f
        self.decline()
        original=f.one("SELECT * FROM org_patch_proposals")
        receipt=f.one("SELECT * FROM org_grant_claims")
        self.reopen()
        self.assertTrue(f.tick(after=10,repo_change=REVISE))
        prior,=f.sent[-1]["private_engineering"][0]["reconsider"]
        self.assertEqual((prior["id"],prior["issue"],prior["observation"],prior["reason"]),
                         (1,PROPOSE["issue"],PROPOSE["observation"],DECLINE["reason"]))
        self.assertEqual(f.one("SELECT * FROM org_patch_proposals WHERE id=1"),original)
        self.assertEqual(f.one("SELECT * FROM org_grant_claims WHERE id=1"),receipt)
        self.assertEqual(tuple(f.one("SELECT predecessor,issue,decision,job FROM org_patch_proposals WHERE id=2")),
                         (1,PROPOSE["issue"],"",None))
        self.assertEqual(len(f.rows("SELECT * FROM org_grant_claims")),2)
        self.assertFalse(f.rows("SELECT * FROM org_coding"))
        initiative=self.board()["grants"][0]["initiative"]
        self.assertEqual(initiative["used"],2)
        self.assertIn("Proposal #2 revises #1",initiative["latest"])
        for c in f.sent:
            cloud_provider._strict(patches._choice(c["private_engineering"]))
        self.reopen()
        self.assertTrue(f.tick(after=10,repo_change=ACCEPT_REVISION))
        self.assertEqual([p["you"]["id"] for p in f.sent],["rpc","engineering"]*2)
        review=f.sent[-1]["private_engineering"][0]["review"]
        self.assertEqual(review["previous"],prior)
        self.assertEqual(review["observation"],REVISE["observation"])
        self.assertEqual(self.job()["submit_pr"],0)
        self.assertIn(REVISE["observation"],self.job()["description"])
        self.assertNotIn(DECLINE["reason"],self.job()["description"])
        self.assertEqual(self.job()["request_id"],"private-proposal-2")
        self.build()
        self.assertEqual(self.job()["status"],"ready")
        self.assertEqual(f.usage()["calls"],5)

    def test_legacy_decline_migrates_on_first_return_and_can_improve_regression_only(self):
        with patch.object(patches,"_links"):
            self.decline()
        f=self.f
        self.reopen()
        self.assertFalse(f.rows("SELECT 1 FROM pragma_table_info('org_patch_proposals') WHERE name='predecessor'"))
        self.assertTrue(f.tick(after=10,repo_change=dict(REVISE,observation=PROPOSE["observation"],
                                     regression="Check exported and preview amounts for zero and exact quarters.")))
        self.assertEqual([tuple(r) for r in f.rows("SELECT id,predecessor FROM org_patch_proposals ORDER BY id")],
                         [(1,None),(2,1)])
        self.assertFalse(f.rows("PRAGMA foreign_key_check"))

    def test_signed_observation_is_new_proof_but_another_minus_glyph_is_not(self):
        f=self.f
        self.decide(self.permission(proposals=3))
        example="Input 0.25000000 renders as 0.25."
        signed=example.replace("Input ","Input −")
        self.assertTrue(f.tick(repo_change=dict(PROPOSE,observation=example)))
        self.assertTrue(f.tick(after=10,repo_change=DECLINE))
        self.assertTrue(f.tick(after=10,repo_change=dict(REVISE,observation=signed)))
        self.assertEqual(self.board()["grants"][0]["initiative"]["used"],2)
        self.assertTrue(f.tick(after=10,repo_change=dict(DECLINE,proposal=2)))
        review=f.sent[-1]["private_engineering"][0]["review"]
        self.assertEqual((review["previous"]["observation"],review["observation"]),(example,signed))
        duplicate=dict(REVISE,predecessor=2,observation=signed.replace("−","-"))
        self.assertTrue(f.tick(after=10,repo_change=duplicate))
        self.assertEqual(self.board()["grants"][0]["initiative"]["used"],2)
        self.assertEqual(len(f.rows("SELECT id FROM org_grant_claims")),2)
        self.assertFalse(f.rows("SELECT id FROM org_coding"))

    def test_repetition_and_cosmetic_edits_cannot_spend_a_proposal_slot(self):
        self.decline()
        f=self.f
        for choice in (PROPOSE,dict(REVISE,observation=PROPOSE["observation"]),
                       dict(REVISE,observation=PROPOSE["observation"].upper()+"!",regression=PROPOSE["regression"]+"  …"),
                       dict(REVISE,observation=PROPOSE["regression"],regression=PROPOSE["observation"])):
            self.wake("rpc")
            self.assertTrue(f.tick(after=10,repo_change=choice))
            self.assertEqual(len(f.rows("SELECT * FROM org_patch_proposals")),1)
            self.assertEqual(len(f.rows("SELECT * FROM org_grant_claims")),1)
            self.assertFalse(f.rows("SELECT * FROM org_coding"))
        self.wake("rpc")
        self.assertTrue(f.tick(after=10,repo_change=REVISE))
        self.assertEqual(self.board()["grants"][0]["initiative"]["used"],2)

    def test_stale_replays_and_recycled_prior_proof_cannot_fork_a_chain(self):
        self.decline(proposals=5)
        f=self.f
        f.tick(after=10,repo_change=REVISE)
        packet=f.sent[-1]
        f.tick(after=10,repo_change=dict(DECLINE,proposal=2))
        third=dict(REVISE,predecessor=2,observation="A zero receipt shortens to 0.0 in both export formats.")
        f.tick(after=10,during=lambda:self.repeat(packet,REVISE),repo_change=third)
        f.tick(after=10,repo_change=dict(DECLINE,proposal=3))
        f.tick(after=10,repo_change=dict(REVISE,predecessor=3))
        self.assertEqual([tuple(r) for r in f.rows("SELECT id,predecessor FROM org_patch_proposals ORDER BY id")],
                         [(1,None),(2,1),(3,2)])
        self.assertEqual(len(f.rows("SELECT * FROM org_grant_claims")),3)

    def test_declined_revisions_remain_subject_to_the_rolling_daily_limit(self):
        f=self.f
        self.decide(dict(self.permission(),day_limit=1))
        f.tick(repo_change=PROPOSE)
        f.tick(after=10,repo_change=DECLINE)
        f.tick(after=10)
        self.assertNotIn("private_engineering",f.sent[-1])
        self.wake("rpc")
        f.tick(after=store.DAY-20,repo_change=REVISE)
        self.assertEqual(len(f.rows("SELECT * FROM org_patch_proposals")),2)

    def test_retired_unreviewed_submission_only_returns_under_fresh_scope(self):
        self.propose(proposals=1)
        f=self.f
        for pin in ("d"*40,BASE):
            os.environ["CLOUD_REPOSITORIES"]=REPO+"@"+pin
            cloud_source.configure(f.swarm)
        self.assertFalse(self.board()["grants"][0]["available"])
        self.withdraw()
        self.wake("engineering")
        f.tick(after=10)
        self.assertNotIn("private_engineering",f.sent[-1])
        renewal=dict(self.permission(proposals=1),request_id="fresh-grant")
        receipt=self.decide(renewal)
        self.reopen()
        self.assertEqual(self.decide(renewal),receipt)
        self.wake("rpc")
        f.tick(after=10,repo_change=dict(REVISE,grant_id=2))
        self.assertEqual(f.sent[-1]["private_engineering"][0]["reconsider"][0]["status"],"retired")
        self.assertEqual([tuple(r) for r in f.rows("SELECT grant_id,predecessor,reviewed FROM org_patch_proposals ORDER BY id")],
                         [(1,None,None),(2,1,None)])
        self.assertFalse(f.rows("SELECT * FROM org_coding"))
        f.tick(after=10,repo_change=ACCEPT_REVISION)
        self.assertEqual(self.job()["status"],"queued")
        self.assertEqual([g["initiative"]["used"] for g in self.board()["grants"]],[1,1])

    def test_lost_revision_review_waits_for_explicit_resume_and_never_queues_twice(self):
        class WorkerLost(BaseException): pass
        def lose_reply():
            raise WorkerLost()
        self.decline()
        f=self.f
        f.tick(after=10,repo_change=REVISE)
        with self.assertRaises(WorkerLost):
            f.tick(after=10,during=lose_reply,repo_change=ACCEPT_REVISION)
        old=f.sent[-1]
        f.now+=org_runtime.LEASE+1
        self.reopen()
        with store.database(f.path) as db:
            held,=org_dispatch.held(db,f.now)
            request=dict(action="resume_turn",turn_id=held["turn_id"],request_id="resume-review",
                         version=store.settings(db)["version"],confirm_spend=True)
        self.assertEqual(held["member_id"],"engineering")
        self.assertFalse(f.tick())
        self.assertFalse(f.rows("SELECT * FROM org_coding"))
        receipt=organization.act(f.swarm,request,now=f.now)
        self.reopen()
        self.assertEqual(receipt,organization.act(f.swarm,request,now=f.now))
        self.assertTrue(f.tick(after=10,repo_change=ACCEPT_REVISION))
        self.assertEqual(old["private_engineering"],f.sent[-1]["private_engineering"])
        self.assertEqual(receipt,organization.act(f.swarm,request,now=f.now))
        self.build()
        self.wake("engineering")
        with patch.object(self,"repeat",wraps=self.repeat) as repeat:
            self.assertTrue(f.tick(after=10,during=lambda:self.repeat(old,ACCEPT_REVISION)))
            repeat.assert_called_once()
        self.assertEqual(self.job()["status"],"ready")
        self.assertEqual(len(f.rows("SELECT * FROM org_coding")),1)
        self.assertEqual(len(f.rows("SELECT * FROM org_grant_claims")),2)
        self.assertEqual([tuple(r) for r in f.rows("SELECT decision,reviewed FROM org_patch_proposals ORDER BY id")],
                         [("decline",2),("approve",5)])

    def test_claimed_owner_case_or_uncertain_job_blocks_a_return_without_using_a_slot(self):
        f=self.f
        self.decline()
        def duplicate():
            self.owner_issue(description="  LOST  precision  \nCheck the amount export.")
        self.assertTrue(f.tick(after=10,during=duplicate,repo_change=REVISE))
        self.assertEqual(self.job()["status"],"queued")
        f.update("UPDATE org_coding SET status='uncertain',head=?,submit_pr=1",HEAD)
        self.wake("rpc")
        packet=f.sent[-1]
        self.assertTrue(f.tick(after=10,during=lambda:self.repeat(packet,REVISE)))
        self.assertEqual(f.sent[-1]["you"]["id"],"rpc")
        self.assertNotIn("reconsider",f.sent[-1]["private_engineering"][0])
        self.assertEqual(self.job()["status"],"uncertain")
        self.assertEqual(len(f.rows("SELECT * FROM org_grant_claims")),1)
        self.assertEqual(len(f.rows("SELECT * FROM org_patch_proposals")),1)

    def test_peer_grant_does_not_disclose_previous_findings_or_allow_a_reset(self):
        f=self.f
        self.decline()
        self.assertTrue(f.tick(after=10))  # Let the author receive their private finding.
        self.decide(dict(self.permission(),actor="auxpow",request_id="peer"))
        self.wake("auxpow")
        self.assertTrue(f.tick(after=10))
        self.assertEqual(f.sent[-1]["you"]["id"],"auxpow")
        offer,=f.sent[-1]["private_engineering"]
        self.assertNotIn("reconsider",offer)
        self.wake("auxpow")
        self.assertTrue(f.tick(after=10,repo_change=dict(PROPOSE,grant_id=2,observation=REVISE["observation"])))
        self.assertEqual(len(f.rows("SELECT * FROM org_patch_proposals")),1)
        self.assertEqual(len(f.rows("SELECT * FROM org_grant_claims")),1)

    def test_renewed_permission_and_stale_review_do_not_revive_the_old_decision(self):
        f=self.f
        self.decline()
        self.assertTrue(f.tick(after=10,during=self.withdraw,repo_change=REVISE))
        self.assertEqual(len(f.rows("SELECT * FROM org_grant_claims")),1)
        self.assertEqual(len(f.rows("SELECT * FROM org_patch_proposals")),1)
        self.decide(dict(self.permission(),request_id="new-authority"))
        self.wake("rpc")
        self.assertTrue(f.tick(after=10,repo_change=dict(REVISE,grant_id=2)))
        self.assertTrue(f.tick(after=10,repo_change=dict(ACCEPT_REVISION,reason=DECLINE["reason"])))
        self.assertFalse(f.rows("SELECT * FROM org_coding"))
        self.assertEqual(tuple(f.one("SELECT decision,reviewed FROM org_patch_proposals WHERE id=2")),("",None))
        self.wake("engineering")
        self.assertTrue(f.tick(after=10,repo_change=ACCEPT_REVISION))
        self.assertEqual(self.job()["status"],"queued")

    def test_missing_local_receipt_rolls_back_successor_and_claim_together(self):
        f=self.f
        self.decline()
        with patch.object(org_grants,"finish",return_value=False) as missing:
            self.assertTrue(f.tick(after=10,repo_change=REVISE))
        missing.assert_called_once()
        self.assertEqual(len(f.rows("SELECT * FROM org_patch_proposals")),1)
        self.assertEqual(len(f.rows("SELECT * FROM org_grant_claims")),1)
        self.assertFalse(f.rows("SELECT 1 FROM org_events WHERE title='Review private proposal #2'"))
        self.reopen()
        self.wake("rpc")
        self.assertTrue(f.tick(after=10,repo_change=REVISE))
        self.assertEqual(f.one("SELECT predecessor FROM org_patch_proposals WHERE id=2")[0],1)
        self.assertEqual(len(f.rows("SELECT * FROM org_grant_claims")),2)

    def test_regrant_cannot_bypass_an_unresolved_subject_receipt(self):
        f=self.f
        self.decline()
        subject=f.one("SELECT digest FROM org_patch_proposals")[0]
        target=self.board()["grants"][0]["target"]
        with store.database(f.path,write=True) as db:
            claim=org_grants.claim(db,f.now,"rpc","draft_pr",target,"missing",evidence=subject,grant_id=1)
            self.assertTrue(org_grants.finish(db,f.now,claim,"unknown"))
        self.withdraw()
        self.decide(dict(self.permission(),request_id="fresh-grant"))
        choice=dict(REVISE,grant_id=2)
        self.assertTrue(f.tick(after=10,repo_change=choice))
        self.assertEqual(len(f.rows("SELECT * FROM org_patch_proposals")),1)
        self.assertFalse(f.rows("SELECT * FROM org_grant_claims WHERE grant_id=2"))
        with store.database(f.path,write=True) as db:
            self.assertTrue(org_grants.finish(db,f.now,claim,"failed",spent_micros=0,receipt="confirmed failure"))
        self.wake("rpc")
        self.assertTrue(f.tick(after=10,repo_change=choice))
        self.assertEqual(f.one("SELECT predecessor FROM org_patch_proposals WHERE id=2")[0],1)

    def test_previous_findings_rotate_without_hiding_the_latest_or_exposing_all_history(self):
        f=self.f
        self.decline(proposals=5)
        for ident,issue in ((2,"Group separator"),(3,"Receipt rounding")):
            self.assertTrue(f.tick(after=10,repo_change=dict(PROPOSE,issue=issue)))
            self.assertTrue(f.tick(after=10,repo_change=dict(DECLINE,proposal=ident)))
        seen=set()
        for _ in range(2):
            self.wake("rpc")
            self.assertTrue(f.tick(after=10))
            first,second=f.sent[-1]["private_engineering"][0]["reconsider"]
            self.assertEqual(first["id"],3)
            seen.add(second["id"])
        self.assertEqual(seen,{1,2})

    def test_repinned_source_does_not_reactivate_after_return(self):
        self.queue()
        for pin in ("d"*40,BASE):
            os.environ["CLOUD_REPOSITORIES"]=REPO+"@"+pin
            cloud_source.configure(self.f.swarm)
        self.assertEqual(self.job()["status"],"stale")
        self.assertFalse(self.board()["grants"][0]["available"])
        self.assertFalse(org_builder.process(self.f.swarm,lambda:self.f.now+10))

    def test_profile_snapshot_or_github_policy_changes_need_new_owner_scope(self):
        def profile(snapshot):
            os.environ["CLOUD_ENGINEERING_PROFILES"]=json.dumps({REPO:dict(profile="pali-ts",snapshot=snapshot)})
            cloud_source.configure(self.f.swarm)
        profile("first")
        old=self.permission()
        self.assertIn("Vitest",self.board()["targets"][0]["initiative"]["checks"])
        profile("second")
        with self.assertRaises(ValueError):
            self.decide(old)
        self.propose()
        os.environ["CLOUD_DRAFT_REPOSITORIES"]=json.dumps({REPO:dict(branch="main",checks={"ci":"checks"})})
        self.f.tick(after=10)
        self.assertNotIn("private_engineering",self.f.sent[-1])
        self.assertFalse(self.board()["grants"][0]["available"])

    def test_permission_requires_new_confirmation_and_exact_scope(self):
        for changes in (dict(category="Anything"),dict(attempts=3),dict(proposals=0),dict(proposals=11),
                        dict(confirm_source=False),dict(confirm_sandbox=False),dict(goal=""),dict(publish=True)):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                self.decide(self.permission(**changes))
        body=self.permission()
        with self.assertRaises(ValueError):
            self.decide({k:v for k,v in body.items() if k!="initiative"})
        self.assertEqual(self.decide(body),self.decide(body))
        with store.database(self.f.path) as db:
            self.assertIsNone(org_grants.find(db,self.f.now,"rpc","draft_pr",REPO))
        self.f.stop()
        self.assertFalse(self.board()["grants"][0]["available"])

    def test_never_studio_or_private_group_discussion(self):
        os.environ["CLOUD_REPOSITORIES"]+=","+cloud_snapshot.REPO+"@"+BASE
        cloud_source.configure(self.f.swarm)
        self.decide(self.permission())
        with store.database(self.f.path) as db:
            for context in ({"group_request":{"id":1}},{"huddle":{}},{"voice_request":{"source":"Meet"}}):
                self.assertFalse(patches.offer(db,dict(id="rpc",reading_project=False),context,{},self.f.now))
            self.assertFalse(patches.offer(db,dict(id="rpc",reading_project=True),{}, {},self.f.now))
