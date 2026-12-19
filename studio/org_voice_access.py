"""Signed consent to the shared voice service, separate from work and worker keys."""
import os

from . import org_arrival_mail, org_attendance, org_peer_access, org_roster, org_store as store
from .agent_store import digest


def _offered(deployment):
    return bool(isinstance(deployment, str) and deployment.strip() and os.getenv("STUDIO_SHARED_VOICE") == "1")


def _route():
    if not os.getenv("STUDIO_LIVE_OPERATOR"):
        return ""
    from . import cloud_operator_live
    return cloud_operator_live.route() or "unavailable"


def _seat(db, row, route):
    """Bind the signing application and reporting line, including moves away and back."""
    from . import cloud_assembly
    assembly = cloud_assembly.current(db)
    actor = row["member"]
    if (not assembly or assembly["state"] != "active" or row["batch"] != assembly["batch"]
            or row["sponsor"] or row["state"] != "placed" or not actor
            or db.execute("SELECT 1 FROM org_arrivals WHERE member=? AND state='placed' AND id!=?",
                          (actor, row["id"])).fetchone()
            or db.execute("SELECT 1 FROM org_reading WHERE member_id=?", (actor,)).fetchone()):
        return ""
    try:
        path = org_roster._lineage(db, actor)
    except ValueError:
        return ""
    changes = dict(db.execute("SELECT actor,revision FROM org_peer_positions"))
    chain = [(p["id"], p["rank"], p["role"], p["sector"], p["created_at"], changes.get(p["id"], 0))
             for p in path]
    fields = [row["batch"], row["reference"], row["identity"], row["public_key"], chain]
    if route:
        # Keep legacy grants byte-for-byte. A new payer, unavailable connection
        # or return to vault funding cannot inherit consent to another route.
        fields.append(route)
    return digest(fields)


def _approved(db, row, data, operator):
    from . import agent_arrival as wire, org_arrivals
    space = wire._public(org_arrivals._signer(db))
    expected = wire._voice_terms(space, row["identity"], row["public_key"], row["reference"],
                                 row["member"], data["scope"], data["revision"])
    fields = wire._verify(operator, b"live-operator", data["approval"])
    if digest(fields) != digest(expected):
        raise store.Conflict("Check the operator approval for this worker.")


def exchange(db, now, row, data, state, *, deployment):
    """Only org_arrivals' verified signer can approve its own current placement."""
    if row["sponsor"]:
        raise ValueError("Use the original independent worker.")
    if set(data) == {"ticket"}:
        from . import cloud_operator_live
        return cloud_operator_live.receipt(db, row, data["ticket"])
    if state != "placed":
        if data:
            raise store.Conflict("Check your current placement before changing shared voice.")
        return dict(state="pending" if state == "submitted" else "left", enabled=False,
                    available=False, revision=0, scope="")
    org_peer_access.install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS org_voice_grants(
        applicant INTEGER PRIMARY KEY REFERENCES org_arrivals(id),
        revision INTEGER NOT NULL, seat TEXT NOT NULL)""")
    previous = db.execute("SELECT revision,seat FROM org_voice_grants WHERE applicant=?",
                          (row["id"],)).fetchone()
    revision, saved = previous or (0, "")
    route = _route()
    operator = ""
    if route and route != "unavailable":
        from . import cloud_operator_live
        operator = cloud_operator_live.operator()
    seat = _seat(db, row, route)
    scope = digest(["voice", deployment, seat, row["reference"]])
    available = bool(seat and _offered(deployment) and (not route or operator))
    if data:
        consent = data.get("enabled") is True and operator and operator != row["public_key"]
        keys = {"enabled", "scope", "revision"}
        if consent:
            keys.add("approval")
        if (set(data) != keys or type(data["enabled"]) is not bool
                or type(data["revision"]) is not int or data["revision"] != revision
                or data["scope"] != scope or data["enabled"] and not available):
            raise store.Conflict("Check the current placement and shared voice settings.")
        if consent:
            _approved(db, row, data, operator)
        choice = seat if data["enabled"] else ""
        if not previous or saved != choice:
            revision += 1
            db.execute("""INSERT INTO org_voice_grants VALUES(?,?,?) ON CONFLICT(applicant)
                DO UPDATE SET revision=excluded.revision,seat=excluded.seat""", (row["id"], revision, choice))
            if saved:
                # Keep accounting and final receipts, but withdraw the active room and call.
                org_attendance.retired(db, row["member"], now)
            saved = choice
    enabled = bool(available and saved == seat)
    state = ("unavailable" if not available else "enabled" if enabled else "stale" if saved else "off")
    result = dict(available=available, enabled=enabled, revision=revision, state=state, scope=scope)
    if operator:
        result["operator"] = operator
    return result


def _grant(db, actor, deployment, *, route=None):
    if not _offered(deployment) or not org_peer_access.installed(db, "org_voice_grants"):
        return None
    row = db.execute("""SELECT a.*,g.revision,g.seat FROM org_arrivals a
        JOIN org_voice_grants g ON g.applicant=a.id WHERE member=? AND state='placed' AND sponsor=''
        AND g.seat!=''""", (actor,)).fetchone()
    if route is None:
        route = _route()
    if row and route != "unavailable" and row["seat"] == _seat(db, row, route):
        return row["id"], row["revision"]


def funding(db, actor, service):
    """Local selection for a placed independent worker. Never probe a host or key here."""
    config = getattr(service, "config", None)
    route = _route()
    pin = _grant(db, actor, getattr(config, "deployment", ""), route=route)
    if not pin:
        return ""
    if not route:
        return "studio" if getattr(config, "model", "") else ""
    from . import cloud_operator_live
    row = db.execute("SELECT * FROM org_arrivals WHERE id=?", (pin[0],)).fetchone()
    return "operator" if cloud_operator_live.available(db, row, service) else ""


def permitted(db, actor, deployment):
    return actor not in org_arrival_mail.external(db) or bool(_grant(db, actor, deployment))


def require(db, actor, deployment):
    if actor in org_arrival_mail.external(db):
        pin = _grant(db, actor, deployment)
        if not pin:
            raise ValueError("This independent worker has no sponsored voice connection.")
        return pin


def bind(db, call, pin, *, operator=False):
    if pin:
        db.execute("""CREATE TABLE IF NOT EXISTS org_voice_call_grants(
            call INTEGER PRIMARY KEY REFERENCES org_calls(id),
            applicant INTEGER NOT NULL REFERENCES org_arrivals(id), revision INTEGER NOT NULL)""")
        db.execute("INSERT INTO org_voice_call_grants VALUES(?,?,?)", (call, *pin))
        if operator:
            db.execute("""CREATE TABLE IF NOT EXISTS org_operator_voice_calls(
                call INTEGER PRIMARY KEY REFERENCES org_calls(id))""")
            db.execute("INSERT INTO org_operator_voice_calls VALUES(?)", (call,))


def pinned(db, call):
    if org_peer_access.installed(db, "org_voice_call_grants"):
        row = db.execute("SELECT applicant,revision FROM org_voice_call_grants WHERE call=?",
                         (call["id"],)).fetchone()
        if row:
            return tuple(row)


def current(db, call, deployment):
    pin = pinned(db, call)
    if pin:
        return call["deployment"] == deployment and pin == _grant(db, call["actor"], deployment)
    return call["actor"] not in org_arrival_mail.external(db)


def connected(db, ticket, deployment):
    """Recheck the original grant even during silence or an awaited DM send."""
    if not org_peer_access.installed(db, "org_voice_call_grants"):
        return True
    call = db.execute("SELECT * FROM org_calls WHERE ticket=?", (ticket,)).fetchone()
    return bool(call and current(db, call, deployment))
