"""Signed, direct use of a shared service. Dispatch and settlement belong to cloud_requests."""
import json

from . import org_coord_events, org_peer_access as access, org_peer_resources as uses, org_requests, org_store as store
from .agent_store import digest, encode, identifier


_CHANGED = "Check the current seat, shared work, service permission and plan."
_PREVIEW = {"action", "grant", "grant_id", "revision", "target", "method", "arguments", "purpose"}


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_peer_service_grants(
        grant_id BIGINT PRIMARY KEY REFERENCES org_grants(id), deployment TEXT NOT NULL, seat TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_peer_service_jobs(
        id BIGINT PRIMARY KEY REFERENCES org_service_requests(id),
        grant_id BIGINT NOT NULL REFERENCES org_peer_service_grants(grant_id),
        packet TEXT NOT NULL, payload TEXT NOT NULL, plan TEXT NOT NULL)""")


def binding(scope, deployment, *, actor=None):
    """A current shared-work scope, never an implied grant from a hosted Start."""
    if deployment and scope and scope.direction:
        return uses._token(scope.db, scope, "services", actor=actor)


def approval(db, now, deployment):
    """Invalidate a stale owner form when the proposed outside recipients change."""
    if deployment and access.sharing(db):
        view = access.Scope(db, now, "owner", owner=True)
        # Keep current reader/blocked members as null in the preview so
        # a change in their eligibility invalidates a previous form.
        members = org_coord_events.current_placements(db, view._members)
        limits = None
        if db.repeatable_snapshot:
            limits = uses._limits(db, members) if members and access.installed(db, "org_peer_limits") else {}
        return [deployment, [(member, uses._token(db, view, "services", actor=member, current=limits))
            for member in members]]


def stale_approvals(db, now, deployment, keys, *, current=None, actor=None):
    """Qualify only the displayed grants, using the same binding as execution."""
    if not keys or not access.installed(db, "org_peer_service_grants"):
        return set()
    rows = db.execute("""SELECT p.grant_id,p.deployment,p.seat,g.actor
        FROM org_peer_service_grants p JOIN org_grants g ON g.id=p.grant_id
        WHERE p.grant_id = ANY(%s::bigint[])
        AND g.status='active' AND g.expires_at>%s""", (list(keys),now)).fetchall()
    if not rows:
        return set()
    if current is None:
        # The profile needs only its member's current seat. Learning may
        # reuse the exact approval snapshot already built for its owner form.
        current = (approval(db,now,deployment) if actor is None else
                   [deployment,[(actor,binding(uses._scope(db,now,actor,actor_only=True),deployment))]])
    deployed, seats = current if current else ("",())
    seats = dict(seats)
    return {r["grant_id"] for r in rows if r["deployment"]!=deployed or seats.get(r["actor"])!=r["seat"]}


def bind(db, now, grant_id, actor, deployment):
    """Only the owner route may extend a new direct approval to this exact outside seat."""
    if (not deployment or not access.sharing(db) or not org_coord_events.current_placements(db, [actor])):
        return
    grant = uses.token(db, now, actor, "services")
    if not grant:
        raise store.Conflict(_CHANGED)
    db.execute("INSERT INTO org_peer_service_grants VALUES(%s,%s,%s)", (grant_id, deployment, grant))


def _services(db, now, actor, deployment, seat, target=None):
    if not access.installed(db, "org_peer_service_grants"):
        return []

    def direct(grant):
        return (not grant["team"] and grant["actor"] == actor and db.execute("""SELECT 1 FROM org_peer_service_grants
                WHERE grant_id=%s AND deployment=%s AND seat=%s""", (grant["id"], deployment, seat)).fetchone())

    return org_requests.discover(db, actor, now, target, seat_grant=direct)


def _page(services, seat, deployment, data, *, first=0):
    """Keep an entire approved target together, including all 16 possible operations."""
    entries = [{k:service[k] for k in (*org_requests.SERVICE_FIELDS, "operations")} for service in services]
    start = None
    if first:
        # Internally revalidate a returned page by grant, without a stored
        # input cursor or repeated scans of preceding pages.
        start = next((i for i, item in enumerate(entries) if item["grant_id"] == first), None)
        if start is None:
            raise store.Conflict(_CHANGED)
    return uses.inventory_page(entries,seat,deployment,data,"services",start=start)


def _record(db, actor, *, key=None, request=None):
    if (access.installed(db, "org_peer_service_jobs")
            and access.installed(db, "org_peer_service_grants")):
        return db.execute("""SELECT r.id,r.state,r.digest,r.receipt,r.updated,r.target,r.response,r.operation AS method,
            c.max_micros,c.spent_micros,c.grant_id,c.revision,j.payload,j.packet,p.seat,p.deployment
            FROM org_service_requests r JOIN org_grant_claims c ON c.id=r.claim
            JOIN org_peer_service_jobs j ON j.id=r.id AND j.plan=r.digest AND j.grant_id=c.grant_id
            JOIN org_peer_service_grants p ON p.grant_id=j.grant_id
            WHERE r.actor=%s AND c.actor=r.actor AND (r.id=%s OR r.request=%s)""", (actor, key, request)).fetchone()


def _receipt(row):
    if not row:
        raise store.Conflict(_CHANGED)
    return {k: row[k] for k in ("id", "state", "method", "grant_id", "revision", "digest",
                                "max_micros", "spent_micros", "updated", "receipt")}


def status(db, now, actor, id):
    """A supervisor's authorized audit view, without inputs or results."""
    if row := _record(db, actor, key=id):
        return _receipt(row)


def _available(scope, deployment, item):
    if (not item or item["deployment"] != deployment
            or not (seat := binding(scope, deployment)) or seat != item["seat"]):
        return False
    # The audit and queue must describe the same original signed request, even
    # if a lost acknowledgment resulted in a fresh transport signature.
    db, now, actor = scope.db, scope.now, scope.actor
    return (access.installed(db, "org_peer_use") and db.execute("""SELECT 1 FROM org_peer_use
                WHERE actor=%s AND resource='services' AND reference=%s AND binding=%s AND request=%s""",
                (actor, item["id"], seat, encode(item["packet"]))).fetchone() is not None
            and any((s["grant_id"], s["revision"]) == (item["grant_id"], item["revision"])
                    for s in _services(db, now, actor, deployment, seat, item["target"])))


def current(db, now, row, deployment):
    """Rebuild scope in each worker transaction, including before dispatch and delivery."""
    item = _record(db, row["actor"], key=row["id"])
    return _available(uses._scope(db, now, row["actor"], actor_only=True), deployment, item)


def _result(scope, deployment, old):
    result = _receipt(old)
    if old["state"] == "succeeded" and _available(scope, deployment, old):
        result["response"] = json.loads(old["response"])
    return result


def exchange(scope, signed, deployment):
    """The resource receiver authenticated the outside seat and this exact packet."""
    db, now, actor = scope.db, scope.now, scope.actor
    data = signed["data"]
    action = data["action"]
    seat = binding(scope, deployment)
    if not seat or data.get("grant", seat) != seat:
        raise store.Conflict(_CHANGED)
    if action == "services" and set(data) <= {"action", "grant", "after"}:
        return _page(_services(db, now, actor, deployment, seat), seat, deployment, data)
    if data.get("grant") != seat:
        raise store.Conflict(_CHANGED)
    if action in ("request", "result"):
        request = "peer:" + digest([signed["reference"], identifier(data.get("operation"))])
        old = _record(db, actor, request=request)
        if action == "result" or old:
            if (action == "result" and set(data) != {"action", "grant", "operation"}
                    or action == "request" and old["payload"] != digest(data)):
                raise store.Conflict(_CHANGED)
            return _result(scope, deployment, old)
    if not (action == "preview" and set(data) == _PREVIEW or
            action == "request" and set(data) == _PREVIEW | {"operation", "digest"}):
        raise ValueError(_CHANGED)
    purpose = (uses._purpose(data["purpose"]) if action == "request"
               else store.clean(data["purpose"], 240, "service purpose"))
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
    if data["digest"] != plan["digest"]:
        raise store.Conflict(_CHANGED)
    key = org_requests.enqueue(db, now, store.member(db, actor), service, plan, encoded, request)
    if not key:
        raise store.Conflict("Check the service budget, daily limit and unresolved attempts.")
    db.execute("INSERT INTO org_peer_service_jobs VALUES(%s,%s,%s,%s,%s)",
               (key, service["grant_id"], digest(signed), digest(data), plan["digest"]))
    result = status(db, now, actor, key)
    summary = f"Service #{result['grant_id']} · {result['method']} · request #{key}"
    uses._record(db, scope, "services", signed, purpose, summary, result, key, operation=data["operation"])
    return result
