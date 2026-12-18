"""One private revision offer per confirmed failed draft. No publication path."""
import json

from . import cloud_github, cloud_pull, org_grants, org_store as store


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_ci_followups'").fetchone()


def arm(db,job,now):
    """Pair the two independent grants only at original assignment time."""
    from . import org_initiative
    if not org_initiative.installed(db):
        return
    for target,key in org_initiative.targets(db,now):
        if target["initiative"]["registration"]!=job["registration"]:
            continue
        row=org_grants.find(db,now,job["engineer_id"],"draft_pr",key)
        if not row or not db.execute("""SELECT 1 FROM org_patch_scopes WHERE grant_id=? AND repo=?
                AND base=? AND registration=? AND epoch=? AND retired=0""",
                (row["id"],job["repo"],job["base"],job["registration"],job["epoch"])).fetchone():
            return
        db.execute("""CREATE TABLE IF NOT EXISTS org_ci_followups(
            job INTEGER PRIMARY KEY REFERENCES org_drafts(job),
            authority INTEGER NOT NULL REFERENCES org_patch_scopes(grant_id),
            proof TEXT NOT NULL DEFAULT '', checked INTEGER NOT NULL DEFAULT 0,
            proposal INTEGER UNIQUE REFERENCES org_patch_proposals(id))""")
        db.execute("INSERT INTO org_ci_followups(job,authority) VALUES(?,?)",(job["id"],row["id"]))
        return


def _proof(db,job,now,*,parked=False):
    """Use only a settled publication and its own current, locally tested bytes."""
    row=db.execute("""SELECT d.*,j.repo,j.engineer_id,j.patch,j.base,c.evidence,c.receipt,
        s.grant_id AS authority,g.target
        FROM org_drafts d JOIN org_coding j ON j.id=d.job
        JOIN org_ci_followups f ON f.job=d.job JOIN org_patch_scopes s ON s.grant_id=f.authority
          AND s.epoch=j.epoch AND s.repo=j.repo AND s.registration=j.registration AND s.base=j.base AND s.retired=0
        JOIN org_grants g ON g.id=s.grant_id
        JOIN org_grant_claims c ON c.id=d.claim AND c.grant_id=d.grant_id AND c.revision=d.grant_revision
          AND c.action='draft_pr' AND c.actor=j.engineer_id AND c.target=j.repo AND c.outcome='succeeded'
        WHERE d.job=? AND d.state=? AND d.tries=0 AND d.number>0""",(job,"prior" if parked else "draft")).fetchone()
    if not row or not cloud_github.factory():
        return
    authority=org_grants.find(db,now,row["engineer_id"],"draft_pr",row["target"])
    report=json.loads(row["report"])
    if (report.get("ci")!="failed" or not report.get("failed") or report.get("status")!="draft"
            or report.get("head")!=row["head"] or report.get("number")!=row["number"]
            or row["evidence"]!=org_grants._digest(row["head"])
            or row["receipt"]!=org_grants._digest(f"pull-{row['number']}")
            or not authority or authority["id"]!=row["authority"] or authority["revision"]!=1
            or not cloud_pull._permitted(db,now,row) or not cloud_pull._verified(db,now,row)):
        return
    return dict(job=job,pull=row["number"],head=row["head"],failed=sorted(report["failed"]))


def observe(db,task,now,verified):
    if not installed(db):
        return
    job=task["job"]
    row=db.execute("SELECT * FROM org_ci_followups WHERE job=?",(job,)).fetchone()
    if not row or row["proof"] and not row["checked"]:
        return
    fresh=_proof(db,job,now) if verified else None
    if not fresh or row["proof"] and row["proof"]!=store.compact(fresh):
        # Never revive a proposal after the branch, checks or evidence changed.
        if row["checked"]:
            db.execute("UPDATE org_ci_followups SET checked=0 WHERE job=?",(job,))
        return
    db.execute("UPDATE org_ci_followups SET proof=?,checked=? WHERE job=?",(store.compact(fresh),now,job))
    if not row["proof"]:
        db.execute("UPDATE org_minds SET next_at=min(next_at,?) WHERE id=?",(now,task["engineer_id"]))
    return True


def _matching_proof(db,row,now):
    evidence=_proof(db,row["job"],now)
    if evidence and store.compact(evidence)==row["proof"]:
        return evidence


def _fresh(db,row,now):
    # Two normal poll intervals. A stalled watcher cannot authorize paid work.
    if row["checked"] and 0<=now-row["checked"]<=600:
        return _matching_proof(db,row,now)


def offer(db,actor,grant,now):
    if installed(db):
        for row in db.execute("""SELECT f.* FROM org_ci_followups f JOIN org_coding j ON f.job=j.id
                WHERE j.engineer_id=? AND f.authority=? AND f.proposal IS NULL AND f.checked>0
                ORDER BY f.job""",(actor,grant)):
            if detail:=_fresh(db,row,now):
                return detail


def link(db,grant,job,proposal):
    if not db.execute("""UPDATE org_ci_followups SET proposal=?
            WHERE job=? AND authority=? AND proposal IS NULL""",(proposal,job,grant)).rowcount:
        raise store.Conflict("The draft follow-up is already assigned.")


def linked(db,proposal):
    if installed(db):
        return db.execute("SELECT * FROM org_ci_followups WHERE proposal=?",(proposal,)).fetchone()


def current(db,proposal,now):
    row=linked(db,proposal)
    return not row or bool(_fresh(db,row,now))


def previous(db,job):
    if not installed(db):
        return
    row=db.execute("""SELECT f.proof,j.id,j.head,j.patch FROM org_ci_followups f
        JOIN org_patch_proposals p ON p.id=f.proposal JOIN org_coding j ON j.id=f.job
        WHERE p.job=? AND f.checked>0""",(job["id"],)).fetchone()
    if row:
        facts=json.loads(row["proof"])
        return dict(id=row["id"],head=row["head"],patch=row["patch"],ci_failed=facts["failed"],pull=facts["pull"])


def review_hold(db,row,now):
    """Check both grants and the tested draft, even before the next poll."""
    if not row["checked"]:
        return "CI evidence changed"
    if not _matching_proof(db,row,now):
        return "draft or permission no longer current"
    if not 0<=now-row["checked"]<=600:
        return "CI refresh required"
    return ""


def receipt(db,job,now):
    if not installed(db):
        return
    row=db.execute("""SELECT f.*,p.decision,p.case_id,j.status,d.state AS draft FROM org_ci_followups f
        JOIN org_drafts d ON d.job=f.job
        LEFT JOIN org_patch_proposals p ON p.id=f.proposal
        LEFT JOIN org_coding j ON j.id=(SELECT max(id) FROM org_coding WHERE case_id=p.case_id)
        WHERE f.job=? AND f.proof!=''""",(job,)).fetchone()
    if row:
        if row["case_id"]:
            if row["draft"]=="prior":
                return f"Historical failure. Check correction case #{row['case_id']} for the latest delivery."
            return f"Private follow-up · case #{row['case_id']} · {row['status']}"
        if row["decision"]=="decline":
            return f"Private proposal #{row['proposal']} · declined"
        if reason:=review_hold(db,row,now):
            return f"Private follow-up stopped. {reason[0].upper()+reason[1:]}."
        if row["proposal"]:
            return f"Private proposal #{row['proposal']} · submitted for independent review"
        return "CI failure recorded for private review."
