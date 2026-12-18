"""Production builder and HTTPS client against a disposable, Git-backed HTTP peer."""
from contextlib import ExitStack
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from scripts import engineering_pilot as sample
from studio import cloud_ci, cloud_github, cloud_learning, cloud_pull, cloud_source
from studio import org_builder, org_coding, org_engineering, org_runtime, org_store, organization

REPO=sample.REPO
NOW=1800000000


class Peer(sample.GitHub):
    """Receive objects only through HTTPS. Check the uploaded Git parent and run compatibility again."""

    def respond(self,method,path,query,data):
        if method=="POST" and self.pr:
            if path not in ("git/blobs","git/trees","git/commits"):
                raise AssertionError("Only verified objects may be added")
            draft,base=self.pr,self.base
            self.pr=None
            if path=="git/commits":
                self.base=draft["head"]["sha"]
            try:
                return super().respond(method,path,query,data)
            finally:
                self.base,self.pr=base,draft
        if method=="PATCH":
            before=self.pr["head"]["sha"]
            ref="refs/heads/"+self.pr["head"]["ref"]
            after=data["sha"]
            sample.require(path=="git/"+ref and data==dict(sha=after,force=False)
                           and sample.git(self.path,"show","-s","--format=%P",after)==before,"Wrong update")
            sample.git(self.path,"update-ref",ref,after,before)
            self.updates.append(after)
            self.pr["head"]["sha"]=after
            self._test_branch()
            return dict(ref=ref,object=dict(type="commit",sha=after))
        result=super().respond(method,path,query,data)
        if path=="pulls":
            result["user"]=dict(login="studio-engineer[bot]",type="Bot")
            for side in ("head","base"):
                result[side]["repo"]["id"]=42
        if path.startswith("git/ref/heads/"):
            result["ref"]="refs/"+path[8:]
        return result


def approve(db,now):
    view=cloud_learning.view(db,now)
    target,=[t for t in view["targets"] if t["target"].startswith("draft-revision:")]
    return cloud_learning.decide(db,now,dict(action="grant",operation="draft_pr",scope=view["scope"],
        actor="engineering",team=True,expires_at=now+86400,day_limit=1,limit_micros=0,max_micros=0,
        target=target["target"],evidence="One reviewed fast-forward with fresh required checks.",
        remedy="Hold on missing evidence.",confirm=True,request_id="correct-draft"))["result"]["id"]


def advance(path,peer,now):
    swarm=sample.agent(path,revise=True)
    service=SimpleNamespace(swarm=swarm,org_pull=cloud_github.factory())
    with patch.object(cloud_github,"HTTPSConnection",new=peer.connection):
        return cloud_pull.tick(service,lambda:now)


def scenario(root,enabled,*,overlap=False):
    folder=root/"remote"
    folder.mkdir()
    peer=Peer(folder)
    path=root/"workspace.db"
    now=NOW
    os.environ["CLOUD_REPOSITORIES"]=REPO+"@"+peer.base
    os.environ.pop("CLOUD_DRAFT_REVISIONS",None)
    org_store.init(path,now)
    swarm=sample.agent(path,revise=True)
    registration,=cloud_source.configure(swarm)
    def control(action,**extra):
        with org_store.database(path) as db:
            version=org_store.settings(db)["version"]
        return organization.act(swarm,dict(action=action,version=version,request_id=action,**extra),now=now)
    control("start",goal=sample.OBJECTIVE,budget=96,concurrency=1)
    with org_store.database(path,write=True) as db:
        sample.grant(db,now,True,sample.OBJECTIVE)
        sample.grant(db,now,False,sample.OBJECTIVE)
        os.environ["CLOUD_DRAFT_REVISIONS"]=json.dumps({
            REPO:dict(base=peer.base,author="studio-engineer[bot]",repository_id=42)})
        if enabled:
            approve(db,now)
    control("code_issue",repo=REPO,base=peer.base,registration=registration["registration"],
            description="Support hexadecimal chain IDs in sample.py.",model=swarm.org_api_model,submit_pr=False,
            confirm_source=True,confirm_sandbox=True,approved=True)
    sample.require(org_builder.process(swarm,lambda:now),"Original build")
    sample.require(advance(path,peer,now),"Original draft")
    now+=300
    sample.require(advance(path,peer,now),"Original CI")
    for _ in range(7):
        now+=10
        sample.require(org_runtime.process_one(swarm,clock=lambda:now),"Missing review")
        with org_store.database(path) as db:
            if db.execute("SELECT 1 FROM org_patch_proposals WHERE job IS NOT NULL").fetchone():
                break
    now+=10
    org_store.init(path,now)
    if overlap:
        now=NOW+600
        service=SimpleNamespace(swarm=swarm,org_pull=cloud_github.factory())
        poll=cloud_pull._claim(service,now)
        sample.require(poll and poll["job"]==1,"Original poll")
    sample.require(org_builder.process(sample.agent(path,revise=True),lambda:now),"Missing repair")
    if overlap:
        sample.require(not advance(path,peer,now) and not peer.updates,"Wait for the overlapping poll")
        with patch.object(cloud_github,"HTTPSConnection",new=peer.connection):
            report=service.org_pull.observe(poll,lambda write:sample.require(not write,"Unexpected write"))
        cloud_pull._save(service,poll,now+1,report,False)
    with org_store.database(path) as db:
        jobs=db.execute("SELECT * FROM org_coding ORDER BY id").fetchall()
        sample.require(len(jobs)==2 and all(j["status"]=="ready" for j in jobs),str([j["detail"] for j in jobs]))
    return peer,now


class Revision(TestCase):
    @classmethod
    def setUpClass(cls):
        scope=ExitStack()
        cls.addClassCleanup(scope.close)
        cls.seed=Path(scope.enter_context(TemporaryDirectory())).resolve()
        file=cls.seed/"fixture"
        file.write_text("offline-fixture")
        config=dict(STUDIO_MODEL_PROVIDER="api",CLOUD_DRAFT_TOKEN_FILE=str(file),
            VERCEL_ENV="production",VERCEL_DEPLOYMENT_ID="fixture",VERCEL_PROJECT_ID="offline",
            CLOUD_DRAFT_REPOSITORIES=json.dumps({REPO:dict(branch="main",checks={sample.CI:"github-actions"})}))
        scope.enter_context(patch.dict(os.environ,config,clear=True))
        for key in ("socket.socket.connect","socket.getaddrinfo"):
            scope.enter_context(patch(key,side_effect=AssertionError("Must remain offline")))
        scope.enter_context(patch.object(cloud_source,"_prepare",side_effect=sample.fixture))
        scope.enter_context(patch.object(cloud_ci,"_phase",new=sample.local_phase))
        cls.original,cls.start=scenario(cls.seed,True)
        del cls.original.response

    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory())).resolve()
        shutil.copytree(self.seed,self.root,dirs_exist_ok=True)
        self.path=self.root/"workspace.db"
        self.now=self.start
        self.peer=deepcopy(self.original)
        self.peer.path=self.root/"remote"
        self.peer.requests.clear()
        self.enterContext(patch.dict(os.environ))
        org_store.init(self.path,self.now)

    def tick(self,seconds=0):
        self.now+=seconds
        org_store.init(self.path,self.now)
        return advance(self.path,self.peer,self.now)

    def one(self,statement,*args):
        with org_store.database(self.path) as db:
            return dict(db.execute(statement,args).fetchone())

    def receipt(self,job=2):
        with org_store.database(self.path) as db:
            row=db.execute("SELECT * FROM org_coding WHERE id=?",(job,)).fetchone()
            return cloud_pull.read(db,row,now=self.now)

    def test_same_draft_independent_readback(self):
        self.assertTrue(self.tick())
        first,second=self.receipt(1),self.receipt()
        self.assertEqual((first["state"],first["ci"],first["check_runs"]),("prior","failed",{sample.CI:101}))
        self.assertEqual((second["state"],second["ci"],second["check_runs"]),("draft","passed",{sample.CI:202}))
        self.assertEqual(first["number"],second["number"])
        self.assertEqual(self.peer.updates,[second["head"]])
        self.assertEqual(self.peer.check["status"],"success")
        self.assertEqual(sample.git(self.peer.path,"rev-parse",second["head"]+"^"),first["head"])
        item=self.one("SELECT * FROM org_engineering_receipts WHERE head=?",second["head"])
        for phase in org_engineering._LOCAL:
            test=json.loads(item["evidence"])[phase]
            self.assertEqual(test["status"],"passed")
            self.assertEqual(test["commit"],self.peer.base if phase=="reproduction" else second["head"])
        self.assertEqual(self.one("SELECT count(*) n FROM org_grant_claims WHERE outcome='succeeded'")["n"],3)
        self.assertEqual(sum(method=="PATCH" for method,_ in self.peer.requests),1)
        self.assertEqual(sum(path.endswith("page=2") for _,path in self.peer.requests),3)

    def test_learning_keeps_permissions_distinct(self):
        with org_store.database(self.path) as db:
            view=cloud_learning.view(db,self.now)
            grants={g["id"]:g for g in view["grants"]}
            self.assertIn("initiative",grants[1])
            self.assertEqual(grants[2]["target"],REPO)
            target=grants[3]["target"]
            self.assertTrue(target.startswith("draft-revision:"))
            self.assertTrue(grants[3]["available"])
            item,=[t for t in view["targets"] if t["target"]==target]
            self.assertIn(REPO,item["label"])
            self.assertIn("studio-engineer[bot]",item["label"])
            self.assertIn(self.peer.base,item["label"])
            del os.environ["CLOUD_DRAFT_REVISIONS"]
            current={g["id"]:g for g in cloud_learning.view(db,self.now)["grants"]}
            self.assertFalse(current[3]["available"])
            self.assertTrue(current[1]["available"] and current[2]["available"])
        self.assertFalse(self.tick())
        self.assertFalse(self.peer.requests)

    def test_prior_approval_and_private_review_never_grant_revision(self):
        # Same operator settings. No owner revision grant when assigning the original.
        with TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            peer,now=scenario(root,False)
            path=root/"workspace.db"
            with org_store.database(path,write=True) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM org_drafts").fetchone()[0],1)
                self.assertFalse(db.execute("SELECT count(*) FROM org_coding WHERE status!='ready'").fetchone()[0])
                self.assertEqual(approve(db,now),3)  # Cannot attach it retroactively.
            org_store.init(path,now)
            advance(path,peer,now+300)
            self.assertEqual(peer.check["status"],"failure")
            self.assertEqual(len(peer.runs),1)
            self.assertEqual(sum(method=="PATCH" for method,_ in peer.requests),0)
            self.assertEqual(sum(url.endswith("/pulls") for _,url in peer.requests),1)

    def test_pause_before_dispatch(self):
        with org_store.database(self.path,write=True) as db:
            cloud_learning.suspend(db,self.now,"pause",3,1)
        self.assertFalse(self.tick())
        self.assertEqual(self.receipt()["state"],"held")
        self.assertFalse(self.peer.requests)

    def test_wait_for_active_poll(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            peer,now=scenario(root,True,overlap=True)
            self.assertTrue(advance(root/"workspace.db",peer,now+5))
            self.assertEqual(len(peer.updates),1)
            self.assertEqual(peer.check["status"],"success")

    def test_base_moved_after_upload(self):
        def changed(method,path,query,result):
            if path=="git/commits":
                sample.git(self.peer.path,"update-ref","refs/heads/main",result["sha"],self.peer.base)
        self.intercept(changed)
        self.assertTrue(self.tick())
        self.assertTrue(any(p.endswith("/git/commits") for _,p in self.peer.requests))
        self.assertFalse(any(m=="PATCH" for m,_ in self.peer.requests))

    def test_replayed_original_run_does_not_prove_success(self):
        def replay(method,path,query,result):
            if method=="PATCH":
                self.peer.runs[-1]["id"]=101
        self.intercept(replay)
        self.assertTrue(self.tick())
        self.assertEqual(self.receipt()["state"],"unknown")
        self.assertNotIn("ci",self.receipt())

    def intercept(self,callback):
        request=self.peer.respond
        def respond(method,path,query,data):
            result=request(method,path,query,data)
            callback(method,path,query,result)
            return result
        self.peer.respond=respond

    def test_pause_during_object_upload(self):
        def pause(method,path,query,result):
            if path=="git/commits":
                with org_store.database(self.path,write=True) as db:
                    cloud_learning.suspend(db,self.now,"pause",1,1)
        self.intercept(pause)
        self.assertTrue(self.tick())
        self.tick(61)
        self.assertTrue(any(path.endswith("/git/commits") for _,path in self.peer.requests))
        self.assertFalse(any(method=="PATCH" for method,_ in self.peer.requests))
        self.assertFalse(self.peer.updates)

    def test_previous_head_changed(self):
        self.peer.pr["head"]["sha"]="b"*40
        self.assertTrue(self.tick())
        self.assertEqual(self.receipt()["state"],"held")
        self.assertTrue(self.peer.requests)
        self.assertTrue(all(method=="GET" for method,_ in self.peer.requests))

    def test_previous_author_changed(self):
        self.peer.pr["user"]["login"]="other[bot]"
        self.assertTrue(self.tick())
        self.assertTrue(all(method=="GET" for method,_ in self.peer.requests))

    def test_repository_replaced(self):
        self.peer.pr["base"]["repo"]["id"]=57
        self.assertTrue(self.tick())
        self.assertTrue(all(method=="GET" for method,_ in self.peer.requests))

    def test_rerun_with_same_failing_check(self):
        self.peer.runs[-1]["id"]+=10
        self.assertTrue(self.tick())
        self.assertTrue(any(path.endswith("page=2") for _,path in self.peer.requests))
        self.assertTrue(all(method=="GET" for method,_ in self.peer.requests))

    def test_previous_app_changed(self):
        self.peer.runs[-1]["app"]["slug"]="unrelated"
        self.assertTrue(self.tick())
        self.assertTrue(all(method=="GET" for method,_ in self.peer.requests))

    def test_approval_changed_before_last_read(self):
        def changed(method,path,query,result):
            if path=="git/commits":
                self.peer.pr["draft"]=False
        self.intercept(changed)
        self.assertTrue(self.tick())
        self.assertFalse(self.peer.pr["draft"])
        self.assertFalse(any(method=="PATCH" for method,_ in self.peer.requests))

    def retry_once(self):
        self.assertTrue(self.tick())
        self.assertEqual(self.receipt()["state"],"unknown")
        self.assertEqual(self.one("SELECT outcome FROM org_grant_claims WHERE grant_id=3")["outcome"],"unknown")
        with org_store.database(self.path) as db:
            for case in (1,2):
                self.assertEqual(cloud_pull.unresolved_case(db,REPO,self.peer.base,case_id=case),case)
        count=len(self.peer.requests)
        self.assertTrue(self.tick(61))
        self.assertTrue(all(method=="GET" for method,_ in self.peer.requests[count:]))
        self.assertEqual(self.receipt()["ci"],"passed")
        self.assertEqual(self.one("SELECT outcome FROM org_grant_claims WHERE grant_id=3")["outcome"],"succeeded")
        self.assertEqual(len(self.peer.updates),1)

    def test_lost_update_receipt(self):
        def lost(method,path,query,result):
            if method=="PATCH":
                raise TimeoutError()
        self.intercept(lost)
        self.retry_once()

    def test_interrupted_new_check_page(self):
        def lost(method,path,query,result):
            if self.peer.updates and query.get("page")==["2"]:
                self.peer.respond=Peer.respond.__get__(self.peer)
                raise TimeoutError()
        self.intercept(lost)
        self.retry_once()

    def test_wrong_head_after_update(self):
        def changed(method,path,query,result):
            if self.peer.updates and query.get("page")==["2"]:
                self.peer.pr["head"]["sha"]="c"*40
        self.intercept(changed)
        self.assertTrue(self.tick())
        self.assertTrue(self.tick(61))
        self.assertEqual(len(self.peer.updates),1)
        self.assertTrue(self.receipt()["unconfirmed"])
        self.assertNotIn("ci",self.receipt())

    def test_wrong_app_cannot_prove_green(self):
        def changed(method,path,query,result):
            if method=="PATCH":
                self.peer.runs[-1]["app"]["slug"]="other"
        self.intercept(changed)
        self.assertTrue(self.tick())
        self.assertEqual(len(self.peer.updates),1)
        self.assertEqual(self.receipt()["ci"],"pending")

    def test_process_dies_during_update(self):
        def died(method,path,query,result):
            if method=="PATCH":
                raise SystemExit
        self.intercept(died)
        with self.assertRaises(SystemExit):
            self.tick()
        self.assertEqual(self.receipt()["state"],"dispatch")
        self.assertFalse(self.tick(419))
        self.assertTrue(self.tick(2))
        self.assertEqual(self.receipt()["ci"],"passed")
        self.assertEqual(len(self.peer.updates),1)
