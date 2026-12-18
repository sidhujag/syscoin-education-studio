"""One reviewed fast-forward on a failed draft. No retroactive or implicit authority."""
from hashlib import sha256
import json
import os
import re

from . import cloud_github, org_ci_followup, org_grants, org_patch
from .org_engineering import Refused
from .org_store import compact


def mandate(name,base,registration):
    """An operator opts in to a particular repository ID, pin and draft author."""
    try:
        config=json.loads(os.getenv("CLOUD_DRAFT_REVISIONS","{}"),object_pairs_hook=cloud_github._unique)
        row=config.get(name) if isinstance(config,dict) else None
        if (not isinstance(row,dict) or set(row)!={"repository_id","base","author"}
                or type(row["repository_id"]) is not int or not 0<row["repository_id"]<2**53
                or not isinstance(row["author"],str) or not re.fullmatch(r"[a-z0-9-]{1,90}\[bot\]",row["author"])
                or row["base"]!=base or not cloud_github._SHA.fullmatch(base)):
            return
        policy=cloud_github.fingerprint(name)
        if policy:
            scope=[name,registration,policy,base,row["repository_id"],row["author"]]
            return dict(row,target="draft-revision:"+sha256(compact(scope).encode()).hexdigest())
    except (ValueError,RecursionError,Refused):
        return


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_draft_revisions'").fetchone()


def arm(db,now,job):
    if not org_ci_followup.installed(db) or not db.execute(
            "SELECT 1 FROM org_ci_followups WHERE job=?",(job["id"],)).fetchone():
        return
    scope=mandate(job["repo"],job["base"],job["registration"])
    grant=scope and org_grants.find(db,now,job["engineer_id"],"draft_pr",scope["target"])
    if not grant:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_draft_revisions(
        original INTEGER PRIMARY KEY REFERENCES org_ci_followups(job),
        permission INTEGER NOT NULL REFERENCES org_grants(id), version INTEGER NOT NULL,
        raw TEXT NOT NULL DEFAULT '', runs TEXT NOT NULL DEFAULT '', child INTEGER UNIQUE REFERENCES org_drafts(job))""")
    db.execute("INSERT INTO org_draft_revisions(original,permission,version) VALUES(?,?,?)",
               (job["id"],grant["id"],grant["revision"]))


def _source(db,now,job,*,parked=False):
    """Rejoin both tested jobs, original claims, completed review and three current permissions."""
    if not installed(db):
        return
    source=db.execute("""SELECT r.*,f.checked,f.proof,f.job AS job,g.target AS private_target,
            d.number,d.head,d.report,d.state,d.token,j.branch,j.patch,p.reviewer,p.id AS proposal,p.digest,p.grant_id
        FROM org_draft_revisions r JOIN org_ci_followups f ON f.job=r.original
        JOIN org_patch_proposals p ON p.id=f.proposal AND p.grant_id=f.authority
        JOIN org_grants g ON g.id=f.authority
        JOIN org_drafts d ON d.job=f.job JOIN org_coding j ON j.id=d.job
        JOIN org_turns t ON t.id=p.reviewed AND t.member_id=p.reviewer AND t.epoch=j.epoch
        JOIN org_turns a ON a.id=p.proposed AND a.member_id=p.actor AND a.epoch=j.epoch
        WHERE p.job=:id AND p.case_id=:case_id AND p.decision='approve' AND p.reviewer!=p.actor
          AND p.actor=j.engineer_id AND p.actor=:engineer_id AND j.base=:base AND j.repo=:repo
          AND j.epoch=:epoch AND j.registration=:registration AND t.charged AND t.status='completed'
          AND a.charged AND a.status='completed' AND f.checked>0 AND r.runs!=''""",dict(job)).fetchone()
    if not source or source["state"]!=("prior" if parked else "draft"):
        return
    digest=org_grants._digest(source["digest"])
    if not db.execute("""SELECT 1 FROM org_grant_claims WHERE grant_id=? AND revision=1 AND actor=?
            AND action='draft_pr' AND target=? AND request_id=? AND evidence=? AND outcome='succeeded' AND receipt=?""",
            (source["grant_id"],job["engineer_id"],source["private_target"],digest,digest,
             org_grants._digest(f"proposal-{source['proposal']}"))).fetchone():
        return
    from . import org_initiative
    spec=next((item["initiative"] for item,key in org_initiative.targets(db,now)
               if key==source["private_target"]),None)
    if not spec or source["reviewer"] not in spec["reviewers"]:
        return
    scope=mandate(job["repo"],job["base"],job["registration"])
    grant=scope and org_grants.find(db,now,job["engineer_id"],"draft_pr",scope["target"])
    if not grant or (grant["id"],grant["revision"])!=(source["permission"],source["version"]):
        return
    proof=org_ci_followup._proof(db,source["job"],now,parked=parked)
    if (not proof or compact(proof)!=source["proof"] or not parked and not 0<=now-source["checked"]<=600
            or json.loads(source["report"]).get("check_runs")!=json.loads(source["runs"])):
        return
    return source,dict(scope,original=source["job"],number=source["number"],branch=source["branch"],
                       parent=source["head"],failed=proof["failed"],runs=json.loads(source["runs"]),
                       grant_id=grant["id"],grant_revision=grant["revision"])


def prepare(db,now,job):
    if pair:=_source(db,now,job):
        row,change=pair
        return row["raw"],row["patch"],change


def parent(work,base,head,plan):
    """Reproduce the first Git object and make it the parent BEFORE all five isolated checks."""
    from . import cloud_pull
    raw,patch,change=plan
    old=change["parent"]
    commit=cloud_pull._commit(raw,base,old)
    index=work/".git"/"prior-index"
    git=org_patch._git
    git(work,"read-tree",base,index=index)
    git(work,"apply","--cached","--whitespace=nowarn","-",data=patch.encode(),index=index)
    if (git(work,"write-tree",index=index).decode().strip()!=commit["tree"]
            or git(work,"hash-object","-t","commit","-w","--stdin",data=raw.encode()).decode().strip()!=old):
        raise Refused("The failed draft no longer matches its tested commit.")
    candidate=git(work,"cat-file","commit",head).decode()
    cloud_pull._commit(candidate,base,head)
    candidate=candidate.replace("\nparent "+base,"\nparent "+old,1)
    new=git(work,"hash-object","-t","commit","-w","--stdin",data=candidate.encode()).decode().strip()
    cloud_pull._commit(candidate,old,new)
    git(work,"update-ref","--no-deref","HEAD",new,head)
    return new


def record(db,now,job,head,raw,change):
    """Queue the tested child on its own receipt. It can never enter the new-PR path."""
    from . import cloud_pull
    if not raw or not (pair:=_source(db,now,job)) or pair[1]!=change:
        return
    cloud_pull._commit(raw,change["parent"],head)
    db.execute("""INSERT INTO org_drafts(job,grant_id,grant_revision,scope,binding,state,head,raw,number,due,updated)
        VALUES(?,?,?,?,?,'queued',?,?,?,?,?)""",
        (job["id"],change["grant_id"],change["grant_revision"],cloud_github.fingerprint(job["repo"]),
         cloud_pull._binding(job),head,raw,change["number"],now,now))
    db.execute("UPDATE org_draft_revisions SET child=? WHERE original=?",(job["id"],change["original"]))


def permitted(db,now,task):
    job=db.execute("SELECT * FROM org_coding WHERE id=?",(task["job"],)).fetchone()
    pair=job and _source(db,now,job,parked=task.get("parked",True))
    if not pair:
        return False
    row,change=pair
    if (row["child"]!=job["id"] or row["token"] or any(task[k]!=change[k] for k in ("grant_id","grant_revision","number"))
            or task["state"]=="queued" and not 0<=now-row["checked"]<=600
            or "advance" in task and task["advance"]!=change or job["patch"]==row["patch"]):
        return False
    task.update(advance=change,branch=change["branch"])
    return True
