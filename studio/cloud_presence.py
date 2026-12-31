"""Small, owner-only activity labels. Only current tracked calls count."""
import hmac
import json

from . import org_store


def install(db):
    db.execute("""CREATE TABLE org_activity_now(
        actor TEXT, source TEXT, ref BIGINT, phase TEXT, detail TEXT,
        PRIMARY KEY(actor,source))""")


def speaking(db, call, value, now):
    if type(value) is not bool:
        raise ValueError("Invalid voice activity.")
    # One exact current call marker per member.
    db.execute("INSERT INTO org_activity_now VALUES(%s,%s,%s,%s,%s) ON CONFLICT(actor,source) DO UPDATE SET ref=excluded.ref,phase=excluded.phase,detail=excluded.detail",
               (call["actor"],"call",call["id"],"Speaking" if value else "",
                org_store.compact({"threads":[],"groups":[],"at":now})))


def call_ref(namespace, call_id):
    """Owner display identity only. The prefix is outside the call ticket alphabet."""
    return "display:" + hmac.digest(namespace.encode(), f"studio-call-display/v1:{call_id}".encode(), "sha256")[:16].hex()


def read(db, now, *, namespace=None):
    active = {}
    for call in db.execute("""SELECT c.id,c.actor,c.channel,c.status,c.last_ping,m.phase,m.detail
            FROM org_calls c LEFT JOIN org_activity_now m ON m.actor=c.actor AND m.source='call' AND m.ref=c.id
            WHERE c.status IN ('opening','live') AND c.expires>%s AND
            ((c.status='opening' AND c.start>%s-CASE WHEN c.room='' THEN 120 ELSE 320 END)
            OR (c.status='live' AND coalesce(c.last_ping,c.start)>%s)) ORDER BY c.id""",(now,now,now-45)):
        speaking_now = call["phase"] and json.loads(call["detail"]).get("at",0)>now-6
        label = "Connecting" if call["status"]=="opening" else "In Meet" if call["channel"]=="Meet" else "On a call"
        entry = {"label":"Speaking" if speaking_now else label}
        if namespace and call["channel"] == "Studio call":
            entry["call_ref"] = call_ref(namespace, call["id"])
        active.setdefault(call["actor"],[]).append(entry)
    return active


def reported(db, now):
    """Independent self-reports are separate from current tracked server work."""
    from . import org_presence
    return org_presence.current(db, now)
