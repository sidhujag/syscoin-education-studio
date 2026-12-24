"""Historical Studio improvement receipts and anonymous voice outcomes."""

from datetime import datetime, timezone
import re
import uuid

from . import org_cases, org_coding, org_meet_memory, org_store as store, org_voice_outcomes as voice, org_weekly


REPO = "sidhujag/syscoin-education-studio"
SCHEMA = voice.SCHEMA + """
CREATE INDEX IF NOT EXISTS org_improve_failures ON org_turns(finished_at)
 WHERE status='failed' AND charged=1;
CREATE TABLE IF NOT EXISTS org_improve_grant(
 id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, enabled INTEGER NOT NULL,
 registration TEXT NOT NULL, base TEXT NOT NULL, submit_pr INTEGER NOT NULL, updated_at INTEGER NOT NULL,
 continuous INTEGER NOT NULL DEFAULT 0, reconsider INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS org_improve_jobs(
 job_id INTEGER PRIMARY KEY REFERENCES org_coding(id),
 case_id INTEGER UNIQUE NOT NULL REFERENCES org_cases(id),
 grant_revision INTEGER NOT NULL, issue TEXT NOT NULL UNIQUE, created_at INTEGER NOT NULL,
 signal TEXT NOT NULL DEFAULT ''
);
"""
def upgrade(db):
    for table, name, decl in (("org_improve_grant", "continuous", "INTEGER NOT NULL DEFAULT 0"),
                              ("org_improve_grant", "reconsider", "INTEGER NOT NULL DEFAULT 0"),
                              ("org_improve_jobs", "signal", "TEXT NOT NULL DEFAULT ''")):
        if name not in {row[1] for row in db.execute(f"PRAGMA table_info({table})")}:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def voice_outcome(db, now, outcome, seconds=None, *, feedback=""):
    """Record one terminal input, including any tentative feedback, without storing its content."""
    voice.record(db, now, outcome, seconds, feedback=feedback)


def voice_signals(db, now):
    """Anonymous counts only. Safe to call before a Studio checkout is registered."""
    return voice.summarize(db, now)[0]


def _installed(db):
    return org_coding.installed(db) and bool(db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_improve_grant'").fetchone())


def _latest(db, case):
    return db.execute("""SELECT j.id,j.status,j.engineer_id,j.updated_at,c.revision,
        (c.status!='answered' AND c.decision='' AND j.repo=? AND j.status IN ('failed','cancelled','stale')
         AND j.lease='' AND j.head='' AND j.pr_url=''
         AND NOT EXISTS (SELECT 1 FROM org_case_threads WHERE case_id=c.id)) AS closeable,
        EXISTS (SELECT 1 FROM org_case_history WHERE case_id=c.id AND revision=c.revision
                AND operation='close_improvement') AS closed
        FROM org_improve_jobs a JOIN org_cases c ON c.id=a.case_id JOIN org_coding j ON j.case_id=c.id
        WHERE a.case_id=? ORDER BY j.id DESC LIMIT 1""", (REPO,case)).fetchone()


def _dismissible(db, job, now):
    # A verified delivery can outlive the registered base. The owner may
    # archive that stale review without accepting it or touching GitHub.
    return bool(job and job["repo"] == REPO and job["status"] in ("opened","ready")
                and not job["lease"] and not org_coding.applicable(db,job)
                and db.execute("""SELECT 1 FROM org_cases c WHERE id=? AND c.status!='answered'
                     AND c.decision='' AND NOT EXISTS (SELECT 1 FROM org_case_threads t WHERE t.case_id=c.id)""",
                               (job["case_id"],)).fetchone()
                and org_coding.verified_delivery(db,job["case_id"],now,job_id=job["id"]))


def _outcome(db, case):
    job = _latest(db,case)
    if not job:
        return None
    result = dict(id=job["id"], case_id=case, case_revision=job["revision"], closeable=bool(job["closeable"]),
                  current=False, status="stale", head="", checks={}, owner_review="")
    if job["closed"]:
        result.update(status=job["status"],owner_review="closed")
        return result
    # Includes retries and owner revisions. Never present checks inherited from an earlier head.
    items = org_cases.coding_cases(db, "coordinator", f"case #{case}")
    if items:
        result.update({k:items[0][k] for k in result if k in items[0]})
    # Changing the checkout invalidates applicability, not the decision made
    # on an earlier head. Never carry its test results onto the new base.
    if not result["current"] and job["status"]=="accepted":
        accepted = db.execute("""SELECT j.head FROM org_coding j JOIN org_code_reviews r
            ON r.job_id=j.id AND r.head=j.head WHERE j.id=? AND r.decision='accept'""",(job["id"],)).fetchone()
        if accepted:
            result.update(status="accepted",head=accepted[0],owner_review="approved",checks={})
    return result
