"""Signed, direct use of a shared service. Dispatch and settlement belong to cloud_requests."""
import json

from . import cloud_services, org_grants, org_peer_access as access, org_requests
from . import org_shared_work, org_store as store
from .agent_store import digest, encode, identifier


_CHANGED = "Check the current seat, shared work, service permission and plan."
_PREVIEW = {"action", "grant", "grant_id", "revision", "target", "method", "arguments", "purpose"}


def _open(db):
    state = org_shared_work.access(db)
    return state["explicit"] and state["enabled"] and access.active(db)


def _grant(db, now, actor):
    from . import org_peer_resources
    return org_peer_resources.token(db, now, actor, "services")


def approval(db, now, deployment):
    """Invalidate a stale owner form when the proposed outside recipients change."""
    if deployment and _open(db):
        return [deployment, [(member, _grant(db, now, member)) for member, in db.execute(
            "SELECT member FROM org_arrivals WHERE state='placed' AND sponsor='' ORDER BY id")]]


def bind(db, now, grant_id, actor, deployment):
    """Only the owner route may extend a new direct approval to this exact outside seat."""
    if (not deployment or not _open(db) or not db.execute("""SELECT 1 FROM org_arrivals
            WHERE member=? AND state='placed' AND sponsor=''""", (actor,)).fetchone()):
        return
    access.install(db)
    grant = _grant(db, now, actor)
    if not grant:
        raise store.Conflict(_CHANGED)
    db.execute("""CREATE TABLE IF NOT EXISTS org_peer_service_grants(
        grant_id INTEGER PRIMARY KEY REFERENCES org_grants(id), deployment TEXT NOT NULL, seat TEXT NOT NULL)""")
    db.execute("INSERT INTO org_peer_service_grants VALUES(?,?,?)", (grant_id, deployment, grant))


def _services(db, now, actor, deployment, seat, target=None):
    if not access.installed(db, "org_peer_service_grants"):
        return []
    choices = []
    # Empty actor matches only shared connections, never a private credential slot.
    for row in cloud_services.catalogue(db, actor="").values():
        if row["action"] not in org_grants.MANAGED_SERVICES or target is not None and row["target"] != target:
            continue
        g = org_grants.find(db, now, actor, row["action"], row["target"])
        if (not g or g["team"] or g["actor"] != actor or not db.execute("""SELECT 1 FROM org_peer_service_grants
                WHERE grant_id=? AND deployment=? AND seat=?""", (g["id"], deployment, seat)).fetchone()):
            continue
        ops = [op for op in row["operations"] if op["max_micros"] <= g["max_micros"]]
        if ops:
            spent, held, used = org_grants._usage(db, now, g["id"])
            choices.append(dict(row, operations=ops, grant_id=g["id"], revision=g["revision"],
                remaining=max(0, g["day_limit"] - used), available_micros=max(0, g["limit_micros"] - spent - held),
                expires_at=g["expires_at"], evidence=g["evidence"], remedy=g["remedy"]))
    return choices


def _page(services, seat, deployment, data, *, first=0):
    """Keep an entire approved target together, including all 16 possible operations."""
    fields = ("target", "connection", "action", "grant_id", "revision", "remaining",
              "available_micros", "expires_at", "evidence", "remedy", "operations")
    entries = [{k:service[k] for k in fields} for service in services]
    snapshot = digest([seat, deployment, entries])
    after = data.get("after", "")
    if type(after) is not str or after and data.get("grant") != seat:
        raise store.Conflict(_CHANGED)
    start = 0
    if first:
        # Internally revalidate a returned page by grant, without a stored
        # input cursor or repeated scans of all preceding pages.
        start = next((i for i, item in enumerate(entries) if item["grant_id"] == first), None)
        if start is None:
            raise store.Conflict(_CHANGED)
    elif after:
        # A grant, its price limits or its inventory may have changed between reads.
        start = next((i for i in range(1,len(entries)) if digest([snapshot,i])==after), None)
        if start is None:
            raise store.Conflict(_CHANGED)
    page, size = [], 0
    for i in range(start,len(entries)):
        item = entries[i]
        size += len(encode(item).encode())
        if page and size>16384:
            return dict(grant=seat, services=page, after=digest([snapshot,i]))
        page.append(item)
    return dict(grant=seat, services=page, after="")


def _record(db, actor, *, key=None, request=None):
    if access.installed(db, "org_peer_service_jobs"):
        return db.execute("""SELECT r.id,r.state,r.digest,r.receipt,r.updated,r.target,r.response,r.operation AS method,
            c.max_micros,c.spent_micros,c.grant_id,c.revision,j.payload,j.packet,p.seat,p.deployment
            FROM org_service_requests r JOIN org_grant_claims c ON c.id=r.claim
            JOIN org_peer_service_jobs j ON j.id=r.id AND j.plan=r.digest AND j.grant_id=c.grant_id
            JOIN org_peer_service_grants p ON p.grant_id=j.grant_id
            WHERE r.actor=? AND c.actor=r.actor AND (r.id=? OR r.request=?)""", (actor, key, request)).fetchone()


def _receipt(row):
    if not row:
        raise store.Conflict(_CHANGED)
    return {k: row[k] for k in ("id", "state", "method", "grant_id", "revision", "digest",
                                "max_micros", "spent_micros", "updated", "receipt")}


def status(db, now, actor, id):
    """A supervisor's authorized audit view, without inputs or results."""
    if row := _record(db, actor, key=id):
        return _receipt(row)


def _authorized(db, now, actor, item):
    from . import org_peer_resources
    # The audit and queue must describe the same original signed request, even
    # if a lost acknowledgment resulted in a fresh transport signature.
    return (_open(db) and org_peer_resources.allowed(db, now, actor, "services", grant=item["seat"])
            and access.installed(db, "org_peer_use") and db.execute("""SELECT 1 FROM org_peer_use
                WHERE actor=? AND resource='services' AND reference=? AND binding=? AND request=?""",
                (actor, item["id"], item["seat"], encode(item["packet"]))).fetchone())


def _available(db, now, actor, deployment, item):
    return (item and item["deployment"] == deployment and _authorized(db, now, actor, item)
            and org_requests.source_current(db, item["id"])
            and any((s["grant_id"], s["revision"]) == (item["grant_id"], item["revision"])
                    for s in _services(db, now, actor, deployment, item["seat"], item["target"])))


def current(db, now, row, deployment):
    """Called under the worker's transaction, at the send boundary and before delivery."""
    return bool(_available(db, now, row["actor"], deployment, _record(db, row["actor"], key=row["id"])))


def _result(db, now, actor, deployment, old):
    result = _receipt(old)
    if old["state"] == "succeeded" and _available(db, now, actor, deployment, old):
        result["response"] = json.loads(old["response"])
    return result


def exchange(db, now, row, data, state, *, signed, deployment):
    """The arrival route has authenticated this packet and its fresh serial."""
    actor, action = row["member"], data.get("action")
    if (state != "placed" or row["sponsor"] or not deployment or not _open(db)
            or not (seat := _grant(db, now, actor)) or data.get("grant", seat) != seat):
        raise store.Conflict(_CHANGED)
    if action == "services" and set(data) <= {"action", "grant", "after"}:
        return _page(_services(db, now, actor, deployment, seat), seat, deployment, data)
    if data.get("grant") != seat:
        raise store.Conflict(_CHANGED)
    if action in ("request", "result"):
        request = "peer:" + digest([row["reference"], identifier(data.get("operation"))])
        old = _record(db, actor, request=request)
        if action == "result" or old:
            if (action == "result" and set(data) != {"action", "grant", "operation"}
                    or action == "request" and old["payload"] != digest(data)):
                raise store.Conflict(_CHANGED)
            return _result(db, now, actor, deployment, old)
    if not (action == "preview" and set(data) == _PREVIEW or
            action == "request" and set(data) == _PREVIEW | {"operation", "digest"}):
        raise ValueError(_CHANGED)
    store.clean(data["purpose"], 240, "service purpose")
    selected = _services(db, now, actor, deployment, seat, data["target"])
    if (len(selected) != 1 or selected[0]["target"] != data["target"]
            or any(store.integer(data[k], 1, 2**53 - 1, k) != selected[0][k] for k in ("grant_id", "revision"))):
        raise store.Conflict(_CHANGED)
    service = selected[0]
    plan, encoded = org_requests.prepare(service, data["method"], data["arguments"])
    if data["method"] != plan["operation"]:
        raise ValueError(_CHANGED)
    if action == "preview":
        return dict(digest=plan["digest"], max_micros=plan["max_micros"])
    if data["digest"] != plan["digest"] or not signed or signed.get("data") != data:
        raise store.Conflict(_CHANGED)
    org_requests._install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS org_peer_service_jobs(
        id INTEGER PRIMARY KEY REFERENCES org_service_requests(id),
        grant_id INTEGER NOT NULL REFERENCES org_peer_service_grants(grant_id),
        packet TEXT NOT NULL, payload TEXT NOT NULL, plan TEXT NOT NULL)""")
    key = org_requests.enqueue(db, now, store.member(db, actor), service, plan, encoded, request)
    if not key:
        raise store.Conflict("Check the service budget, daily limit and unresolved attempts.")
    db.execute("INSERT INTO org_peer_service_jobs VALUES(?,?,?,?,?)",
               (key, service["grant_id"], digest(signed), digest(data), plan["digest"]))
    return status(db, now, actor, key)
