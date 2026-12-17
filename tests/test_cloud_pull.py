"""Local snapshots and scripted GitHub evidence. No credentials, network or database server."""
from base64 import b64decode
from datetime import datetime
from hashlib import sha1
import json
import os
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_engineering, cloud_github, cloud_pull, cloud_source, org_store
from tests.test_cloud_builder import BuilderFixture, REPO, NOW


def object_id(kind,data):
    return sha1(kind.encode()+b" "+str(len(data)).encode()+b"\0"+data).hexdigest()


class Permission:
    def __init__(self):
        self.grant = 41
        self.revision = 1
        self.claims = []
        self.checks = 0
        self.outcomes = []

    def find(self,db,now,actor,action,repo):
        if self.grant and action=="draft_pr" and repo==REPO:
            return {"id":self.grant,"revision":self.revision}

    def claim(self,db,now,actor,action,repo,request_id,*,evidence,grant_id):
        if self.find(db,now,actor,action,repo) and grant_id==self.grant:
            row=(actor,action,repo,request_id,evidence,grant_id)
            if row not in self.claims:
                self.claims.append(row)
                return len(self.claims)

    def current(self,db,now,key):
        self.checks+=1
        return self.grant and self.claims[key-1][-1]==self.grant

    def finish(self,db,now,key,outcome,*,receipt=""):
        self.outcomes.append((key,outcome,receipt))


class Draft(BuilderFixture,TestCase):
    def workspace(self):
        path=self.home/"state.sqlite"
        org_store.init(path,NOW)
        os.environ.update(CLOUD_DRAFT_TOKEN_FILE="/not-mounted/synthetic",
            CLOUD_DRAFT_REPOSITORIES=json.dumps({REPO:dict(branch="main",checks={"build":"actions"},environment="qa")}))
        return SimpleNamespace(org_database=lambda write=False:org_store.database(path,write=write))

    def setUp(self):
        self.auth=Permission()
        self.enterContext(patch.object(cloud_pull,"_grants",return_value=self.auth))
        unused=self.enterContext(patch.object(cloud_github,"_send",side_effect=AssertionError("No live calls")))
        self.addCleanup(unused.assert_not_called)
        super().setUp()
        self.swarm.org_shutdown=Event()
        self.service=SimpleNamespace(swarm=self.swarm,org_pull=cloud_github.Client(self.transport))
        self.calls=[]
        self.timeout=None
        self.change=lambda path,data: data
        self.pr=None
        self.success=True
        self.merge=None
        self.release="b"*40
        self.prepared=[]

    def run_job(self):
        self.assertTrue(self.process())
        self.job=self.row("SELECT * FROM org_coding ORDER BY id DESC LIMIT 1")
        self.assertEqual(self.job["status"],"ready",self.job["detail"])
        self.draft=self.row("SELECT * FROM org_drafts ORDER BY job DESC LIMIT 1")
        self.assertEqual(self.draft["state"],"queued")
        self.head=self.job["head"]
        self.tree=self.draft["raw"].split()[1]
        self.branch=self.job["branch"]

    def transport(self,method,uri,body,guard):
        if not uri.startswith("/repos/"+REPO+"/"):
            self.fail("unexpected repository")
        path=uri.split("/"+REPO+"/")[1]
        self.calls.append((method,path,body))
        if path=="git/ref/heads/main":
            data=dict(object=dict(type="commit",sha=self.base))
        elif path=="git/ref/heads/"+self.branch:
            data=dict(object=dict(type="commit",sha=self.head))
        elif path=="git/blobs":
            data=dict(sha=object_id("blob",b64decode(body["content"])))
        elif path=="git/trees":
            self.prepared.append(body["tree"])
            data=dict(sha=self.tree)
        elif path=="git/commits":
            def who(item):
                return item["name"]+" <"+item["email"]+"> "+str(int(datetime.fromisoformat(item["date"]).timestamp()))+" +0000"
            raw=(f"tree {body['tree']}\nparent {body['parents'][0]}\nauthor {who(body['author'])}\n"
                 f"committer {who(body['committer'])}\n\n"+body["message"])
            data=dict(sha=object_id("commit",raw.encode()))
        elif path=="git/refs":
            data=dict(ref=body["ref"],object=dict(sha=body["sha"]))
        elif path=="pulls":
            self.pr=dict(number=24+len(self.prepared),draft=body["draft"],state="open",
                head=dict(sha=self.head,ref=body["head"],repo=dict(full_name=REPO)),
                base=dict(sha=self.base,ref=body["base"],repo=dict(full_name=REPO)))
            data=self.pr
        elif path.startswith("pulls?"):
            data=[self.pr] if self.pr else []
        elif path=="pulls/"+str(self.pr["number"]):
            data=dict(self.pr)
            if self.merge:
                data.update(state="closed",merged=True,merge_commit_sha=self.merge)
        elif path=="commits/"+self.head+"/check-runs?filter=latest&per_page=100":
            data=dict(total_count=1,check_runs=[dict(name="build",app=dict(slug="actions"),head_sha=self.head,
                       status="completed",conclusion="success" if self.success else "failure")])
        elif path=="releases/latest":
            data=dict(tag_name="v0.4.1",draft=False,prerelease=False,published_at="2026-01-20")
        elif path=="git/ref/tags/v0.4.1":
            data=dict(object=dict(type="tag",sha="c"*40))
        elif path=="git/tags/"+"c"*40:
            data=dict(object=dict(type="commit",sha=self.release))
        elif path=="compare/"+self.merge+"..."+self.release+"?per_page=1":
            data=dict(status="ahead",merge_base_commit=dict(sha=self.merge))
        elif path=="deployments?environment=qa&per_page=1":
            data=[dict(id=47,environment="qa",sha=self.release)]
        elif path=="deployments/47/statuses?per_page=1":
            data=[dict(state="success")]
        else:
            raise ValueError("Unexpected transport path "+path)
        if path==self.timeout:
            raise TimeoutError("never store raw transport diagnostics")
        return self.change(path,data)

    def tick(self,offset=0):
        self.poll_at=NOW+offset
        return cloud_pull.tick(self.service,lambda: self.poll_at)

    def read(self):
        with org_store.database(self.path) as db:
            return cloud_pull.read(db,self.job,now=getattr(self,"poll_at",NOW))

    def published(self):
        self.assertTrue(self.tick())
        self.assertEqual(self.read()["state"],"draft",self.calls)
        self.assertEqual(self.auth.outcomes,[(1,"succeeded","pull-25")])

    def test_full_chain_receipt_and_observed_release(self):
        self.run_job()
        self.published()
        self.assertEqual(self.auth.claims,[(self.job["engineer_id"],"draft_pr",REPO,
            f'draft-{self.job["id"]}-{self.job["revision"]}-{self.head}',self.head,41)])
        self.assertEqual({item["path"] for item in self.prepared[0]},{"example.py","tests/test_double.py"})
        self.assertEqual(self.auth.checks,6)
        self.assertEqual([path for method,path,body in self.calls if method=="POST"],
                         ["git/blobs","git/blobs","git/trees","git/commits","git/refs","pulls"])
        self.assertTrue(self.calls[-1][2]["draft"])
        self.assertFalse(self.tick(299))
        self.assertTrue(self.tick(300))
        self.assertEqual(self.read()["ci"],"passed")
        self.assertNotIn("tag",self.read())
        self.merge="a"*40
        self.assertTrue(self.tick(600))
        report=self.read()
        self.assertEqual((report["state"],report["merge"],report["tag"],report["release"],
                          report["deployment"],report["environment"]),("merged",self.merge,"v0.4.1",self.release,47,"qa"))
        self.assertTrue(all(row[0]=="GET" for row in self.calls[10:]))
        with org_store.database(self.path) as db:
            row=cloud_engineering._rows(db)[0]
            self.assertEqual(cloud_engineering._job(db,row,cloud_engineering._repositories(db),detail=True)["pull"],report)
        self.assertEqual(self.http.request.call_count,1)

    def test_ci_failure_reaches_engineers_and_revision_uses_a_new_branch(self):
        self.run_job()
        self.published()
        self.success=False
        self.assertTrue(self.tick(300))
        self.assertEqual(self.read()["failed"],["build"])
        with org_store.database(self.path) as db:
            peers={row[0] for row in db.execute("SELECT peer_id FROM org_events WHERE body LIKE 'Draft #25 has failing%' AND unread=1")}
        self.assertEqual(peers,{self.job["lead"],self.job["engineer_id"]})
        self.tick(600)
        self.assertEqual(self.row("SELECT count(*) FROM org_events WHERE body LIKE 'Draft #25 has failing%'")[0],len(peers))
        self.control("review_code",case_id=self.job["case_id"],revision=self.job["revision"],job_id=self.job["id"],
                     approved=True,head=self.head,decision="revise",note="Fix the failed build.")
        self.control("code_issue",case_id=self.job["case_id"],revision=self.job["revision"]+1,
                     previous_job_id=self.job["id"],description="",request_id="try-again",**self.approval)
        old_branch=self.branch
        self.run_job()
        self.assertEqual(self.sent[-1]["issue"]["previous"]["ci_failed"],["build"])
        self.assertNotEqual(self.branch,old_branch)
        self.assertTrue(self.tick(700))
        self.assertEqual(self.read()["prior"],25)
        self.assertEqual(self.read()["number"],26)
        self.assertIn("Revision of #25.",self.calls[-1][2]["body"])
        self.assertEqual(len(self.auth.claims),2)

    def previous_after_poll(self,refresh=None):
        self.run_job()
        self.published()
        self.success=False
        self.assertTrue(self.tick(300))
        self.assertEqual(self.read()["failed"],["build"])
        if refresh:
            self.success=True
            if refresh=="timeout":
                self.timeout="commits/"+self.head+"/check-runs?filter=latest&per_page=100"
            self.assertTrue(self.tick(600))
            self.assertEqual(self.read().get("ci"),"passed" if refresh=="passed" else None)
        self.control("review_code",case_id=self.job["case_id"],revision=self.job["revision"],job_id=self.job["id"],
                     approved=True,head=self.head,decision="revise",note="Check the example.")
        self.tick(900)
        self.assertTrue(self.read()["unconfirmed"])
        self.assertNotIn("ci",self.read())
        self.control("code_issue",case_id=self.job["case_id"],revision=self.job["revision"]+1,
                     previous_job_id=self.job["id"],description="",request_id="try-again",**self.approval)
        self.run_job()
        previous=self.sent[-1]["issue"]["previous"]
        self.assertNotIn("evidence",previous)
        return previous

    def test_revision_keeps_confirmed_check_names_after_draft_is_held(self):
        self.assertEqual(self.previous_after_poll()["ci_failed"],["build"])

    def test_revision_ignores_failures_when_latest_poll_timed_out_before_review(self):
        self.assertNotIn("ci_failed",self.previous_after_poll("timeout"))

    def test_revision_ignores_failures_that_passed_before_review(self):
        self.assertNotIn("ci_failed",self.previous_after_poll("passed"))

    def test_new_registration_cannot_duplicate_an_uncertain_draft(self):
        self.check_uncertain_registration()

    def test_revision_request_does_not_clear_an_uncertain_draft_on_registration_change(self):
        self.check_uncertain_registration("revise")

    def test_local_acceptance_does_not_clear_an_uncertain_draft_on_registration_change(self):
        self.check_uncertain_registration("accept")

    def check_uncertain_registration(self,decision=None):
        self.run_job()
        self.timeout="pulls"
        self.assertTrue(self.tick())
        self.assertEqual(self.read()["state"],"unknown")
        if decision:
            self.control("review_code",case_id=self.job["case_id"],revision=self.job["revision"],job_id=self.job["id"],
                         approved=True,head=self.head,decision=decision,note="Review the example.")
        os.environ["CLOUD_ENGINEERING_PROFILES"]=json.dumps({REPO:dict(profile="sysgeth-go",snapshot="snap_next")})
        updated,=cloud_source.configure(self.swarm)
        self.assertNotEqual(updated["registration"],self.job["registration"])
        approval=dict(self.approval,registration=updated["registration"])
        for state in ("unknown","unresolved"):
            self.assertEqual(self.read()["state"],state)
            with self.assertRaisesRegex(org_store.Conflict,"already assigned"):
                self.control("code_issue",description=self.job["description"],request_id=state,**approval)
            self.tick(60)
        self.assertEqual(len(self.auth.claims),1)
        self.assertEqual(sum(m=="POST" and p=="pulls" for m,p,b in self.calls),1)
        self.control("code_issue",description="A separate issue on this commit.",request_id="other",**approval)

    def test_previously_queued_duplicate_case_cannot_publish_even_after_revision(self):
        self.run_job()
        self.timeout="pulls"
        self.assertTrue(self.tick())
        self.assertEqual(self.read()["state"],"unknown")
        self.timeout=None
        self.control("review_code",case_id=self.job["case_id"],revision=self.job["revision"],job_id=self.job["id"],
                     approved=True,head=self.head,decision="revise",note="Check the example.")
        # Model the old release having admitted another case before this worker starts.
        with patch.object(cloud_pull,"unresolved_case",return_value=None):
            self.control("code_issue",description=self.job["description"],request_id="second",**self.approval)
        self.run_job()
        self.assertFalse(self.tick(1))
        self.assertEqual(self.read()["state"],"held")
        self.control("review_code",case_id=self.job["case_id"],revision=self.job["revision"],job_id=self.job["id"],
                     approved=True,head=self.head,decision="revise",note="Cover the second example.",request_id="revise-two")
        self.control("code_issue",case_id=self.job["case_id"],revision=self.job["revision"]+1,
                     previous_job_id=self.job["id"],description="",request_id="follow-up",**self.approval)
        self.run_job()
        self.assertFalse(self.tick(2))
        self.assertEqual(self.read()["state"],"held")
        self.assertEqual(len(self.auth.claims),1)
        self.assertEqual(sum(m=="POST" and p=="pulls" for m,p,b in self.calls),1)

    def test_lost_creation_receipt_reconciles_exact_branch_once_across_restart(self):
        self.run_job()
        self.timeout="pulls"
        self.assertTrue(self.tick())
        self.assertEqual(self.auth.outcomes,[(1,"unknown","")])
        self.assertEqual(self.read()["state"],"unknown")
        self.path=self.swarm.db_path=self.workspace()
        self.service=SimpleNamespace(swarm=self.swarm,org_pull=cloud_github.Client(self.transport))
        self.assertFalse(self.tick(59))
        self.pr["head"]["sha"]="d"*40
        self.assertTrue(self.tick(60))
        self.assertEqual(self.read()["state"],"unknown")
        self.pr["head"]["sha"]=self.head
        self.assertTrue(self.tick(180))
        self.assertEqual(self.read()["number"],25)
        self.assertEqual(self.auth.outcomes,[(1,"unknown",""),(1,"succeeded","pull-25")])
        self.assertEqual(len(self.auth.claims),1)
        self.assertEqual(sum(row[0]=="POST" for row in self.calls),6)
        self.assertNotIn("diagnostics",str(dict(self.row("SELECT * FROM org_drafts"))))

    def test_worker_loss_before_acknowledgement_does_not_publish_again(self):
        self.run_job()
        task=cloud_pull._claim(self.service,NOW)
        self.assertTrue(task)
        self.assertFalse(self.tick(1))
        self.assertTrue(self.tick(cloud_pull._LEASE))
        self.assertTrue(all(path.startswith("pulls?") and method=="GET" for method,path,_ in self.calls))
        self.assertEqual(self.auth.outcomes,[(1,"unknown","")])
        self.assertEqual(len(self.auth.claims),1)
        cloud_pull._save(self.service,task,NOW+500,dict(number=9,status="draft"),True)
        self.assertEqual(self.read()["state"],"unknown")

    def test_revocation_before_claim_and_during_publication(self):
        self.run_job()
        def revoke(path,data):
            if path=="git/blobs":
                self.auth.grant=None
            return data
        self.change=revoke
        self.assertTrue(self.tick())
        self.assertEqual(self.read()["state"],"unknown")
        self.assertEqual(self.auth.outcomes,[(1,"unknown","")])
        self.assertEqual([r[1] for r in self.calls],["git/ref/heads/main","git/blobs"])
        self.tick(60)
        self.assertEqual(sum(method=="POST" for method,_,_ in self.calls),1)

    def test_renewed_permission_cannot_inherit_queued_publication(self):
        self.run_job()
        self.auth.grant+=1
        self.assertFalse(self.tick())
        self.assertFalse(self.calls or self.auth.claims)
        self.assertEqual(self.read()["state"],"held")

    def test_policy_is_independently_pinned(self):
        self.run_job()
        os.environ["CLOUD_DRAFT_REPOSITORIES"]=json.dumps({REPO:dict(branch="develop",checks={"build":"actions"})})
        self.assertFalse(self.tick())
        self.assertFalse(self.calls or self.auth.claims)
        self.assertEqual(self.read()["state"],"held")

    def test_missing_policy_does_not_retroactively_enable_publication(self):
        with patch.dict(os.environ,{"CLOUD_DRAFT_REPOSITORIES":""}):
            self.assertIsNone(cloud_github.factory())
            self.control("code_issue",request_id="without",description="No draft permission",**self.approval)
        self.assertEqual(self.row("SELECT count(*) FROM org_drafts")[0],1)
        self.assertEqual(self.row("SELECT count(*) FROM org_coding")[0],2)

    def test_branch_movement_stops_before_any_write(self):
        self.run_job()
        self.change=lambda path,data:dict(object=dict(type="commit",sha="d"*40))
        self.assertTrue(self.tick())
        self.assertEqual(self.read()["state"],"held")
        self.assertEqual(self.auth.outcomes,[(1,"failed","")])
        self.assertEqual([r[0] for r in self.calls],["GET"])
        # A mocked claim with no matching ledger entry cannot prove a refusal.
        with org_store.database(self.path) as db:
            self.assertTrue(cloud_pull.claimed(db,self.job["case_id"]))

    def test_confirmed_prewrite_refusal_allows_private_reassignment_after_snapshot_change(self):
        self.prewrite_refusal(revise=False)

    def test_confirmed_prewrite_refusal_survives_owner_revision_and_private_reassignment(self):
        self.prewrite_refusal(revise=True)

    def prewrite_refusal(self,revise):
        from studio import org_grants
        from tests.test_org_grants import payload
        old=self.row()
        self.control("cancel_coding",case_id=old["case_id"],revision=old["revision"],job_id=old["id"])
        self.enterContext(patch.object(cloud_pull,"_grants",return_value=org_grants))
        with org_store.database(self.path,write=True) as db:
            grant=org_grants.manage(db,NOW,payload(target=REPO),[dict(action="draft_pr",target=REPO)])
        issue="Check the rounding example."
        self.control("code_issue",request_id="original",description=issue,**self.approval)
        self.run_job()
        self.change=lambda path,data:dict(object=dict(type="commit",sha="d"*40))
        self.assertTrue(self.tick())
        self.assertEqual(self.read()["state"],"held")
        with org_store.database(self.path,write=True) as db:
            self.assertEqual(db.execute("SELECT outcome FROM org_grant_claims").fetchone()[0],"failed")
            org_grants.manage(db,NOW+1,dict(grant,action="revoke"),[])
            self.assertFalse(cloud_pull.claimed(db,self.job["case_id"]))
            for field,value in (("outcome","unknown"),("request_id","other"),("evidence","other"),
                                ("receipt","other"),("revision",2)):
                with self.subTest(field=field):
                    db.execute("SAVEPOINT mismatch")
                    db.execute(f"UPDATE org_grant_claims SET {field}=?",(value,))
                    self.assertTrue(cloud_pull.claimed(db,self.job["case_id"]))
                    db.execute("ROLLBACK TO mismatch")
                    db.execute("RELEASE mismatch")
        with self.assertRaisesRegex(org_store.Conflict,"already assigned"):
            self.control("code_issue",request_id="same",description=issue,**self.approval)
        if revise:
            self.control("review_code",case_id=self.job["case_id"],revision=self.job["revision"],job_id=self.job["id"],
                         approved=True,head=self.head,decision="revise",note="Check the example at zero.")
            self.control("code_issue",case_id=self.job["case_id"],revision=self.job["revision"]+1,
                         previous_job_id=self.job["id"],description="",request_id="try-again",**self.approval)
            self.assertTrue(self.process())
            self.job=self.row("SELECT * FROM org_coding ORDER BY id DESC LIMIT 1")
            self.assertEqual(self.job["status"],"ready",self.job["detail"])
            issue=self.job["description"]
            with org_store.database(self.path,write=True) as db:
                self.assertFalse(cloud_pull.claimed(db,self.job["case_id"]))
                db.execute("SAVEPOINT mismatch")
                db.execute("UPDATE org_case_history SET evidence='other' WHERE operation='revision_requested'")
                self.assertTrue(cloud_pull.claimed(db,self.job["case_id"]))
                db.execute("ROLLBACK TO mismatch")
                db.execute("RELEASE mismatch")
        os.environ["CLOUD_ENGINEERING_PROFILES"]=json.dumps({REPO:dict(profile="sysgeth-go",snapshot="snap_next")})
        updated,=cloud_source.configure(self.swarm)
        approval=dict(self.approval,registration=updated["registration"])
        result=self.control("code_issue",request_id="private",description=issue,**approval)
        self.assertNotEqual(result["case_id"],self.job["case_id"])
        with org_store.database(self.path) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM org_drafts WHERE job=?",(result["job_id"],)).fetchone())
        self.assertEqual([r[0] for r in self.calls],["GET"])

    def test_changed_patch_or_receipt_stops_before_claim(self):
        self.run_job()
        with org_store.database(self.path,write=True) as db:
            db.execute("UPDATE org_coding SET patch='tampered'")
        self.assertFalse(self.tick())
        self.assertFalse(self.calls or self.auth.claims)
        self.assertEqual(self.read()["state"],"held")

    def test_tree_must_match_even_after_paired_patch_checksum_change(self):
        from hashlib import sha256
        self.run_job()
        changed=self.job["patch"].replace("n*2","n*7")
        self.assertNotEqual(changed,self.job["patch"])
        with org_store.database(self.path,write=True) as db:
            db.execute("UPDATE org_coding SET patch=?",(changed,))
            db.execute("UPDATE org_engineering_receipts SET patch_sha256=?",(sha256(changed.encode()).hexdigest(),))
        self.assertTrue(self.tick())
        self.assertFalse(self.calls)
        self.assertEqual(self.auth.outcomes,[(1,"failed","")])

    def test_identical_owner_acceptance_preserves_deliverable(self):
        self.run_job()
        self.control("review_code",case_id=self.job["case_id"],revision=self.job["revision"],job_id=self.job["id"],
                     approved=True,head=self.head,decision="accept",note="")
        self.published()
        self.assertEqual(self.row()["status"],"accepted")

    def test_source_change_or_stop_is_not_a_delivery(self):
        self.run_job()
        with patch.dict(os.environ,{"CLOUD_REPOSITORIES":REPO+"@"+"f"*40}):
            self.assertFalse(self.tick())
        self.assertFalse(self.calls or self.auth.claims)

    def test_owner_stop_prevents_writes_after_restart(self):
        self.run_job()
        self.control("stop")
        self.assertFalse(self.tick())
        self.control("start",request_id="reload",budget=10,concurrency=4)
        self.assertFalse(self.tick())
        self.assertFalse(self.calls or self.auth.claims)

    def test_commit_mismatch_ends_publication_before_ref(self):
        self.run_job()
        self.change=lambda path,data:dict(sha="a"*40) if path=="git/commits" else data
        self.assertTrue(self.tick())
        self.assertEqual(self.read()["state"],"unknown")
        self.assertEqual(self.calls[-1][1],"git/commits")

    def test_app_checks_and_merge_tag_ancestry_are_independent(self):
        self.run_job()
        self.published()
        self.merge="a"*40
        def mismatch(path,data):
            if path.startswith("commits/"):
                data["check_runs"][0]["app"]["slug"]="other"
            elif path.startswith("compare/"):
                data["merge_base_commit"]["sha"]="d"*40
            return data
        self.change=mismatch
        self.assertTrue(self.tick(300))
        self.assertEqual(self.read()["ci"],"pending")
        self.assertEqual(self.read()["merge"],self.merge)
        self.assertNotIn("tag",self.read())
        self.assertNotIn("environment",self.read())
        self.assertTrue(all("deployments" not in row[1] for row in self.calls))
        self.change=lambda path,data: [dict(id=47,environment="qa",sha=self.merge)] if path.startswith("deployments?") else data
        self.assertTrue(self.tick(4000))
        self.assertIn("tag",self.read())
        self.assertNotIn("environment",self.read())

    def test_stale_or_unrelated_remote_head_does_not_certify_new_code(self):
        self.run_job()
        self.published()
        self.tick(300)
        self.assertEqual(self.read()["ci"],"passed")
        self.pr["head"]["sha"]="c"*40
        self.tick(600)
        self.assertTrue(self.read()["unconfirmed"])
        self.assertEqual(self.calls[-1][1],"pulls/25")

        self.assertNotIn("ci",self.read())

    def test_same_grant_id_new_revision_holds_writes_and_follow_up(self):
        self.run_job()
        self.published()
        self.auth.revision+=1
        self.calls.clear()
        self.assertFalse(self.tick(300))
        self.assertFalse(self.calls)
        self.assertEqual(self.read()["state"],"held")
        self.assertNotIn("ci",self.read())

    def test_branch_substitution_cannot_replace_retained_approval(self):
        self.run_job()
        with org_store.database(self.path,write=True) as db:
            db.execute("UPDATE org_coding SET branch='codex/studio-1-aabbccddeeff1122'")
        self.assertFalse(self.tick())
        self.assertFalse(self.calls or self.auth.claims)

    def test_unknown_delivery_blocks_another_publication_of_the_case(self):
        self.run_job()
        self.timeout="pulls"
        self.assertTrue(self.tick())
        self.assertEqual(self.read()["state"],"unknown")
        self.control("review_code",case_id=self.job["case_id"],revision=self.job["revision"],job_id=self.job["id"],
                     approved=True,head=self.head,decision="revise",note="Improve the documentation.")
        self.control("code_issue",case_id=self.job["case_id"],revision=self.job["revision"]+1,
                     previous_job_id=self.job["id"],description="",request_id="try-again",**self.approval)
        self.run_job()
        self.assertFalse(self.tick(1))
        self.assertEqual(self.read()["state"],"held")
        self.assertEqual(len(self.auth.claims),1)

    def test_changed_then_restored_pin_cannot_revive_queued_write(self):
        from studio import cloud_source
        self.run_job()
        with patch.dict(os.environ,{"CLOUD_REPOSITORIES":REPO+"@"+"e"*40}):
            cloud_source.configure(self.swarm)
        cloud_source.configure(self.swarm)
        self.assertFalse(self.tick())
        self.assertFalse(self.calls or self.auth.claims)
        self.assertEqual(self.read()["state"],"held")

    def test_remote_branch_drift_after_create_ref_holds_pull_request(self):
        self.run_job()
        self.change=lambda path,data:dict(object=dict(sha="f"*40,type="commit")) if path.endswith(self.branch) else data
        self.tick()
        self.assertEqual(self.read()["state"],"unknown")
        self.assertFalse(any(path=="pulls" for _,path,_ in self.calls))

    def test_local_and_remote_facts_stay_distinct_for_case_recall(self):
        from studio import org_cases,org_engineering
        self.run_job()
        case=self.job["case_id"]
        def query(member="coordinator"):
            with org_store.database(self.path) as db:
                return org_cases.coding_cases(db,member,f"What happened with case #{case}?")
        self.assertNotIn("delivery",query()[0])
        original=self.row("SELECT * FROM org_engineering_receipts")
        self.published()
        item=query()[0]
        self.assertEqual(item["delivery"],dict(draft_pr="draft",ci="pending",merge="unknown",
                                             release="unknown",deployment="unknown",observed_at=NOW))
        self.assertFalse(query("marketing"))
        self.assertEqual(query(self.job["engineer_id"]),[item])
        self.assertEqual(query(self.job["lead"]),[item])
        self.merge="a"*40
        self.tick(300)
        observed=query()[0]
        self.assertEqual(observed["delivery"],dict(draft_pr="closed",ci="passed",merge="merged",
                                             release="included",deployment="deployed",observed_at=NOW+300))
        self.assertEqual(item["checks"],observed["checks"])
        self.assertEqual(observed["owner_review"],"pending")
        for private in ("https:","v0.4.1","diff --git","Proposed a correction","Fix double","qa"):
            self.assertNotIn(private,json.dumps(observed))
        self.tick(3900)
        self.assertEqual(query(),[observed])
        self.assertEqual(dict(self.row("SELECT * FROM org_engineering_receipts")),dict(original))
        self.pr["head"]["sha"]="c"*40
        self.tick(7500)
        self.assertEqual(query()[0]["checks"],item["checks"])
        self.assertNotIn("delivery",query()[0])
        with org_store.database(self.path) as db:
            self.assertEqual(org_engineering.summary(db,case)["release"],"unknown")

    def test_real_daemon_uses_injected_transport_without_running_any_other_service(self):
        from time import monotonic
        from studio import cloud_background, cloud_daemon, cloud_mail, cloud_rental, cloud_servers, cloud_sessions, org_runtime
        self.run_job()
        for module in (cloud_sessions,cloud_rental,cloud_background,cloud_mail,cloud_servers):
            self.enterContext(patch.object(module,"tick",return_value=False))
        self.enterContext(patch.object(cloud_daemon,"_memory_index",return_value=None))
        self.enterContext(patch.object(org_runtime,"_ready",return_value=False))
        self.swarm.org_server_capacity=lambda:1
        transport=self.service.org_pull
        del self.service.org_pull
        self.service.config=SimpleNamespace(workers=1)
        deadline=monotonic()+8
        def pulse():
            if monotonic()>deadline or self.read()["state"]=="draft":
                self.swarm.org_shutdown.set()
        self.service.heartbeat=pulse
        tick=cloud_pull.tick
        with patch.object(cloud_github,"factory",return_value=transport) as configure, \
                patch.object(cloud_pull,"tick",side_effect=lambda service:tick(service,lambda:NOW)):
            cloud_daemon.run(self.service,interval=.03,heartbeat=.02)
        configure.assert_called_once()
        self.assertEqual(self.read()["state"],"draft")
        self.assertEqual(self.auth.outcomes,[(1,"succeeded","pull-25")])
        self.assertEqual(len(self.sent),1)

    def test_no_standing_permission_at_assignment_means_no_later_send(self):
        self.auth.grant=None
        self.control("code_issue",request_id="without",description="No draft permission",**self.approval)
        self.auth.grant=99
        self.assertEqual(self.row("SELECT count(*) FROM org_drafts")[0],1)
        self.assertEqual(self.row("SELECT count(*) FROM org_coding")[0],2)

    def test_exhausted_write_budget_cannot_be_replayed(self):
        self.run_job()
        with patch.object(self.auth,"claim",return_value=None) as denied:
            self.assertFalse(self.tick())
            self.assertFalse(self.tick(300))
        denied.assert_called_once()
        self.assertFalse(self.calls)
        self.assertEqual(self.read()["state"],"held")
