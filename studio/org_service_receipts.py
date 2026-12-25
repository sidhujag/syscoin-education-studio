"""Owner evidence for retained service receipts. Never dispatch or settle here."""
import re
from hashlib import sha256

from . import org_grants, org_requests as requests, org_store as store


def reviews(db):
    """Small owner-only queue. No private responses, plans, provider IDs or credentials."""
    if not requests.installed(db):
        return []
    reviewed=("org_service_reviews" if db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='org_service_reviews'").fetchone()
        else "(SELECT NULL AS request,NULL AS checked,NULL AS observation,NULL AS evidence)")
    rows=db.execute(f"""SELECT r.id,r.actor,r.connection,r.action,r.operation,r.state,r.created,r.updated,
        r.claim,r.digest,r.request,r.receipt,c.grant_id,c.max_micros,c.spent_micros,c.reported,
        c.request_id,c.evidence AS proof,v.checked,v.observation,v.evidence
        FROM org_service_requests r JOIN org_grant_claims c ON c.id=r.claim
        JOIN org_grants g ON g.id=c.grant_id LEFT JOIN {reviewed} v ON v.request=r.id
        WHERE r.actor=c.actor AND r.action=c.action AND r.target=c.target
          AND c.action=g.action AND c.target=g.target AND r.action IN (?,?,?)
          AND ((r.state='unknown' AND c.outcome='unknown') OR v.checked IS NOT NULL)
        ORDER BY v.checked IS NOT NULL, v.checked DESC, r.id LIMIT 16""",org_grants.SERVICE_ACTIONS)
    result=[]
    for r in rows:
        if r["request_id"]!=org_grants._digest(r["request"]) or r["proof"]!=org_grants._digest(r["digest"]):
            continue
        item={k:r[k] for k in ("id","actor","connection","operation","action","state","created","updated",
                               "grant_id","max_micros","spent_micros","checked","observation","evidence")}
        if r["checked"] is None:
            item["binding"]=requests._key("service-review-v1",tuple(r))
        result.append(item)
    return result


def record(db,now,data):
    """Attach a human observation to one unknown attempt. Only the worker can settle it."""
    if (set(data)!={"action","id","binding","observation","evidence","confirm"}
            or data["action"]!="service_review" or data["confirm"] is not True
            or data["observation"] not in ("recorded","declined")
            or type(data["evidence"]) is not str or not re.fullmatch("[0-9a-f]{64}",data["evidence"])
            or len(set(data["evidence"]))==1 or data["evidence"] in (sha256(b"").hexdigest(),data["binding"])):
        raise ValueError("Confirm the original service record and its SHA-256 fingerprint.")
    key=store.integer(data["id"],1,2**53-1,"service request")
    row=next((r for r in reviews(db) if r["id"]==key),None)
    if not row or not row.get("binding") or row["binding"]!=data["binding"]:
        raise store.Conflict("Review the current unconfirmed service attempt.")
    db.execute("""CREATE TABLE IF NOT EXISTS org_service_reviews(
        request INTEGER PRIMARY KEY REFERENCES org_service_requests(id),observation TEXT NOT NULL,
        evidence TEXT NOT NULL UNIQUE,checked INTEGER NOT NULL)""")
    if not db.execute("INSERT OR IGNORE INTO org_service_reviews VALUES(?,?,?,?)",
                      (key,data["observation"],data["evidence"],now)).rowcount:
        raise store.Conflict("This observation or record has already been used.")
    return dict(id=key,status="reviewed",observation=data["observation"],evidence=data["evidence"])
