"""Grant-bound draft deliveries, separate from local patch approval and project CI.

The first lease crosses the publication boundary exactly once. Recovery can
only read GitHub, even if the previous worker died before saving a PR number.
"""
from datetime import datetime, timezone
from hashlib import sha1, sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time
import uuid

from . import cloud_github, cloud_snapshot, cloud_source, org_coding, org_engineering as eng, org_patch
from . import cloud_revision, org_runtime, org_store
from .org_store import compact, database

_LEASE=420
_OPEN="('queued','dispatch','unknown','draft','open','merged')"
_REFERENCE=re.compile(r"tree ([0-9a-f]{40})\nparent ([0-9a-f]{40})\n"
                      r"author Studio Engineering <studio@example.invalid> ([0-9]{1,12}) [+]0000\n"
                      r"committer Studio Engineering <studio@example.invalid> ([0-9]{1,12}) [+]0000\n\n"
                      r"([^\n]{1,200})\n")


def _grants():
    from . import org_grants
    return org_grants


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_drafts'").fetchone())


def pending(db,until):
    return installed(db) and bool(db.execute(f"""SELECT 1 FROM org_drafts
        WHERE state IN {_OPEN} AND due<=? LIMIT 1""",(until,)).fetchone())


def _request_id(row):
    return f"draft-{row['job']}-{row['revision']}-{row['head']}"


def claimed(db,case_id):
    """A reservation alone is not a send. Require proof of refusal on every claimed revision."""
    if not installed(db):
        return False
    from . import org_grants
    for row in db.execute("""SELECT d.*,j.id,j.case_id,j.epoch,j.lead,j.engineer_id,j.repo,j.registration,
            j.base,j.branch,j.revision,j.status,j.request_id,j.head AS tested
        FROM org_drafts d JOIN org_coding j ON d.job=j.id WHERE j.case_id=?
          AND (d.claim IS NOT NULL OR d.number!=0 OR d.tries>0 OR d.state NOT IN ('waiting','queued','held'))""",
        (case_id,)):
        # Only _save on the initial dispatch before any write records a failed claim.
        # An unknown or published draft can also be held after a registration change.
        if (row["state"]!="held" or row["number"] or row["tries"]!=1 or row["report"]!="{}"
                or row["token"] or not row["head"] or row["head"]!=row["tested"] or row["binding"]!=_binding(row)
                or not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_grant_claims'").fetchone()):
            return True
        if row["status"]=="revision_requested":
            # Owner review advances this job by one. Verify that exact transition
            # before checking the claim against the original tested revision.
            if not db.execute("""SELECT 1 FROM org_code_reviews r JOIN org_case_history h
                    ON h.case_id=? AND h.revision=? AND h.request_id=? AND h.operation='revision_requested'
                    AND h.evidence=r.head AND h.at=r.at
                    WHERE r.job_id=? AND r.head=? AND r.decision='revise'""",
                    (row["case_id"],row["revision"],row["request_id"],row["job"],row["head"])).fetchone():
                return True
            row=dict(row,revision=row["revision"]-1)
        if not db.execute("""SELECT 1 FROM org_grant_claims WHERE id=? AND grant_id=? AND revision=?
                AND action='draft_pr' AND actor=? AND target=? AND request_id=? AND evidence=?
                AND outcome='failed' AND receipt='' AND reported=? AND started<=reported""",
                (row["claim"],row["grant_id"],row["grant_revision"],row["engineer_id"],row["repo"],
                 org_grants._digest(_request_id(row)),org_grants._digest(row["head"]),row["updated"])).fetchone():
            return True
    return False


def unresolved_case(db,repo,base,description=None,*,case_id=None):
    """Match original issue text even after owner review notes change a revision."""
    if not installed(db):
        return
    # A correction has a known number even when the ref write is unresolved.
    # Keep both cases on hold until the one-shot claim has a definite receipt.
    correction=""
    if cloud_revision.installed(db):
        correction=""" UNION ALL SELECT j.id FROM org_draft_revisions x JOIN org_drafts child
            ON child.job=x.child JOIN org_grant_claims c ON c.id=child.claim JOIN org_coding j ON j.id IN (x.original,x.child)
            WHERE c.outcome IN ('pending','unknown')"""
    row=db.execute(f"""WITH issues(description) AS (
            SELECT :description UNION ALL
            SELECT description FROM org_coding WHERE case_id=:case_id AND repo=:repo AND base=:base),
        pending(job) AS (SELECT job FROM org_drafts WHERE number=0 AND state IN ('dispatch','unknown','unresolved')
            {correction})
        SELECT sent.case_id FROM pending d JOIN org_coding sent ON sent.id=d.job
        WHERE (sent.case_id=:case_id OR (sent.repo=:repo AND sent.base=:base AND EXISTS (
              SELECT 1 FROM org_coding issue WHERE issue.case_id=sent.case_id AND issue.repo=sent.repo
              AND issue.base=sent.base AND issue.description IN (SELECT description FROM issues))))
        ORDER BY d.job DESC LIMIT 1""",dict(case_id=case_id,repo=repo,base=base,description=description)).fetchone()
    if row:
        return row[0]


def _binding(job):
    # Revisions can advance on local acceptance. These fields must never move.
    fields=("id","case_id","epoch","lead","engineer_id","repo","registration","base","branch")
    return sha256(compact([job[k] for k in fields]).encode()).hexdigest()


def _permitted(db,now,task):
    if "advance" in task.keys():
        return cloud_revision.permitted(db,now,task)
    grant=_grants().find(db,now,task["engineer_id"],"draft_pr",task["repo"])
    return bool(grant and grant["id"]==task["grant_id"] and grant["revision"]==task["grant_revision"])


def bind(db,now,job):
    """A later configuration or grant cannot publish an old assignment."""
    if job["repo"]==cloud_snapshot.REPO or not cloud_github.factory():
        return
    try:
        scope=cloud_github.fingerprint(job["repo"])
    except eng.Refused:
        return
    if not scope:
        return
    grant=_grants().find(db,now,job["engineer_id"],"draft_pr",job["repo"])
    if not grant:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_drafts(
        job INTEGER PRIMARY KEY REFERENCES org_coding(id), grant_id INTEGER NOT NULL, grant_revision INTEGER NOT NULL,
        scope TEXT NOT NULL, binding TEXT NOT NULL,
        claim INTEGER, state TEXT NOT NULL, head TEXT NOT NULL DEFAULT '', raw TEXT NOT NULL DEFAULT '',
        number INTEGER NOT NULL DEFAULT 0, prior INTEGER NOT NULL DEFAULT 0,
        token TEXT NOT NULL DEFAULT '', due INTEGER NOT NULL DEFAULT 0, updated INTEGER NOT NULL,
        report TEXT NOT NULL DEFAULT '{}', tries INTEGER NOT NULL DEFAULT 0)""")
    db.execute("CREATE INDEX IF NOT EXISTS org_draft_due ON org_drafts(state,due)")
    older=db.execute("""SELECT d.number FROM org_drafts d JOIN org_coding j ON d.job=j.id
        WHERE j.case_id=? AND j.registration=? AND j.repo=? AND d.number>0
        AND j.status='revision_requested' ORDER BY d.job DESC LIMIT 1""",
        (job["case_id"],job["registration"],job["repo"])).fetchone()
    db.execute("""INSERT INTO org_drafts(job,grant_id,grant_revision,scope,binding,state,prior,updated)
                  VALUES(?,?,?,?,?,'waiting',?,?)""",
               (job["id"],grant["id"],grant["revision"],scope,_binding(job),older[0] if older else 0,now))
    from . import org_ci_followup
    org_ci_followup.arm(db,job,now)
    cloud_revision.arm(db,now,job)


def retire(db,changed,now):
    """A pin change cancels queued writes permanently, even if the pin returns before the next tick."""
    if not installed(db):
        return
    for name in changed:
        db.execute("""UPDATE org_drafts SET state='held',raw='',updated=? WHERE state IN ('waiting','queued')
                      AND job IN (SELECT id FROM org_coding WHERE repo=?)""",(now,name))


def _commit(raw,base,head):
    data=raw.encode()
    match=_REFERENCE.fullmatch(raw)
    if (not match or match[2]!=base or not match[5].isprintable()
            or sha1(b"commit "+str(len(data)).encode()+b"\0"+data).hexdigest()!=head):
        raise eng.Refused("The draft commit no longer matches the tested revision.")
    def identity(timestamp):
        when=datetime.fromtimestamp(int(timestamp),timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return dict(name="Studio Engineering",email="studio@example.invalid",date=when)
    return dict(tree=match[1],parents=[base],author=identity(match[3]),committer=identity(match[4]),message=match[5]+"\n")


def record(db,job,now,head,raw):
    if not installed(db):
        return
    try:
        _commit(raw or "",job["base"],head)
    except (eng.Refused,ValueError,OverflowError):
        db.execute("UPDATE org_drafts SET state='held',head=?,updated=? WHERE job=? AND state='waiting'",
                   (head,now,job["id"]))
        return
    saved=db.execute("""UPDATE org_drafts SET state='queued',head=?,raw=?,due=?,updated=?
                  WHERE job=? AND state='waiting'""",(head,raw,now,now,job["id"]))
    if saved.rowcount and cloud_revision.installed(db):
        db.execute("UPDATE org_draft_revisions SET raw=? WHERE original=?",(raw,job["id"]))


def capture(work,head):
    """Read the small, exact commit header before the disposable worktree disappears."""
    if cloud_github.factory():
        return org_patch._git(work,"cat-file","commit",head).decode()


def _objects(repo,task):
    """Rebuild the tree by applying the retained, screened diff to the pinned parent."""
    parent=task["advance"]["parent"] if "advance" in task else task["base"]
    commit=_commit(task["raw"],parent,task["head"])
    with cloud_source.checkout(repo) as source, TemporaryDirectory(prefix="studio-draft-") as temp:
        work=Path(temp).resolve()/"checkout"
        org_patch.checkout(source,task["base"],work)
        def git(*args,**kw):
            return org_patch._git(work,*args,**kw)
        git("apply","--cached","--whitespace=nowarn","-",data=task["patch"].encode())
        if git("write-tree").strip().decode()!=commit["tree"]:
            raise eng.Refused("The reviewed patch does not reproduce the tested tree.")
        base_tree=git("rev-parse",task["base"]+"^{tree}").strip().decode()
        changes=git("diff-index","--cached","--no-renames","--raw","--no-abbrev","-z",task["base"])
        rows=changes.removesuffix(b"\0").split(b"\0")
        if not 2<=len(rows)<=128 or len(rows)%2:
            raise eng.Refused("Choose a bounded patch.")
        files=[]
        for fields,name in zip(rows[::2],rows[1::2]):
            _,mode,_,oid,action=fields.decode().split()
            path=name.decode()
            org_patch._path(path)
            if mode not in ("100644","100755") or action not in ("A","M"):
                raise eng.Refused("Only ordinary text changes can enter a draft.")
            data=git("cat-file","blob",oid)
            if len(data)>org_patch._MAX_FILE:
                raise eng.Refused("File exceeds the patch limit.")
            files.append(dict(path=path,mode=mode,sha=oid,data=data))
        return dict(commit=commit,base_tree=base_tree,files=files)


def _valid(db,swarm,now,task):
    if org_runtime.api_authorized(db,swarm) and not swarm.org_shutdown.is_set():
        return _verified(db,now,task)


def _verified(db,now,task):
    row=db.execute("""SELECT j.* FROM org_coding j JOIN org_cloud_jobs h ON h.job_id=j.id
                      AND h.repo=j.repo AND h.base=j.base AND h.registration=j.registration
                      WHERE j.id=? AND j.target=j.base""",(task["job"],)).fetchone()
    if (not row or row["status"] not in ("ready","accepted") or row["head"]!=task["head"]
            or _binding(row)!=task["binding"] or row["patch"]!=task["patch"]
            or row["submit_pr"] or row["pr_url"] or row["epoch"]!=org_store.settings(db)["epoch"]
            or not org_coding.applicable(db,row) or org_coding._latest(db,row["case_id"])["id"]!=row["id"]):
        return
    repo=db.execute("SELECT * FROM org_repositories WHERE name=? AND path='cloud'",(row["repo"],)).fetchone()
    proof=eng._latest(db,row["case_id"])
    if (not repo or not cloud_source.allowed(repo) or not proof or proof["repo_digest"]!=repo["identity"]
            or not row["patch"] or proof["patch_sha256"]!=sha256(row["patch"].encode()).hexdigest()
            or not org_coding.verified_delivery(db,row["case_id"],now,job_id=row["id"])):
        return
    try:
        if cloud_github.fingerprint(row["repo"])!=task["scope"]:
            return
    except eng.Refused:
        return
    return dict(repo)


def _claim(service,now):
    swarm=service.swarm
    with database(swarm.db_path,write=True) as db:
        if not org_runtime.api_authorized(db,swarm) or swarm.org_shutdown.is_set():
            return
        row=db.execute(f"""SELECT d.*,j.repo,j.branch,j.base,j.patch,j.revision,j.engineer_id,j.lead,
                     j.case_id FROM org_drafts d JOIN org_coding j ON j.id=d.job
                     WHERE d.state IN {_OPEN} AND d.due<=? ORDER BY d.due,d.job LIMIT 1""",(now,)).fetchone()
        if not row:
            return
        task=dict(row)
        repo=_valid(db,swarm,now,task)
        grants=_grants()
        initial=row["state"]=="queued"
        pending=row["state"] in ("dispatch","unknown")
        revision=cloud_revision.installed(db) and db.execute("""SELECT original,token
            FROM org_draft_revisions JOIN org_drafts ON job=original WHERE child=?""",(row["job"],)).fetchone()
        if revision:
            if initial and revision["token"]:
                # Let the in-flight original poll commit its new evidence (or recover its lease) first.
                db.execute("UPDATE org_drafts SET due=? WHERE job=?",(now+5,task["job"]))
                return
            task["parked"]=not initial
            if repo and not cloud_revision.permitted(db,now,task):
                repo=None
        elif initial and row["number"]:
            repo=None  # An existing draft can never fall through to new-branch creation.
        elif repo and not _permitted(db,now,task):
            repo=None
        elif repo and cloud_revision.installed(db):
            task["collect_runs"]=bool(db.execute(
                "SELECT 1 FROM org_draft_revisions WHERE original=?",(row["job"],)).fetchone())
        if repo and initial and unresolved_case(db,row["repo"],row["base"],case_id=row["case_id"]):
            # A duplicate case may already be queued by a previous release.
            repo=None
        if repo and initial:
            key=_request_id(row)
            target=task["advance"]["target"] if revision else row["repo"]
            task["claim"]=grants.claim(db,now,row["engineer_id"],"draft_pr",target,key,
                                       evidence=row["head"],grant_id=row["grant_id"])
            if task["claim"] is None:
                repo=None
            elif revision:
                # Keep the first observed failure as historical evidence. Only the child polls this PR now.
                db.execute("UPDATE org_drafts SET state='prior' WHERE job=?",(revision["original"],))
                task["parked"]=True
        if not repo:
            if row["state"]=="dispatch":
                grants.finish(db,now,row["claim"],"unknown")
            db.execute("UPDATE org_drafts SET state=?,updated=?,token='',raw='',due=0 WHERE job=?",
                       ("unresolved" if pending else "held",now,row["job"]))
            return
        task["token"]=uuid.uuid4().hex
        task["source"]=repo
        db.execute("""UPDATE org_drafts SET state=?,claim=?,token=?,due=? WHERE job=?""",
                   ("dispatch" if initial else row["state"],task["claim"],task["token"],now+_LEASE,row["job"]))
        return task


def _save(service,task,now,report,sent):
    with database(service.swarm.db_path,write=True) as db:
        row=db.execute("SELECT * FROM org_drafts WHERE job=? AND token=?",(task["job"],task["token"])).fetchone()
        if not row:
            return
        pending=row["state"] in ("dispatch","unknown")
        if report and "advance" in task and (row["due"]<=now or not _valid(db,service.swarm,now,task)
                or not _permitted(db,now,task)):
            report=None
        previous=json.loads(row["report"])
        verified=False
        if report:
            report=dict(report)
            verified=report.pop("_failed_base",None)==task["base"]
            number=report["number"]
            state=report["status"]
            if pending:
                _grants().finish(db,now,row["claim"],"succeeded",receipt=f"pull-{number}")
            delay=3600 if state=="merged" else 300
        else:
            number=row["number"]
            state=row["state"]
            if pending:
                state="held" if task["state"]=="queued" and not sent else "unknown"
                if row["state"]=="dispatch":
                    _grants().finish(db,now,row["claim"],"failed" if state=="held" else "unknown")
            if row["tries"]>=11:
                state="unresolved"
            if state=="held" and "advance" in task:
                db.execute("UPDATE org_drafts SET state='draft',due=? WHERE job=? AND state='prior'",
                           (now,task["advance"]["original"]))
            delay=min(3600,60*2**min(row["tries"],6))
        changed=report!=previous if report else row["state"]!=state
        db.execute("""UPDATE org_drafts SET state=?,token='',raw='',number=?,tries=?,due=?,
                     updated=?,report=? WHERE job=?""",
                   (state,number,0 if report else row["tries"]+1,now+delay,
                    now if changed or row["tries"] or not report else row["updated"],
                    compact(report) if report else row["report"],row["job"]))
        from . import org_ci_followup
        followup=org_ci_followup.observe(db,task,now,verified and not pending and row["due"]>now
                                        and not service.swarm.org_shutdown.is_set()
                                        and org_runtime.api_authorized(db,service.swarm))
        if followup and task.get("collect_runs"):
            db.execute("UPDATE org_draft_revisions SET runs=? WHERE original=? AND runs=''",
                       (compact(report.get("check_runs",{})),task["job"]))
        if changed:
            body=f"Engineering case #{task['case_id']} · tested {task['head']}"
            if not report:
                detail="Draft delivery needs review. Check the provider. Studio will not repost."
            elif report.get("ci_note"):
                detail=f"Pull request #{number} · CI {report['ci']}. "+report["ci_note"]
            elif report["ci"]=="failed":
                detail=f"Draft #{number} has failing checks. Review the tested head and propose a revision."
                if "advance" in task:
                    detail=f"Draft #{number} still has failing checks. Review it manually. No further update is authorized."
                elif followup:
                    detail=(f"Draft #{number} has failing checks. Only the assigned engineer can propose "
                            "a private revision using failed_draft. The lead reviews it independently.")
            else:
                detail=f"Pull request #{number} · {state} · CI {report['ci']}."
                if report.get("tag"):
                    detail+=" Included in "+report["tag"]+"."
            attention=not report or report["ci"]=="failed"
            db.execute("""UPDATE org_events SET unread=0 WHERE kind='case' AND member_id='studio'
                AND unread=1 AND title=? AND peer_id IN (?,?)""",(body,task["lead"],task["engineer_id"]))
            org_store.event(db,now,"studio","case",body,detail,peer=task["lead"],notify=True,attention=attention)
            if (attention or previous.get("ci")=="failed") and task["lead"]!=task["engineer_id"]:
                org_store.event(db,now,"studio","case",body,detail,peer=task["engineer_id"],notify=True)


def tick(service,clock=time.time):
    """A task gets one publication lease. Expired leases can only inspect the same branch."""
    client=getattr(service,"org_pull",None)
    if client is None:
        return False
    path=service.swarm.db_path
    with database(path) as db:
        if not pending(db,int(clock())):
            return False
    task=_claim(service,int(clock()))
    if not task:
        return False
    sent=False
    def guard(write):
        nonlocal sent
        now=int(clock())
        with database(path) as db:
            owned=db.execute("SELECT 1 FROM org_drafts WHERE job=? AND token=? AND due>?",
                             (task["job"],task["token"],now)).fetchone()
            if not owned or not _valid(db,service.swarm,now,task) or not _permitted(db,now,task):
                raise eng.Refused("The original approval is no longer current.")
            if write:
                if task["state"]!="queued" or not _grants().current(db,now,task["claim"]):
                    raise eng.Refused("The GitHub permission is no longer current.")
                sent=True
    report=None
    try:
        guard(False)
        if "advance" in task:
            if task["state"]=="queued":
                client.revise(task,_objects(task["source"],task),guard)
            report=client.check_revision(task,guard)
        elif task["state"]=="queued":
            objects=_objects(task["source"],task)
            number=client.publish(task,objects,guard)
            report=dict(number=number,status="draft",head=task["head"],ci="pending",failed=[])
        else:
            report=client.observe(task,guard)
    except Exception:
        # Never persist remote errors, client internals, checkout contents or tokens.
        pass
    _save(service,task,int(clock()),report,sent)
    return True


def read(db,job,*,now=None):
    if not installed(db):
        return
    row=db.execute("SELECT * FROM org_drafts WHERE job=? AND head=?",(job["id"],job["head"])).fetchone()
    if not row or row["state"]=="waiting":
        return
    unconfirmed=bool(row["tries"]) or row["state"] in ("held","unresolved","unknown")
    report={} if unconfirmed else json.loads(row["report"])
    report.update(state=row["state"],updated=row["updated"],prior=row["prior"],unconfirmed=unconfirmed)
    if row["number"]:
        report["url"]=f"https://github.com/{job['repo']}/pull/{row['number']}"
    from . import org_ci_followup
    if followup:=org_ci_followup.receipt(db,job["id"],int(time.time()) if now is None else now):
        report["followup"]=followup
    return report


def annotate(db,receipt):
    """Overlay status codes only. The original five-check receipt never changes."""
    if not receipt["current"] or any(receipt[k]!="passed" for k in eng._LOCAL):
        return
    row=db.execute("""SELECT j.*,d.number,d.state,d.binding,d.report,d.updated
        FROM org_drafts d JOIN org_coding j ON d.job=j.id AND d.head=j.head
        WHERE j.case_id=? AND j.receipt_id=? AND j.head=? AND j.base=?
          AND j.status IN ('ready','accepted') AND d.number>0 AND d.tries=0
          AND d.state IN ('draft','open','merged','closed')
          AND NOT EXISTS(SELECT 1 FROM org_coding newer WHERE newer.case_id=j.case_id AND newer.id>j.id)""",
        (receipt["case_id"],receipt["id"],receipt["head"],receipt["base"])).fetchone()
    if not row or row["binding"]!=_binding(row) or not org_coding.applicable(db,row):
        return
    data=json.loads(row["report"])
    if (data["number"],data["status"],data["head"])!=(row["number"],row["state"],row["head"]):
        return
    facts=dict(draft_pr="closed" if row["state"]=="merged" else row["state"],ci=data["ci"])
    if row["state"]=="merged" and eng._SHA.fullmatch(data.get("merge","")):
        facts["merge"]="merged"
        if data.get("tag") and eng._SHA.fullmatch(data.get("release","")):
            facts["release"]="included"
            if data.get("deployment"):
                facts["deployment"]="deployed"
    for key,value in facts.items():
        if value in eng._FACTS[key]:
            receipt[key]=value
            receipt["observed_at"][key]=row["updated"]
