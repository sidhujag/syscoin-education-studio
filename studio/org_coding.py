"""Owner-approved checkouts and revision-bound engineering assignments.

The web client can select an owner-approved commit. It cannot
supply paths, commands, credentials, Git remotes or a proposed patch.
"""
from hashlib import sha256
import json
import re
import uuid

from . import org_engineering as eng, org_store as store
from .org_store import Conflict, compact


MAX_CALLS = 5
ACTIVE = ("queued", "working", "testing", "submitting")
SCHEMA = """
CREATE TABLE IF NOT EXISTS org_repositories(
 name TEXT PRIMARY KEY, path TEXT NOT NULL, identity TEXT NOT NULL,
 base TEXT NOT NULL, target TEXT NOT NULL, can_submit INTEGER NOT NULL, registration TEXT NOT NULL, runner TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS org_coding(
 id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES org_cases(id),
 revision INTEGER NOT NULL, lead TEXT NOT NULL, engineer_id TEXT NOT NULL REFERENCES org_members(id),
 epoch INTEGER NOT NULL, repo TEXT NOT NULL, registration TEXT NOT NULL,
 base TEXT NOT NULL, target TEXT NOT NULL, branch TEXT NOT NULL UNIQUE,
 description TEXT NOT NULL, submit_pr INTEGER NOT NULL, request_id TEXT NOT NULL,
 status TEXT NOT NULL, detail TEXT NOT NULL, updated_at INTEGER NOT NULL,
 calls INTEGER NOT NULL DEFAULT 0, receipt_id INTEGER, head TEXT NOT NULL DEFAULT '',
 summary TEXT NOT NULL DEFAULT '', drafts TEXT NOT NULL DEFAULT '[]', patch TEXT NOT NULL DEFAULT '',
 pr_url TEXT NOT NULL DEFAULT '', lease TEXT NOT NULL DEFAULT '', deadline INTEGER NOT NULL DEFAULT 0,
 turn_id INTEGER REFERENCES org_turns(id), attempt INTEGER NOT NULL DEFAULT 0,
 marketing_requested INTEGER NOT NULL DEFAULT 0, marketing_project INTEGER REFERENCES org_projects(id),
 failure_event_id INTEGER REFERENCES org_events(id)
);
CREATE TABLE IF NOT EXISTS org_code_reviews(
 job_id INTEGER PRIMARY KEY REFERENCES org_coding(id), head TEXT NOT NULL,
 decision TEXT NOT NULL, note TEXT NOT NULL, at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS org_coding_cases ON org_coding(case_id,id DESC);
CREATE UNIQUE INDEX IF NOT EXISTS org_coding_active ON org_coding(case_id)
 WHERE status IN ('queued','working','testing','submitting');
CREATE INDEX IF NOT EXISTS org_coding_queue ON org_coding(status,id);
"""


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_coding'").fetchone())


def upgrade(db):
    columns = {r[1] for r in db.execute("PRAGMA table_info(org_coding)")}
    for name, definition in (("marketing_requested","INTEGER NOT NULL DEFAULT 0"),
                             ("marketing_project","INTEGER REFERENCES org_projects(id)"),
                             ("failure_event_id","INTEGER REFERENCES org_events(id)")):
        if name not in columns:
            db.execute(f"ALTER TABLE org_coding ADD COLUMN {name} {definition}")


def repositories(db):
    return [dict(r,can_submit=bool(r["can_submit"])) for r in db.execute(
        "SELECT name,base,target,can_submit,registration,CASE WHEN runner='' THEN 'python' ELSE 'native' END AS runner FROM org_repositories ORDER BY name")]


def _latest(db, case_id):
    return db.execute("SELECT * FROM org_coding WHERE case_id=? ORDER BY id DESC LIMIT 1",(case_id,)).fetchone()


def applicable(db, job):
    # The old centralized build executor is retired. Prior active jobs
    # are not an authority for fresh work. Historical terminal records
    # still pass the exact case/source/role checks below.
    if job["status"] in ACTIVE:
        return False
    return bool(db.execute("""SELECT 1 FROM org_cases c
        JOIN org_members m ON m.id=c.lead_id AND m.active
        JOIN org_members e ON e.id=:engineer_id AND e.active AND e.sector='engineering'
        JOIN org_repositories r ON r.name=:repo AND r.registration=:registration AND r.base=:base
        WHERE c.id=:case_id AND c.revision=:revision AND c.lead_id=:lead AND (c.status!='answered' OR :status='accepted')
        AND c.decision='' AND (NOT :submit_pr OR r.can_submit)
        AND (SELECT max(id) FROM org_engineering_receipts WHERE case_id=c.id) IS :receipt_id""",
        dict(job)).fetchone())


def _failed_checks(db,job):
    from . import cloud_pull
    pull=cloud_pull.read(db,job)
    if pull and not pull["unconfirmed"] and pull.get("head")==job["head"] and pull.get("ci")=="failed":
        return pull["failed"]
    return []


def previous(db,job):
    # A retry of a failed revision still needs the last reviewed proposal.
    # Never carry source into a new checkout or a reassigned case.
    prior = db.execute("""SELECT j.id,j.head,j.patch,j.drafts,r.note AS review_note,e.evidence
           FROM org_coding j JOIN org_code_reviews r ON j.id=r.job_id AND r.head=j.head
           JOIN org_engineering_receipts e ON e.id=j.receipt_id AND e.head=j.head
             AND e.case_id=j.case_id AND e.case_revision=j.revision
           WHERE j.case_id=? AND j.id<? AND j.status='revision_requested'
             AND j.revision=? AND j.lead=? AND j.registration=? AND r.decision='revise'
           ORDER BY j.id DESC LIMIT 1""",
           (job["case_id"], job["id"], job["revision"], job["lead"], job["registration"])).fetchone()
    if prior:
        reviewed=dict(prior,drafts=json.loads(prior["drafts"]))
        failed=json.loads(reviewed.pop("evidence")).get("revision_ci_failed")
        if failed is None:  # Older review receipts did not snapshot confirmed failures.
            failed=_failed_checks(db,dict(reviewed,repo=job["repo"]))
        if failed:
            reviewed["ci_failed"]=failed
        return reviewed


def view(db, case_id, *, private=False):
    if not installed(db):
        return None
    job = _latest(db,case_id)
    if not job:
        return None
    out = {k:job[k] for k in ("id","case_id","revision","status","detail","repo","base","head","branch",
                               "pr_url","calls","updated_at","target")}
    out.update(current=applicable(db,job) and job["status"]!="stale",
               engineer=store.member(db,job["engineer_id"],active=False)["name"])
    if private:
        project = job["marketing_project"]
        phase = db.execute("SELECT phase FROM org_briefs_workflow WHERE project_id=?", (project,)).fetchone() if project else None
        out.update(marketing_requested=bool(job["marketing_requested"]), marketing_project=project,
                   marketing_phase=phase[0] if phase else None)
        repo = db.execute("SELECT runner FROM org_repositories WHERE registration=?",(job["registration"],)).fetchone()
        review = db.execute("SELECT at,note FROM org_code_reviews WHERE job_id=?",(job["id"],)).fetchone()
        if not job["head"]:
            out["previous"] = previous(db,job)
        out.update(reviewed_at=review["at"] if review else None,review_note=review["note"] if review else "",
                   description=job["description"],
                   runner=("native" if repo[0] else "python") if repo else "",
                   summary=job["summary"], patch=job["patch"], drafts=json.loads(job["drafts"]),
                   submit_pr=bool(job["submit_pr"]), max_calls=MAX_CALLS,request_id=job["request_id"])
    return out


def unconfirmed(job):
    # An approved push can lose its acknowledgement even if the *next*
    # reconciliation request is cancelled before it runs.
    return bool(job["submit_pr"] and job["head"] and not job["pr_url"])


def expire(db, now, *, retired=None, only=None):
    if not installed(db):
        return
    ctl = store.settings(db)
    for job in db.execute("SELECT * FROM org_coding WHERE status IN ('queued','working','testing','submitting')").fetchall():
        if only is not None and job["id"]!=only:
            continue
        if retired is not None and retired not in (job["engineer_id"],job["lead"]):
            continue
        from . import org_initiative
        valid = (ctl["enabled"] and ctl["epoch"]==job["epoch"] and applicable(db,job)
                 and org_initiative.attempts(db,now,job,check_source=False))
        if valid and (job["status"]=="queued" or job["deadline"]>now):
            continue
        if unconfirmed(job):
            status, detail = "uncertain", "GitHub handoff interrupted. Verify this branch before retrying."
        elif valid:
            status, detail = "failed", "The engineer stopped responding. Review the attempt before starting again."
        else:
            status, detail = "stale", "Assignment, repository or organization changed. Review before restarting."
        # An outstanding push may still have a reply in flight. A retry cannot
        # claim its branch until that worker exits or its original lease lapses.
        db.execute("UPDATE org_coding SET status=?,detail=?,updated_at=?,lease=? WHERE id=?",
                   (status,detail,now,job["lease"] if status=="uncertain" else "",job["id"]))
def pr_proof(url,number,head):
    # Keep the historical org_pull receipt order independent of the transport.
    return sha256(compact(dict(url=url,number=number,head=head)).encode()).hexdigest()


def verified_delivery(db, case_id, now, *, job_id=None, after=0, since=0):
    # Verify a historical success against that job's own receipt. A later
    # checkout registration or case revision can change the current head.
    rows = db.execute("""SELECT r.*,j.status,j.submit_pr,j.pr_url,j.repo
        FROM org_coding j JOIN org_engineering_receipts r ON r.id=j.receipt_id
        WHERE j.case_id=? AND j.id>? AND (? IS NULL OR j.id=?) AND j.status IN ('ready','opened','accepted')
          AND r.case_id=j.case_id AND r.case_revision=j.revision AND r.lead_id=j.lead
          AND r.phase='tested' AND r.base=j.base AND r.head=j.head
          AND r.at BETWEEN ? AND j.updated_at AND j.updated_at<=?
        ORDER BY j.id""", (case_id,after,job_id,job_id,since,now))
    for row in rows:
        try:
            receipt = eng._receipt(row,eng._case(db,row["case_id"]),detail=True,latest=False)
            if not receipt:
                continue
            checks = receipt["recorded_evidence"]
            if not all(checks.get(k,{}).get("status")=="passed" for k in eng._LOCAL):
                continue
            evidence = json.loads(row["evidence"])
            if evidence.get("automated") is not True:
                continue
            if row["submit_pr"] or row["status"]=="opened":
                match = re.fullmatch(r"https://github\.com/"+re.escape(row["repo"])+r"/pull/([1-9][0-9]{0,17})",
                                     row["pr_url"], re.I)
                pr = checks.get("draft_pr",{})
                if (not match or not row["submit_pr"] or row["status"]=="ready" or pr.get("status")!="open"
                        or pr["record_sha256"]!=pr_proof(row["pr_url"],int(match[1]),row["head"])):
                    continue
            return True
        except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
            continue
    return False


def _recovered(db, failed, now):
    return verified_delivery(db, failed["case_id"], now, after=failed["job_id"], since=failed["created_at"])


def reconcile_failures(db, now, *, case_id=None):
    """Resolve only superseded coding failures in the caller's transaction."""
    if not installed(db) or not db.execute("""SELECT 1 FROM org_events
            WHERE attention=1 AND resolved_at IS NULL AND kind='case' AND title GLOB 'Case #* · failed'
            LIMIT 1""").fetchone():
        return 0
    # Legacy notices have no job link. Require an unambiguous one-to-one
    # match even if an owner already handled one same-second lookalike.
    matches = db.execute("""SELECT * FROM (
        SELECT e.id,e.created_at,e.resolved_at,j.id AS job_id,j.case_id,j.failure_event_id,
            count(*) OVER (PARTITION BY j.id) AS events,count(*) OVER (PARTITION BY e.id) AS jobs
        FROM org_events e JOIN org_coding j
          ON e.title='Case #'||j.case_id||' · failed' AND e.created_at=j.updated_at
         AND e.member_id=j.engineer_id AND e.peer_id=j.lead AND e.body=j.detail
        WHERE e.attention=1 AND e.kind='case'
          AND e.work_id IS NULL AND e.reply_to IS NULL AND e.sources='[]'
          AND j.status='failed' AND (j.failure_event_id IS NULL OR j.failure_event_id=e.id)
          AND (? IS NULL OR j.case_id=?)) WHERE resolved_at IS NULL""", (case_id,case_id)).fetchall()
    count = 0
    for row in matches:
        if row["failure_event_id"] is None and (row["events"]!=1 or row["jobs"]!=1):
            continue
        if _recovered(db,row,now):
            count += db.execute("UPDATE org_events SET resolved_at=? WHERE id=? AND resolved_at IS NULL",
                                (now,row["id"])).rowcount
    return count


def reschedule(db,previous,case):
    """Carry the existing test result across bookkeeping edits, never a change in scope."""
    metadata = {"updated_at","revision","due_at","call_budget","remaining_calls","evidence"}
    if not installed(db) or any(previous[k]!=case[k] for k in previous if k not in metadata):
        return
    job = _latest(db,case["id"])
    if (not job or job["revision"]!=previous["revision"] or job["status"] not in
            ("ready","opened","revision_requested","uncertain")):
        return
    check = dict(job,revision=case["revision"])
    if not applicable(db,check):
        return
    receipt = eng._latest(db,case["id"])
    if (not receipt or receipt["case_revision"]!=previous["revision"] or receipt["phase"]!="tested"
            or receipt["lead_id"]!=job["lead"] or receipt["base"]!=job["base"] or receipt["head"]!=job["head"]):
        return
    rid = db.execute("""INSERT INTO org_engineering_receipts
          (case_id,case_revision,lead_id,at,repo_digest,base,head,patch_sha256,plan_sha256,phase,evidence)
          SELECT case_id,?,lead_id,at,repo_digest,base,head,patch_sha256,plan_sha256,phase,evidence
          FROM org_engineering_receipts WHERE id=?""",(case["revision"],job["receipt_id"])).lastrowid
    db.execute("UPDATE org_coding SET revision=?,receipt_id=? WHERE id=?",(case["revision"],rid,job["id"]))


def report(db,now,job,status,detail,*,owner=False):
    """Keep the audit trail but deliver only the latest outcome of this job."""
    title = f"Engineering case #{job['case_id']} · job #{job['id']} · "
    db.execute("""UPDATE org_events SET unread=0 WHERE kind='case' AND unread=1
                  AND member_id IN (?, 'owner') AND peer_id=? AND substr(title,1,?)=?""",
               (job["engineer_id"],job["lead"],len(title),title))
    store.event(db,now,"owner" if owner else job["engineer_id"],"case",
                title+status,detail,peer=job["lead"],notify=True)
    if status in ("ready","opened","accepted"):
        reconcile_failures(db,now,case_id=job["case_id"])
