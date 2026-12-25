"""Read retained CI follow-up evidence and verify its original scope."""
import json

from . import cloud_github, cloud_pull, org_grants, org_store as store


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_ci_followups'").fetchone()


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


def _matching_proof(db,row,now):
    evidence=_proof(db,row["job"],now)
    if evidence and store.compact(evidence)==row["proof"]:
        return evidence


def _fresh(db,row,now):
    # Two normal poll intervals. A stalled watcher cannot authorize paid work.
    if row["checked"] and 0<=now-row["checked"]<=600:
        return _matching_proof(db,row,now)


def linked(db,proposal):
    if installed(db):
        return db.execute("SELECT * FROM org_ci_followups WHERE proposal=?",(proposal,)).fetchone()


def current(db,proposal,now):
    row=linked(db,proposal)
    return not row or bool(_fresh(db,row,now))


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
