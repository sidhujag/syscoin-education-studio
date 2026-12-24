"""Owner-only hosted assignments. No browser-supplied checkout or runner."""

from hashlib import sha256
import json
import time

from . import cloud_source, org_coding, org_engineering, org_store, organization
from .org_store import Conflict


_PAGE = 12
_CANCEL = ("queued", "working", "testing")
_REASSIGN = ("failed", "cancelled", "revision_requested", "stale")


def _repositories(db):
    return [dict(name=r["name"], base=r["base"], registration=r["registration"])
            for r in db.execute("SELECT * FROM org_repositories ORDER BY name")
            if cloud_source.allowed(r)]


def _state(service, db):
    return dict(ready=False,reason="Historical hosted assignments. New work belongs to independent agents.",
                repositories=_repositories(db))

def _rows(db, job=None, before=None):
    # A mutable registry cannot prove whether a historical job was hosted.
    # Use only the marker written with the original approval.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_cloud_jobs'").fetchone():
        return []
    return db.execute("""SELECT j.*, h.sandbox_starts, c.title, m.name AS engineer, proof.patch_sha256,
          c.revision AS case_revision,proof.repo_digest,
          EXISTS(SELECT 1 FROM org_improve_jobs a WHERE a.case_id=j.case_id) AS improvement,
          NOT EXISTS(SELECT 1 FROM org_coding n WHERE n.case_id=j.case_id AND n.id>j.id) AS latest
        FROM org_coding j JOIN org_cases c ON c.id=j.case_id
        JOIN org_members m ON m.id=j.engineer_id
        JOIN org_cloud_jobs h ON h.job_id=j.id AND h.registration=j.registration AND h.repo=j.repo AND h.base=j.base
        LEFT JOIN org_repositories r ON r.name=j.repo AND r.registration=j.registration AND r.base=j.base
        LEFT JOIN org_engineering_receipts proof ON proof.id=j.receipt_id
          AND (proof.repo_digest=r.identity OR r.identity IS NULL)
          AND proof.case_id=j.case_id AND proof.base=j.base AND proof.head=j.head
        WHERE j.target=j.base
          AND j.submit_pr=0 AND j.pr_url='' AND j.marketing_requested=0 AND j.marketing_project IS NULL
          AND (:job IS NULL OR j.id=:job) AND (:before IS NULL OR j.id<:before)
        ORDER BY j.id DESC LIMIT :limit""", dict(job=job, before=before, limit=_PAGE + 1)).fetchall()


def _pin(row):
    return dict(name=row["repo"], base=row["base"], registration=row["registration"])


def _drafts(row):
    """Show only screened, local copy on the private tested-head detail."""
    from . import org_coder
    try:
        drafts=json.loads(row["drafts"])
        if (isinstance(drafts,list) and 0<len(drafts)<=12 and not org_coder._private(row["drafts"])
                and all(isinstance(item,dict) and set(item)=={"channel","text"}
                        and isinstance(item["channel"],str) and 0<len(item["channel"])<=80
                        and isinstance(item["text"],str) and 0<len(item["text"])<=12000 for item in drafts)):
            return dict(drafts=drafts)
    except (ValueError,TypeError,RecursionError):
        pass
    return {}


def _job(db, row, repositories, *, detail=False):
    from . import cloud_snapshot,org_improve
    latest = bool(row["latest"])
    status = row["status"]
    cancellable = False
    historical=_pin(row) not in repositories
    automatic=bool(row["improvement"] and row["repo"]==cloud_snapshot.REPO)
    if historical and not automatic:
        # An outstanding assignment must remain cancellable during a pin
        # change. Only the status and opaque IDs survive in the response.
        return dict(id=row["id"], case_id=row["case_id"], revision=row["revision"], status=status,
                    updated_at=row["updated_at"], historical=True, current=False, cancellable=cancellable,
                    reviewable=False, reassignable=False, title="Repository registration changed",
                    detail="Restore the original approved commit in CLOUD_REPOSITORIES and restart the worker to see this job.",
                    repo="", base="", registration="", head="", engineer="", calls=row["calls"],
                    sandbox_starts=row["sandbox_starts"])
    valid = latest and not historical and org_coding.applicable(db, row)
    item = {k: row[k] for k in ("id", "case_id", "revision", "repo", "base", "registration", "sandbox_starts",
                                "head", "status", "detail", "title", "calls", "updated_at", "engineer")}
    item.update(current=valid and status != "stale", cancellable=cancellable,
                reviewable=False, reassignable=False)
    if automatic:
        last=org_improve._latest(db,row["case_id"])
        item.update(historical=historical,closed=bool(last["closed"]),
            dismissible=bool(latest and not last["closed"] and (last["closeable"] or
                org_improve._dismissible(db,row,max(int(time.time()),row["updated_at"])))))
    # Recheck the bytes shown to the owner against the receipt for this exact
    # repository and commit. A failed run may have test evidence but no patch.
    tested = bool(row["patch"]) and sha256(row["patch"].encode()).hexdigest() == row["patch_sha256"]
    receipt = None
    if historical and automatic:
        tested=bool(tested and row["repo_digest"] and
            sha256(f'{row["repo_digest"]}:{row["base"]}'.encode()).hexdigest()[:32]==row["registration"]
            and org_coding.verified_delivery(db,row["case_id"],max(int(time.time()),row["updated_at"]),
                                             job_id=row["id"]))
        if tested:
            receipt=dict(id=row["receipt_id"],phase="tested",base=row["base"],head=row["head"],
                        patch_sha256=row["patch_sha256"],current=False,
                        **{name:"passed" for name in org_engineering._LOCAL})
    if valid and row["receipt_id"] and (tested or status == "failed"):
        summary = org_engineering.summary(db, row["case_id"])
        # A new job inherits the previous receipt ID until it records its own.
        inherited = db.execute("""SELECT 1 FROM org_coding WHERE case_id=? AND id<?
                                  AND receipt_id=?""", (row["case_id"], row["id"], row["receipt_id"])).fetchone()
        if (summary and not inherited and summary["current"] and summary["id"] == row["receipt_id"]
                and summary["phase"] == "tested" and summary["base"] == row["base"]):
            receipt = {k: summary[k] for k in ("id", "phase", "head", "base", "patch_sha256",
                                               "current", "patch_review", *org_engineering._LOCAL)}

    if item.get("closed"):
        item.update(current=False,detail="Closed without approving a change.",reassignable=False)
    elif historical:
        item.update(detail="Previous Studio deployment. This work is for reference only.")
    elif status == "ready":
        item.update(current=False, detail="Historical tested work; no hosted execution or review is available.")
    if detail:
        from . import cloud_pull
        if tested and (pull:=cloud_pull.read(db,row)):
            item["pull"]=pull
        if automatic or row["repo"]==cloud_snapshot.REPO and db.execute(
            "SELECT 1 FROM org_repositories WHERE registration=? AND path='deployment'",
            (row["registration"],)).fetchone():
            item["scope"]="Regression and six core Python suites. Browser, database and live checks are separate."
        elif runner:=db.execute("SELECT runner FROM org_repositories WHERE registration=? AND runner!=''",
                                (row["registration"],)).fetchone():
            from . import cloud_profiles
            item["native"]=cloud_profiles.scope(cloud_profiles.decode(runner[0]))
        note = db.execute("SELECT note FROM org_code_reviews WHERE job_id=?", (row["id"],)).fetchone()
        item.update(description=row["description"], summary=row["summary"],
                    patch=row["patch"] if tested else "", review_note=note[0] if note else "",
                    receipt=receipt)
        if tested and receipt:
            item.update(_drafts(row))
    return item


def read(service, data=None):
    """Page by immutable assignment IDs. Load the full patch only on explicit inspection."""
    query = {} if data is None else data
    if set(query) not in (set(), {"job"}, {"before"}):
        raise ValueError("Choose one job or one page.")
    job = organization._cursor(query, "job")
    before = organization._cursor(query, "before")
    with org_store.database(service.swarm.db_path) as db:
        state = _state(service, db)
        rows = _rows(db, job, before)
        if job is not None and not rows:
            raise Conflict("This assignment is no longer available.")
        jobs = [_job(db, row, state["repositories"], detail=job is not None) for row in rows[:_PAGE]]
        return dict(state, jobs=jobs, before=jobs[-1]["id"] if len(rows) > _PAGE else None)
