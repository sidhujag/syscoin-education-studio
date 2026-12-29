"""Retained private engineering proposal records and exact original permission checks.

No central proposal creation, publication, provider call or Sandbox admission.
"""
from hashlib import sha256
from . import org_ci_followup, org_grants
from . import org_store as store


def installed(db):
    return db.table_exists("org_patch_scopes")


def _key(*parts):
    return sha256(store.compact(parts).encode()).hexdigest()


def targets(db, now):
    return ()


def retire(db, changed):
    if installed(db):
        db.executemany("UPDATE org_patch_scopes SET retired=1 WHERE repo=?",[(name,) for name in changed])


def private_case(db, case):
    return installed(db) and db.execute("SELECT reviewer FROM org_patch_proposals WHERE case_id=%s",(case,)).fetchone()


def _permitted(db, now, scope, actor):
    current = org_grants.find(db,now,actor,"draft_pr",scope["target"])
    return (not scope["retired"] and current and current["id"]==scope["grant_id"]
            and current["revision"]==1 and scope["epoch"]==store.settings(db)["epoch"])


def attempts(db, now, job, *, check_source=True):
    """Recheck the original permission at every provider and Sandbox boundary."""
    if not installed(db):
        return 2
    row = db.execute("""SELECT s.*,p.actor,p.reviewer,p.id AS proposal,g.target FROM org_patch_proposals p
        JOIN org_patch_scopes s USING(grant_id) JOIN org_grants g ON g.id=s.grant_id
        WHERE p.job=%s""",(job["id"],)).fetchone()
    if not row:
        return 2  # separately commissioned owner job, including an explicit revision
    if (not _permitted(db,now,row,row["actor"]) or job["engineer_id"]==row["reviewer"]
            or any(row[k]!=job[k] for k in ("epoch","repo","base","registration"))
            or not org_ci_followup.current(db,row["proposal"],now)
            or (check_source and not any(t["target"]==row["target"] for t,_ in targets(db,now)))):
        return 0
    return row["attempts"]


def offer(db, who, context, schema, now):
    return ""  # No new central engineering work.


def authorize(db, now, ident, author, data):
    raise store.Conflict("This central engineering executor is retired.")
