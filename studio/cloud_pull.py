"""Bound historical draft-delivery evidence; no central publication or polling."""
from datetime import datetime, timezone
from hashlib import sha1, sha256
import json
import re
import time

from . import cloud_github, cloud_snapshot, cloud_source, org_coding, org_engineering as eng, org_patch
from . import cloud_revision, org_store
from .org_store import compact

_REFERENCE=re.compile(r"tree ([0-9a-f]{40})\nparent ([0-9a-f]{40})\n"
                      r"author Studio Engineering <studio@example.invalid> ([0-9]{1,12}) [+]0000\n"
                      r"committer Studio Engineering <studio@example.invalid> ([0-9]{1,12}) [+]0000\n\n"
                      r"([^\n]{1,200})\n")


def _grants():
    from . import org_grants
    return org_grants


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_drafts'").fetchone())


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
