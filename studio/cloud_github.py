"""Scoped GitHub App installation transport for a new, uniquely named draft only."""
from base64 import b64encode
from hashlib import sha256
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import re
from urllib.parse import quote, urlencode

from . import cloud_source
from .org_engineering import Refused

_SHA = re.compile(r"[0-9a-f]{40}")
_BRANCH = re.compile(r"codex/studio-[1-9]\d*-[0-9a-f]{16}")
_REF = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._/-]{0,127}")
_ERROR = "Check the deployment's approved draft repositories, branches and required checks."
_MISMATCH = "GitHub did not confirm the exact repository, branch and tested commit."


def _ref(value):
    return (isinstance(value,str) and _REF.fullmatch(value) and ".." not in value
            and "//" not in value and not value.endswith(("/",".",".lock")))


def _unique(items):
    if len(items)!=len(dict(items)):
        raise Refused(_ERROR)
    return dict(items)


def policy(repo):
    """Independent operator scope. A public checkout alone never enables a write."""
    try:
        settings=json.loads(os.getenv("CLOUD_DRAFT_REPOSITORIES","{}"),object_pairs_hook=_unique)
        if not isinstance(settings,dict):
            raise Refused(_ERROR)
        entry=settings.get(repo)
        if entry is None:
            return
        cloud_source._check_repo(repo)
        if (not isinstance(entry,dict) or set(entry)-{"branch","checks","environment"}
                or not _ref(entry.get("branch")) or
                ("environment" in entry and not _ref(entry["environment"]))):
            raise Refused(_ERROR)
        checks=entry.get("checks")
        if (not isinstance(checks,dict) or not 1<=len(checks)<=20 or
            any(not name.isprintable() or not 1<=len(name)<=100 or not _ref(app)
                for name,app in checks.items())):
            raise Refused(_ERROR)
        return entry
    except (TypeError,ValueError,RecursionError):
        raise Refused(_ERROR) from None


def fingerprint(repo):
    value=policy(repo)
    if value:
        return sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()


class Missing(Exception):
    """Optional evidence is unavailable."""


def factory():
    """No network or token reads at startup. A mounted file supplies a rotating installation token."""
    filename=os.getenv("CLOUD_DRAFT_TOKEN_FILE","")
    if not os.getenv("CLOUD_DRAFT_REPOSITORIES") or not filename or not Path(filename).is_absolute():
        return None
    return Client(lambda method,path,body,guard:_send(filename,method,path,body,guard))


def _send(filename,method,path,body,guard):
    with open(filename,"rb") as source:
        token=source.read(4097).strip()
    if not 1<=len(token)<=4096 or not token.isascii() or any(c<=32 or c>=127 for c in token):
        raise Refused("The GitHub installation is unavailable.")
    headers={"Authorization":"Bearer "+token.decode("ascii"),"Accept":"application/vnd.github+json",
             "User-Agent":"Studio-Engineering","Content-Type":"application/json"}
    client=HTTPSConnection("api.github.com",timeout=15)
    try:
        guard(method!="GET")
        client.request(method,path,json.dumps(body).encode() if body is not None else None,headers)
        with client.getresponse() as response:
            if response.status==404 and method=="GET":
                raise Missing
            if response.status not in (200,201):
                raise Refused("GitHub did not confirm the operation.")
            value=response.read(4*1024*1024+1)
            if len(value)>4*1024*1024:
                raise Refused("Narrow the GitHub evidence.")
            return json.loads(value,object_pairs_hook=_unique)
    finally:
        client.close()


class Client:
    """Only a verified commit can be published. No update-ref, merge, or deploy method."""
    def __init__(self,transport):
        self.transport=transport

    def _scope(self,task,guard):
        name=task["repo"]
        entry=policy(name)
        if (not entry or fingerprint(name)!=task["scope"] or not _BRANCH.fullmatch(task["branch"])
                or not _SHA.fullmatch(task["base"]) or not _SHA.fullmatch(task["head"])):
            raise Refused(_MISMATCH)
        def request(path,body=None):
            guard(body is not None)
            return self.transport("GET" if body is None else "POST","/repos/"+name+path,body,guard)
        return entry,request

    def publish(self,task,objects,guard):
        entry,request=self._scope(task,guard)
        branch=entry["branch"]
        def check_base():
            ref=request("/git/ref/heads/"+quote(branch,safe="/"))
            if ref["object"]["type"]!="commit" or ref["object"]["sha"]!=task["base"]:
                raise Refused("The approved target branch moved.")
        def create(path,body,expected):
            if request(path,body)["sha"]!=expected:
                raise Refused(_MISMATCH)
        check_base()
        seen=set()
        for file in objects["files"]:
            if file["sha"] not in seen:
                create("/git/blobs",dict(content=b64encode(file["data"]).decode(),encoding="base64"),file["sha"])
                seen.add(file["sha"])
        tree=[dict(path=f["path"],mode=f["mode"],type="blob",sha=f["sha"]) for f in objects["files"]]
        create("/git/trees",dict(base_tree=objects["base_tree"],tree=tree),objects["commit"]["tree"])
        create("/git/commits",objects["commit"],task["head"])
        check_base()
        ref="refs/heads/"+task["branch"]
        receipt=request("/git/refs",dict(ref=ref,sha=task["head"]))
        if receipt.get("ref")!=ref or receipt["object"]["sha"]!=task["head"]:
            raise Refused(_MISMATCH)
        check_base()
        current=request("/git/ref/heads/"+quote(task["branch"],safe="/"))
        if current["object"]["type"]!="commit" or current["object"]["sha"]!=task["head"]:
            raise Refused(_MISMATCH)
        body=("Proposed change from Studio Engineering. The regression failed on the base and "
              "passed on the tested commit. Repository CI and human review are separate.\n\n"
              f"Base {task['base']}\n\nTested commit {task['head']}")
        if task["prior"]:
            body+=f"\n\nRevision of #{task['prior']}."
        result=request("/pulls",dict(title=objects["commit"]["message"].strip()[:120],body=body,
                                    head=task["branch"],base=branch,draft=True))
        self._verify(task,entry,result)
        if result.get("draft") is not True or result.get("state")!="open" or result["base"]["sha"]!=task["base"]:
            raise Refused(_MISMATCH)
        return result["number"]

    @staticmethod
    def _verify(task,entry,row):
        if (type(row.get("number")) is not int or not 0<row["number"]<10**12 or
            (task["number"] and row["number"]!=task["number"]) or
            row["head"]["repo"]["full_name"]!=task["repo"] or row["base"]["repo"]["full_name"]!=task["repo"] or
            row["head"]["ref"]!=task["branch"] or row["base"]["ref"]!=entry["branch"]
            or row["head"]["sha"]!=task["head"]):
            raise Refused(_MISMATCH)

    @staticmethod
    def _ci(request,entry,head):
        page=request("/commits/"+head+"/check-runs?filter=latest&per_page=100")
        checks=page["check_runs"]
        found={}
        for run in checks:
            name=run["name"]
            if name not in entry["checks"] or not run.get("app") or run["app"]["slug"]!=entry["checks"][name]:
                continue
            if run["head_sha"]!=head or name in found:
                return "unknown",[],False
            found[name]=run.get("conclusion") if run.get("status")=="completed" else None
        failed=[name for name,result in found.items() if result not in (None,"success")]
        complete=type(page.get("total_count")) is int and page["total_count"]==len(checks)
        if failed:
            # A cancelled, partial or still-running suite can merit attention
            # without demonstrating a regression worth spending calls on.
            verified=complete and all(found.get(k) in ("success","failure") for k in entry["checks"])
            return "failed",failed,verified
        if not complete:
            return "unknown",[],False
        return ("passed" if all(found.get(k)=="success" for k in entry["checks"]) else "pending"),[],False

    @staticmethod
    def _release(request,entry,merge):
        # A latest tag or a successful deployment on its own proves nothing about this change.
        release=request("/releases/latest")
        tag=release.get("tag_name")
        if (not _ref(tag) or release["draft"] or release["prerelease"] or not release.get("published_at")):
            return {}
        obj=request("/git/ref/tags/"+quote(tag,safe="/"))["object"]
        if obj["type"]=="tag" and _SHA.fullmatch(obj["sha"]):
            obj=request("/git/tags/"+obj["sha"])["object"]
        if obj["type"]!="commit" or not _SHA.fullmatch(obj["sha"]):
            return {}
        sha=obj["sha"]
        if sha!=merge:
            comparison=request("/compare/"+merge+"..."+sha+"?per_page=1")
            if comparison.get("status")!="ahead" or comparison["merge_base_commit"]["sha"]!=merge:
                return {}
        proof=dict(tag=tag,release=sha)
        if env:=entry.get("environment"):
            deployments=request("/deployments?"+urlencode(dict(environment=env,per_page=1)))
            if deployments and deployments[0]["sha"]==sha and deployments[0]["environment"]==env:
                deployment=deployments[0]["id"]
                if type(deployment) is int and deployment>0:
                    statuses=request(f"/deployments/{deployment}/statuses?per_page=1")
                    if statuses and statuses[0].get("state")=="success":
                        proof.update(environment=env,deployment=deployment)
        return proof

    def observe(self,task,guard):
        entry,request=self._scope(task,guard)
        if task["number"]:
            row=request("/pulls/"+str(task["number"]))
        else:
            # Creation can succeed even if the worker lost its receipt. Never replay that write.
            query=urlencode(dict(state="all",head=task["repo"].split("/")[0]+":"+task["branch"],
                                 base=entry["branch"],per_page=2))
            page=request("/pulls?"+query)
            if not isinstance(page,list) or len(page)!=1:
                return None
            row=page[0]
            if row.get("draft") is not True or row["base"]["sha"]!=task["base"]:
                return None
        self._verify(task,entry,row)
        state="closed" if row["state"]=="closed" else "draft" if row["draft"] else "open"
        data=dict(number=row["number"],status=state,head=task["head"],ci="unknown",failed=[])
        if task["number"]:
            data["ci"],data["failed"],verified=self._ci(request,entry,task["head"])
            if (verified and row["state"]=="open" and row["draft"] is True
                    and row["base"].get("sha")==task["base"]):
                data["_failed_base"]=task["base"]
        if state=="closed" and row.get("merged") is True and _SHA.fullmatch(row.get("merge_commit_sha") or ""):
            data.update(status="merged",merge=row["merge_commit_sha"])
            try:
                data.update(self._release(request,entry,data["merge"]))
            except Missing:
                pass
        return data
