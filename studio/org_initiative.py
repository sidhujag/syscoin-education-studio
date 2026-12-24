"""Retained private engineering proposal records and exact original permission checks.

No central proposal creation, publication, provider call or Sandbox admission.
"""
from hashlib import sha256
from . import org_ci_followup, org_coding, org_grants
from . import org_store as store


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_patch_scopes'").fetchone()


def _key(*parts):
    return sha256(store.compact(parts).encode()).hexdigest()


def targets(db, now):
    return ()


def annotate(db, grants, now):
    if not installed(db):
        return
    by_id = {g["id"]:g for g in grants}
    for row in db.execute("""SELECT s.*,(SELECT count(*) FROM org_patch_proposals p
                             WHERE p.grant_id=s.grant_id) AS used FROM org_patch_scopes s"""):
        item = by_id[row["grant_id"]]
        item["initiative"] = {k:row[k] for k in ("repo","base","category","goal","proposals","attempts","terms","used")}
        latest,hold = _queue(db,row["grant_id"],now)
        if latest:
            eligible = item["available"] and item["status"]=="active" and not row["retired"]
            item["initiative"]["pending"] = bool(eligible and _pending(latest,hold))
            status = (f"Case #{latest['case_id']} · {latest['status']}" if latest["case_id"]
                      else "declined" if latest["decision"]=="decline"
                      else "permission unavailable" if not eligible
                      else hold or "awaiting review")
            lineage = f"Proposal #{latest['id']}"
            if "predecessor" in latest.keys() and latest["predecessor"]:
                lineage += f" revises #{latest['predecessor']}"
            item["initiative"]["latest"] = " · ".join(filter(None,(lineage,
                latest["issue"],latest["actor"]+" → "+latest["reviewer"],status,latest["reason"])))
        if row["retired"]:
            item["available"] = False


def retire(db, changed):
    if installed(db):
        db.executemany("UPDATE org_patch_scopes SET retired=1 WHERE repo=?",[(name,) for name in changed])


def private_case(db, case):
    return installed(db) and db.execute("SELECT reviewer FROM org_patch_proposals WHERE case_id=?",(case,)).fetchone()


def _pending(row,hold):
    return row["status"] in (*org_coding.ACTIVE,"ready","uncertain","revision_requested") or (
        not row["decision"] and not hold)


def _queue(db,key,now):
    """Pick the same actionable item for the worker, Learning and @access.

    A temporarily stale CI review can become current after another proposal.
    Keep its place behind a newer open review or job. Held submissions still
    count against the original limit, but cannot strand the remaining slots.
    """
    latest = None
    for row in db.execute("""SELECT p.*,j.status,s.retired,s.epoch,g.target,t.status AS submitted
            FROM org_patch_proposals p JOIN org_patch_scopes s USING(grant_id)
            JOIN org_grants g ON g.id=p.grant_id JOIN org_turns t ON t.id=p.proposed
            LEFT JOIN org_coding j ON j.id=(SELECT max(id) FROM org_coding WHERE case_id=p.case_id)
            WHERE p.grant_id=? ORDER BY p.id DESC""",(key,)):
        hold = ""
        if not row["decision"]:
            if not _permitted(db,now,row,row["actor"]):
                hold = "author no longer eligible"
            elif row["submitted"]!="completed":
                hold = "submission incomplete"
            elif failure:=org_ci_followup.linked(db,row["id"]):
                hold = org_ci_followup.review_hold(db,failure,now)
        if _pending(row,hold):
            return row,hold
        if latest is None:
            latest = row,hold
    return latest or (None,"")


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
        WHERE p.job=?""",(job["id"],)).fetchone()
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
