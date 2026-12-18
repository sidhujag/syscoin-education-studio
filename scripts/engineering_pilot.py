#!/usr/bin/env python3
"""Offline zkSYS sample repair. Uses real Git, Studio's worker and a simulated GitHub API."""
import argparse
from base64 import b64decode
from contextlib import ExitStack
from datetime import datetime
from functools import partial
from hashlib import sha256
import inspect
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from threading import Event
import time
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from studio import (cloud_ci, cloud_github, cloud_learning, cloud_pull, cloud_source, model,
                    org_builder, org_ci_followup, org_coding, org_patch, org_runtime, org_store, organization)
from studio.catalog import _load_catalog
from scripts.engineering_search import ORIGINAL, Search, allowed_source, digest, validate
from scripts import engineering_revision

OBJECTIVE = "Increase the number of developers who successfully build and return to a zkSYS sample."
REPO = "example/zksys-onboarding"
CI = "sample / padded decimal chain ID"
FIXTURE = "zkSYS onboarding sample v1"
FIRST = ORIGINAL.replace("10)", "0)")
FIX = ORIGINAL.replace("10)", "16 if value.lower().startswith('0x') else 10)")
TEST = "tests/test_chain.py"
REGRESSION = """import unittest
from sample import chain_id

class TestSample(unittest.TestCase):
    def test_hexadecimal(self):
        self.assertEqual(chain_id("0xdee1"), 57057)

    def test_decimal(self):
        self.assertEqual(chain_id("57057"), 57057)
"""
REVISED = REGRESSION + """
    def test_padded_decimal(self):
        self.assertEqual(chain_id("057057"), 57057)
"""
HELD_OUT = """
import json
import unittest
failures = []
class Compatibility(unittest.TestCase):
    def test_imported_decimal(self):
        for supplied in ("057057", "00057057", "0XDEE1"):
            with self.subTest(value=supplied):
                actual = chain_id(supplied)
                if actual != 57057:
                    failures.append(dict(input=supplied, expected=57057))
                self.assertEqual(actual, 57057)
result = unittest.main(exit=False).result
print(json.dumps(failures))
raise SystemExit(0 if result.wasSuccessful() else 1)
"""


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def git(path, *args, data=None):
    return org_patch._git(path, *args, data=data).decode().strip()


def fixture(path, name, base):
    """Build exactly the same source commit on every fetch, with no remote or credentials."""
    require(name == REPO, "Unexpected source")
    git(path, "init", "--quiet", "--template=", "--initial-branch=main", "--object-format=sha1")
    (path/"sample.py").write_text(ORIGINAL)
    git(path, "add", "sample.py")
    tree = git(path, "write-tree")
    identity = "Fixture <pilot@example.invalid> 1700000000 +0000"
    raw = f"tree {tree}\nauthor {identity}\ncommitter {identity}\n\n{FIXTURE}\n".encode()
    pin = git(path, "hash-object", "-t", "commit", "-w", "--stdin", data=raw)
    require(base is None or base == pin, "Unexpected pin")
    git(path, "update-ref", "refs/heads/main", pin)
    return pin


def compatibility(source):
    # The independent check accepts only the sample's finite set of parser variants.
    require(allowed_source(source), "Unrecognized fixture")
    result = subprocess.run([sys.executable,"-I","-B","-S","-c",source+HELD_OUT],
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=15, env={})
    failures=json.loads(result.stdout)
    require(result.returncode==int(bool(failures)) and b"Ran 1 test" in result.stderr
            and b"ERROR:" not in result.stderr,"No compatibility result")
    return dict(status="failure" if result.returncode else "success", log=result.stderr.decode(),
                failed=failures,source_sha256=digest(source))


class GitHub:
    """The HTTP peer builds its own Git objects from the requests, never from the job row."""
    def __init__(self, path, search=None):
        self.path = path
        self.search = search
        self.base = fixture(path,REPO,None)
        self.requests = []
        self.pr = None
        self.check = None
        self.check_digest = None
        self.updates = []
        self.runs = []

    def _test_branch(self):
        head = self.pr["head"]["sha"]
        self.check = compatibility(org_patch._git(self.path,"show",head+":sample.py").decode())
        self.check_digest = digest(json.dumps(self.check,sort_keys=True))
        self.runs.append(dict(id=101*(1+len(self.updates)), head_sha=head, name=CI,
                              app=dict(slug="github-actions"),status="completed",conclusion=self.check["status"]))

    def advance(self, task, plan, bundle, permission):
        """Local fixture only. Git atomically compares both refs and fast-forwards the draft."""
        entry = cloud_github.policy(REPO)
        cloud_github.Client._verify(task, entry, self.pr)
        require(task["repo"]==REPO and self.pr["state"]=="open" and self.pr["draft"] is True
                and self.pr["base"]["sha"]==self.base==task["base"]
                and entry==dict(branch="main",checks={CI:"github-actions"})
                and self.check["status"]=="failure" and self.check_digest==plan["original_ci_sha256"]
                and not self.updates,"The original draft or required check changed")
        head = plan["head"]
        require(sha256(bundle.read_bytes()).hexdigest()==plan["bundle_sha256"]
                and git(self.path,"bundle","unbundle",str(bundle))==head+" HEAD"
                and git(self.path,"show","-s","--format=%P",head)==task["head"]
                and git(self.path,"rev-parse",head+"^{tree}")==plan["tree"], "Wrong revision objects")
        commands = (f"verify refs/heads/main {self.base}\n"
                    f"update refs/heads/{task['branch']} {head} {task['head']}\n")
        with permission():
            git(self.path,"update-ref","--no-deref","--stdin",data=commands.encode())
        self.updates.append(dict(number=task["number"],branch=task["branch"],before=task["head"],after=head))
        self.pr["head"]["sha"]=head
        self._test_branch()

    def connection(self,host,timeout):
        require(host == "api.github.com" and timeout > 0, "Unexpected HTTP destination")
        return self

    def close(self):
        pass

    def getresponse(self):
        return self.response

    def request(self,method,url,body,headers):
        parsed = urlsplit(url)
        prefix = f"/repos/{REPO}/"
        require(parsed.path.startswith(prefix) and headers["Authorization"] == "Bearer offline-fixture",
                "Unexpected repository or credential")
        path = parsed.path[len(prefix):]
        self.requests.append([method,url])
        result = self.respond(method,path,parse_qs(parsed.query),json.loads(body) if body else None)
        self.response = BytesIO(json.dumps(result).encode())
        self.response.status = 201 if method=="POST" else 200

    def respond(self,method,path,query,data):
        def repo(*args, **options):
            return git(self.path,*args,**options)
        if method=="GET":
            if path.startswith("git/ref/heads/"):
                return dict(object=dict(type="commit",sha=repo("rev-parse","refs/"+path[8:])))
            if path=="pulls/25":
                return self.pr
            if self.pr and path==f"commits/{self.pr['head']['sha']}/check-runs":
                require(query["filter"]==["latest"] and query["per_page"]==["100"], "Bad check selection")
                page = int(query.get("page",[1])[0])
                require(page in (1,2), "Excess CI reads")
                return dict(total_count=101,check_runs=[
                    self.runs[-1] if i==100 else
                    dict(id=101*len(self.updates)+i+1,head_sha=self.pr["head"]["sha"],name=f"unit-{i}",
                         app=dict(slug="github-actions"),status="completed",conclusion="success")
                    for i in range((page-1)*100,min(page*100,101))])
        if method=="POST" and not self.pr:
            if path=="git/blobs":
                return dict(sha=repo("hash-object","-w","--stdin",data=b64decode(data["content"],validate=True)))
            if path=="git/trees":
                require(data["base_tree"]==repo("rev-parse",self.base+"^{tree}"),"Wrong base tree")
                repo("read-tree",data["base_tree"])
                for item in data["tree"]:
                    require(item["path"] in ("sample.py",TEST) and item["type"]=="blob","Wrong changed file")
                    repo("update-index","--add","--cacheinfo",item["mode"],item["sha"],item["path"])
                return dict(sha=repo("write-tree"))
            if path=="git/commits":
                require(data["parents"]==[self.base],"Unexpected commit parent")
                def who(row):
                    stamp = int(datetime.fromisoformat(row["date"]).timestamp())
                    return f"{row['name']} <{row['email']}> {stamp} +0000"
                raw = (f"tree {data['tree']}\nparent {self.base}\nauthor {who(data['author'])}\n"
                       f"committer {who(data['committer'])}\n\n{data['message']}")
                return dict(sha=repo("hash-object","-w","-t","commit","--stdin",data=raw.encode()))
            if path=="git/refs":
                require(data["ref"].startswith("refs/heads/codex/studio-"),"Only new Studio branches")
                repo("update-ref",data["ref"],data["sha"],"0"*40)
                return dict(ref=data["ref"],object=dict(sha=data["sha"]))
            if path=="pulls":
                require(data["draft"] is True and data["base"]=="main","Drafts only")
                def ref(name):
                    return dict(repo=dict(full_name=REPO),ref=name,sha=repo("rev-parse","refs/heads/"+name))
                self.pr = dict(number=25,draft=True,state="open",head=ref(data["head"]),base=ref(data["base"]))
                self._test_branch()
                return self.pr
        raise RuntimeError("Unexpected GitHub operation")


async def local_phase(payload,job,tests,guard,native,*,search=None):
    """Execute the normal packaged Python verifier for this one fixed, trusted fixture only."""
    require(native is None and tests==[TEST], "Unexpected check profile")
    with tarfile.open(fileobj=BytesIO(payload),mode="r:gz") as bundle:
        require(set(bundle.getnames())=={"src/sample.py","src/"+TEST,"runner.py"}
                and len(bundle.getnames())==3, "Unexpected source bundle")
        sources = (ORIGINAL,search.selected) if search else (ORIGINAL,FIRST,FIX)
        allowed = (search.tests,) if search else (REGRESSION,REVISED)
        for member, options in (("sample.py",sources),(TEST,allowed)):
            require(bundle.extractfile("src/"+member).read().decode() in options,"Unknown proposal")
    guard(starting=True)
    with TemporaryDirectory() as folder:
        (Path(folder)/"inputs.tgz").write_bytes(payload)
        proc = subprocess.run([sys.executable,"-I","-B","-S","-c",
                inspect.getsource(cloud_ci._supervise)+"\n_supervise()",sha256(payload).hexdigest(),
                job,json.dumps(tests)],cwd=folder,capture_output=True,env={"TMPDIR":folder},
                stdin=subprocess.DEVNULL,timeout=45,check=True)
        return proc.stdout


def scripted(name, model_name, context, schema, instructions, *, search=None, revise=False, **options):
    """Simulate role turns. Adaptive coding decisions use the local test search."""
    options["before_send"]()
    if name=="engineering_issue" and search:
        change, tests = search.propose(context)
        result = dict(title="Preserve numeric chain IDs across input formats",
                      summary="Select the integer conversion using the observed chain ID examples.",
                      changes=[dict(path="sample.py",before=ORIGINAL,content=change),
                               dict(path=TEST,before="",content=tests)],
                      tests=[TEST],drafts=[],read=[],search=[])
    elif name=="engineering_issue":
        require(any(row["path"]=="sample.py" for row in context["files"]), "Pinned source not visible")
        prior = context["issue"].get("previous")
        if prior:
            require(prior["pull"]==25 and prior["ci_failed"]==[CI] and "int(value, 0)" in prior["patch"],
                    "Missing original failing revision")
        change = FIX if prior else FIRST
        result = dict(title="Support hexadecimal IDs and preserve padded IDs" if prior else "Parse hexadecimal IDs",
                      summary="Allow a zkSYS chain ID from a JSON-RPC result.",
                      changes=[dict(path="sample.py",before=ORIGINAL,content=change),
                               dict(path=TEST,before="",content=REVISED if prior else REGRESSION)],
                      tests=[TEST],drafts=[],read=[],search=[])
    else:
        require(name=="organization_turn","Unexpected provider request")
        result = dict(title="Check sample compatibility",signal="progress",report="Review the pinned sample.",
                      focus="Check the observed CI failure.",outlook="",memory="",revisit_minutes=60,
                      messages=[],read="",reference="",
                      deliverable=dict(kind="",title="",body="",code="",fixture="",revision_of=0),
                      project=dict(action="",id=0,title="",body="",status="",lead_id=""))
        if context["you"]["rank"]!="staff":
            result.update(team_lesson="",management=dict(action="",member_id="",rank="",role="",region="",reason=""))
        if context["you"]["id"]=="coordinator":
            direction=("Revise this draft once within its grant after independent review." if revise
                       else "Keep any repair private.")
            result["messages"]=[dict(to="engineering",subject="zkSYS sample build",
                body="Check the sample build against imported chain IDs. "+direction)]
        for offer in context.get("private_engineering", []):
            if failed:=offer.get("failed_draft"):
                require(failed["failed"]==[CI],"Wrong failed check")
                observation, regression = (search.describe(failed) if search else
                    ("Check the padded decimal input 057057 after adding hexadecimal support.",
                     "Require padded decimal and hexadecimal inputs to select chain 57057."))
                result["repo_change"]=dict(draft_job=failed["job"],grant_id=offer["grant_id"],
                                           observation=observation,regression=regression)
            if review:=offer.get("review"):
                require(review["author"]!=context["you"]["id"] and review["failed_draft"]["failed"]==[CI],
                        "No independent review")
                result["repo_change"]=dict(proposal=review["id"],decision="approve",
                    reason="Leading zeroes are valid decimal input in an existing sample configuration.")
    require(model._matches(result,schema), "Invalid scripted response")
    return result,(24,16)


def agent(path,search=None,*,revise=False):
    return SimpleNamespace(db_path=path,catalog=_load_catalog(ROOT/"sources"),model_provider="api",
                           org_cloud_engineering=True,org_api_request=partial(scripted,search=search,revise=revise),
                           org_api_model="fixture-model",
                           org_deployment="fixture",org_shutdown=Event())


def grant(db,now,private,objective,*,revise=False):
    board = cloud_learning.view(db,now)
    target, = [item for item in board["targets"] if item["action"]=="draft_pr" and
               ("initiative" in item)==private]
    extra = dict(initiative=True,category="Correctness",goal=objective,proposals=1,attempts=1,
                 confirm_source=True,confirm_sandbox=True) if private else {}
    return cloud_learning.decide(db,now,dict(action="grant",operation="draft_pr",scope=board["scope"],
                  target=target["target"],actor="engineering",team=True,expires_at=now+86400,day_limit=2 if revise else 1,
                  max_micros=0,limit_micros=0,evidence=(engineering_revision.TERMS if revise else
                      "Regression at the approved pin."),
                  remedy="Hold any further publication for owner review.",confirm=True,
                  request_id="private" if private else "draft",**extra))["result"]["id"]


def journey(out,objective,github,*,revise=False):
    now = 1800000000
    path = out/"workspace.db"
    org_store.init(path,now)
    swarm = agent(path,github.search,revise=revise)
    registration, = cloud_source.configure(swarm)

    def control(action,**options):
        with org_store.database(path) as db:
            version = org_store.settings(db)["version"]
        return organization.act(swarm,dict(action=action,version=version,request_id=action,**options),now=now)

    control("start",goal=objective,budget=96,concurrency=1)
    with org_store.database(path,write=True) as db:
        repair_grant = grant(db,now,True,objective)
        draft_grant = grant(db,now,False,objective,revise=revise)
    assignment = control("code_issue",repo=REPO,base=github.base,registration=registration["registration"],
        description="Parse a hexadecimal JSON-RPC chain ID in the zkSYS sample. Keep decimal support.",
        model=swarm.org_api_model,submit_pr=False,confirm_source=True,confirm_sandbox=True,approved=True)
    if revise:
        with org_store.database(path,write=True) as db:
            engineering_revision.arm(db,assignment["job_id"],now)
    builds = []
    hosted_run = cloud_ci.run

    def checks(work,base,head,tests,commands,logs,guard,**kwargs):
        results = hosted_run(work,base,head,tests,commands,logs,guard,**kwargs)
        source = org_patch._git(work,"show",head+":sample.py").decode()
        if github.search:
            test = org_patch._git(work,"show",head+":"+TEST).decode()
            require((source,test)==(github.search.selected,github.search.tests),"Search inputs changed")
        stage = "private-repair" if builds else "proposal"
        git(work,"bundle","create",str(out/(stage+".bundle")),"HEAD")
        record=dict(stage=stage,base=base,head=head,checks=dict(results),
                    bundle=stage+".bundle",patch=stage+".patch",source_sha256=sha256(source.encode()).hexdigest())
        if builds:
            record["compatibility"]=compatibility(source)
        builds.append(record)
        return results

    def build(job):
        with patch.object(cloud_ci,"run",side_effect=checks):
            require(org_builder.process(swarm,lambda:now), "No queued build")
        with org_store.database(path) as db:
            saved=db.execute("SELECT * FROM org_coding WHERE id=?",(job,)).fetchone()
            require(saved and saved["status"]=="ready",saved["detail"] if saved else "No build receipt")
            require(saved["head"]==builds[-1]["head"] and org_coding.verified_delivery(
                db,saved["case_id"],now,job_id=job),"Commit or checks changed")
            record=builds[-1]
            record.update(job=job,case=saved["case_id"],engineer=saved["engineer_id"],
                          patch_sha256=sha256(saved["patch"].encode()).hexdigest())
            (out/record["patch"]).write_text(saved["patch"])
            return saved

    original=build(assignment["job_id"])
    service=SimpleNamespace(swarm=swarm,org_pull=cloud_github.factory())
    require(cloud_pull.tick(service,lambda:now),"No authorized draft")
    require(github.pr and github.pr["head"]["sha"]==original["head"],"GitHub did not receive tested head")
    builds[0]["compatibility"]=github.check
    now+=300
    require(cloud_pull.tick(service,lambda:now),"No CI observation")
    with org_store.database(path) as db:
        receipt=cloud_pull.read(db,original,now=now)
        if github.search and receipt.get("ci")=="failed":
            offer=org_ci_followup.offer(db,original["engineer_id"],repair_grant,now)
            require(offer==dict(job=original["id"],pull=receipt["number"],head=original["head"],failed=[CI]),
                    "No current private authority for this exact check")
    decision=None
    if receipt.get("ci")=="passed":
        require(github.search and github.check["status"]=="success" and "followup" not in receipt,
                "A passing draft must not use the private grant")
    else:
        require(receipt["ci"]=="failed" and receipt["failed"]==[CI] and "followup" in receipt,
                "Did not verify complete CI failure")
        if github.search:
            github.search.observe(receipt,builds[0],github.check_digest)
        org_store.init(path,now)
        swarm=agent(path,github.search,revise=revise)
        for _ in range(7):
            now+=10
            require(org_runtime.process_one(swarm,clock=lambda:now),"No review turn available")
            with org_store.database(path) as db:
                decision=db.execute("SELECT * FROM org_patch_proposals WHERE job IS NOT NULL").fetchone()
                if decision:
                    break
        require(decision and decision["grant_id"]==repair_grant and decision["actor"]!=decision["reviewer"]
                and decision["decision"]=="approve","Missing independent repair authorization")
        now+=10
        org_store.init(path,now)
        swarm=agent(path,github.search,revise=revise)
        repaired=build(decision["job"])
        require(repaired["head"]!=original["head"] and builds[-1]["compatibility"]["status"]=="success",
                "The private revision must now pass the same external case")
    revision=None
    if revise and decision:
        def adapter():
            return engineering_revision.Revision(swarm,github,cloud_github.factory(),original["id"],
                                                 CI,TEST,lambda:now)
        adapter().deliver()
        for read in range(2):
            now+=10
            org_store.init(path,now)
            swarm=agent(path,github.search,revise=True)
            revision=adapter().confirm()
            if revision["state"]=="verified":
                break
        revision["readbacks"]=read+1
    with org_store.database(path) as db:
        require(db.execute("SELECT count(*) FROM org_drafts").fetchone()[0]==1,"Unexpected second delivery")
        receipt=cloud_pull.read(db,original,now=now)
        receipt.pop("url",None)  # A synthetic pull request must never suggest a real destination.
        if decision:
            require("ready" in receipt["followup"] and receipt["ci"]=="failed",
                    "Do not replace the original CI status with private test results")
        claims=[dict(row) for row in db.execute("SELECT grant_id,actor,outcome FROM org_grant_claims ORDER BY id")]
        expected=[draft_grant,repair_grant] if decision else [draft_grant]
        outcomes=["succeeded"]*len(expected)
        if revision:
            expected.append(draft_grant)
            outcomes.append("succeeded" if revision["state"]=="verified" else "unknown")
        require([row["grant_id"] for row in claims]==expected
                and [row["outcome"] for row in claims]==outcomes,"Incorrect grant usage")
        calls=org_runtime.allowance(db,now)["calls"]
        call_limit=org_store.settings(db)["budget"]
        turns=[dict(row) for row in db.execute("""SELECT t.id,t.member_id,t.status,t.charged,j.id AS job
            FROM org_turns t LEFT JOIN org_coding j ON j.turn_id=t.id ORDER BY t.id""")]
        require(sum(t["charged"] for t in turns)==calls and [t["job"] for t in turns if t["job"]]==
                [b["job"] for b in builds],"Worker accounting disagrees with the verified jobs")
    record=dict(state="verified",objective=objective,sample=FIXTURE,pin=github.base,builds=builds,
                draft=receipt,requests=github.requests,
                private_review=decision and dict(actor=decision["actor"],reviewer=decision["reviewer"],
                                                 reason=decision["reason"]),
                grants=claims,calls=calls,call_limit=call_limit,turns=turns,cost_micros=None,human_interventions=0,
                setup=["Start","private proposal grant","draft PR grant","pinned issue"],
                simulated=["GitHub HTTPS","model choices and usage","owner permissions","clock","Sandbox service"],
                executed=["Git objects","SQLite worker","five Python checks per change","padded-input compatibility"],
                next_action=("Private correction verified locally. The simulated draft still fails CI. "
                             "A replacement publication requires separate owner authorization." if decision
                             else "Draft passed simulated CI. Merge and deployment need separate authorization."))
    if revise:
        record.update(original_draft=receipt,revision=revision)
        record["setup"][2]="one draft plus one reviewed fast-forward on that draft"
        if revision:
            record.update(draft=revision["draft"],state=revision["state"])
            record["executed"].append("Fresh five-phase checks on the draft successor")
            record["next_action"]=("Revised simulated draft passed CI. Merge and deployment need separate authorization."
                if revision["state"]=="verified" else
                "Check the existing draft and CI before any further action. The revision will not be resent.")
    if github.search:
        record["adaptive"]=github.search.report(record)
        if revision:
            counts=record["adaptive"]["decision_counts"]
            counts["verified_phases"]+=len(revision["checks"])
            counts["compatibility_runs"]+=len(github.updates)
            counts["simulated_draft_updates"]=len(github.updates)
        record["executed"].append("Local parser search against generated regressions")
        record["simulated"]=["GitHub HTTPS","review and coordination responses","model usage",
                             "owner permissions","clock","Sandbox service"]
    return record


def _execute(directory,objective,search=None,*,revise=False):
    require(not revise or search is not None, "Use adaptive mode for a draft revision")
    start=time.monotonic()
    out=Path(directory).resolve()
    out.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=out) as tmp, ExitStack() as scope:
        root=Path(tmp).resolve()
        remote=root/"github"
        remote.mkdir()
        github=GitHub(remote,search)
        key=root/"synthetic-token"
        key.write_text("offline-fixture")
        settings=dict(STUDIO_MODEL_PROVIDER="api",CLOUD_REPOSITORIES=REPO+"@"+github.base,
                      CLOUD_DRAFT_TOKEN_FILE=str(key),VERCEL_ENV="production",VERCEL_DEPLOYMENT_ID="fixture",
                      VERCEL_PROJECT_ID="offline",CLOUD_DRAFT_REPOSITORIES=json.dumps({
                          REPO:dict(branch="main",checks={CI:"github-actions"})}))
        scope.enter_context(patch.dict(os.environ,settings,clear=True))
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            scope.enter_context(patch(target,side_effect=AssertionError("Offline pilot")))
        scope.enter_context(patch.object(cloud_source,"_prepare",side_effect=fixture))
        scope.enter_context(patch.object(cloud_ci,"_phase",new=partial(local_phase,search=search)))
        scope.enter_context(patch.object(cloud_github,"HTTPSConnection",new=github.connection))
        record=journey(root,objective,github,revise=revise)
        for build in record["builds"]:
            for key in ("bundle","patch"):
                (root/build[key]).replace(out/build[key])
        if revision:=record.get("revision"):
            (root/revision["bundle"]).replace(out/revision["bundle"])
        record["elapsed_ms"]=round((time.monotonic()-start)*1000)
        (root/"engineering.json").write_text(json.dumps(record,indent=2,allow_nan=False)+"\n")
        (root/"engineering.json").replace(out/"engineering.json")
    return record


def _child(directory,objective,observations=None,*,revise=False):
    """Run in a child process so the synthetic transport never touches the caller's worker."""
    args=[sys.executable,"-B",str(Path(__file__).resolve()),str(Path(directory).resolve()),
          "--objective",objective]
    if observations is not None:
        args.append("--adaptive")
    if revise:
        args.append("--revise")
    proc=subprocess.run(args,input=json.dumps(observations),capture_output=True,text=True,timeout=180)
    if proc.returncode:
        raise RuntimeError(proc.stderr)
    return json.loads(proc.stdout)


def run(directory,objective=OBJECTIVE):
    return _child(directory,objective)


def run_adaptive(directory, *, objective, observations, revise=False):
    """Opt in to one revision on the original simulated draft, checked on its new head."""
    if type(revise) is not bool:
        raise ValueError("Explicitly choose whether to revise this simulated draft.")
    return _child(directory,objective,validate(observations),revise=revise)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    parser.add_argument("--objective",default=OBJECTIVE)
    parser.add_argument("--adaptive",action="store_true",help="Read numeric observation rows as JSON on stdin.")
    parser.add_argument("--revise",action="store_true",help="Authorize one tested update to the same local draft.")
    args=parser.parse_args()
    if args.revise and not args.adaptive:
        parser.error("--revise requires --adaptive")
    search=None
    if args.adaptive:
        raw=sys.stdin.buffer.read(8193)
        if len(raw)>8192:
            parser.error("Use at most 8 KiB of observation data.")
        search=Search(json.loads(raw))
    print(json.dumps(_execute(args.directory,args.objective,search,revise=args.revise),indent=2,allow_nan=False))
