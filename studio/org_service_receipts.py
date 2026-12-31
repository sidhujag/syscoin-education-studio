"""Owner evidence for retained service receipts. Never dispatch or settle here."""
import re
from hashlib import sha256

from . import org_grants, org_requests as requests, org_store as store


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_service_reviews(
        request BIGINT PRIMARY KEY REFERENCES org_service_requests(id),observation TEXT NOT NULL,
        evidence TEXT NOT NULL UNIQUE,checked BIGINT NOT NULL)""")
    install_recent_index(db)


def install_recent_index(db):
    # Install or repair under the exclusive workspace startup, not a read.
    if db.relation_kinds("org_service_review_recent").get("org_service_review_recent")!="i":
        db.execute("""CREATE INDEX IF NOT EXISTS org_service_review_recent
            ON org_service_reviews(checked DESC,request)""")


def reviews(db):
    """Small owner-only queue. No private responses, plans, provider IDs or credentials."""
    def select(source,condition,order,limit):
        return db.execute(f"""SELECT r.id,r.actor,r.connection,r.action,r.operation,r.state,r.created,r.updated,
            r.claim,r.digest,r.request,r.receipt,c.grant_id,c.max_micros,c.spent_micros,c.reported,
            c.request_id,c.evidence AS proof,v.checked,v.observation,v.evidence
            FROM {source}
            CROSS JOIN LATERAL (SELECT * FROM org_grant_claims WHERE id=r.claim LIMIT 1) c
            CROSS JOIN LATERAL (SELECT * FROM org_grants WHERE id=c.grant_id LIMIT 1) g
            WHERE r.actor=c.actor AND r.action=c.action AND r.target=c.target
              AND c.action=g.action AND c.target=g.target AND r.action=ANY(%s)
              AND {condition}
            ORDER BY {order} LIMIT %s""",(list(org_grants.SERVICE_ACTIONS),limit)).fetchall()

    # Unreviewed unknown attempts consume the earliest raw slots, including
    # invalid proofs. Then fill from the exact reviewed ordering.
    # Keep the sparse state and review relations as the drivers. A flat
    # join ordered by request ID can instead walk settled requests and
    # probe their claims before discovering that none qualify.
    unknown="""(SELECT * FROM org_service_requests WHERE state='unknown' OFFSET 0) r
        LEFT JOIN LATERAL (SELECT * FROM org_service_reviews WHERE request=r.id LIMIT 1) v ON TRUE"""
    rows=select(unknown,"c.outcome='unknown' AND v.checked IS NULL","r.id",16)
    if len(rows)<16:
        reviewed="""org_service_reviews v CROSS JOIN LATERAL
            (SELECT * FROM org_service_requests WHERE id=v.request LIMIT 1) r"""
        # The exact primary-key join makes v.request=r.id. Order by the
        # review relation's key so the limit can stop its native index seek.
        rows+=select(reviewed,"v.checked IS NOT NULL","v.checked DESC,v.request",16-len(rows))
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
    if not db.execute("INSERT INTO org_service_reviews VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                      (key,data["observation"],data["evidence"],now)).rowcount:
        raise store.Conflict("This observation or record has already been used.")
    return dict(id=key,status="reviewed",observation=data["observation"],evidence=data["evidence"])
