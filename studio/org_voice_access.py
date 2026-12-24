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


def _studio_offered(deployment):
    # Existing paired consent alone is not authority over the Studio vault.
    return _offered(deployment) and os.getenv("STUDIO_SHARED_VOICE_PAYER")=="1"


_WORKER_MODES = ("worker", "worker-meet")
_STUDIO_MODES = ("studio", "studio-meet")


def _mode(seat):
    # Unmarked digests retain the original paired or vault-funded semantics.
    return next((mode for mode in (*_WORKER_MODES, *_STUDIO_MODES) if seat.startswith(mode + ":")), "")


def _options(mode):
    if mode in _WORKER_MODES:
        return dict(worker=True, meet=mode=="worker-meet")
    if mode in _STUDIO_MODES:
        return dict(studio=True, meet=mode=="studio-meet")
    return {}


def _connection(mode, route=None):
    if mode == "worker" or mode in _STUDIO_MODES:
        # The explicit payer's route does not inherit the paired Meet transport.
        return ""
    if route is None:
        route = _route()
    return "unavailable" if mode == "worker-meet" and not route else route


def _seat(db, row, route, mode=""):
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
    return mode + ":" + digest([mode, fields]) if mode else digest(fields)


def _approved(db, row, data, operator):
    from . import agent_arrival as wire, org_arrivals
    space = wire._public(org_arrivals._signer(db))
    expected = wire._voice_terms(space, row["identity"], row["public_key"], row["reference"],
                                 row["member"], data["scope"], data["revision"],
                                 worker=data.get("worker", False), studio=data.get("studio", False), meet=data.get("meet", False))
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
    options = {}
    if any(k in data for k in ("worker","studio","meet")):
        selected=[k for k in ("worker","studio") if k in data]
        if len(selected)!=1 or data[selected[0]] is not True or type(data.get("meet")) is not bool:
            raise ValueError("Choose one voice connection before adding Meet.")
        options = {selected[0]:True, "meet":data["meet"]}
    writing = set(data) != set(options)
    if state != "placed":
        if writing:
            raise store.Conflict("Check your current placement before changing shared voice.")
        return dict(state="pending" if state == "submitted" else "left", enabled=False,
                    available=False, revision=0, scope="", **options)
    org_peer_access.install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS org_voice_grants(
        applicant INTEGER PRIMARY KEY REFERENCES org_arrivals(id),
        revision INTEGER NOT NULL, seat TEXT NOT NULL)""")
    previous = db.execute("SELECT revision,seat FROM org_voice_grants WHERE applicant=?",
                          (row["id"],)).fetchone()
    revision, saved = previous or (0, "")
    # A plain status read describes the existing grant. A different route
    # requires its own scope and a new explicit decision at this revision.
    mode = next((k for k in ("worker","studio") if k in options),"")
    if mode and options["meet"]:
        mode += "-meet"
    # A route-free withdrawal may still revoke the actual selected grant.
    # A route-free enable must never select an explicit payer implicitly.
    plain_withdrawal=data.get("enabled") is False and not options
    if (not data or plain_withdrawal) and (mode := _mode(saved)):
        options = _options(mode)
    route = _connection(mode)
    operator = ""
    if route and route != "unavailable":
        from . import cloud_operator_live
        operator = cloud_operator_live.operator()
    seat = _seat(db, row, route, mode)
    scope = digest(["voice", deployment, seat, row["reference"]])
    available = bool(seat and _offered(deployment) and (not route or operator)
                     and (mode not in _STUDIO_MODES or _studio_offered(deployment)))
    if writing:
        consent = data.get("enabled") is True and operator and operator != row["public_key"]
        keys = {"enabled", "scope", "revision", *({} if plain_withdrawal else options)}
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
    result = dict(available=available, enabled=enabled, revision=revision, state=state, scope=scope, **options)
    if operator:
        result["operator"] = operator
    return result


def _active(db, actor, deployment, *, route=None, meeting=False):
    if not _offered(deployment) or not org_peer_access.installed(db, "org_voice_grants"):
        return None
    row = db.execute("""SELECT a.*,g.revision,g.seat FROM org_arrivals a
        JOIN org_voice_grants g ON g.applicant=a.id WHERE member=? AND state='placed' AND sponsor=''
        AND g.seat!=''""", (actor,)).fetchone()
    if not row:
        return None
    mode = _mode(row["seat"])
    if mode in _STUDIO_MODES and not _studio_offered(deployment):
        return None
    if meeting and mode in ("worker","studio"):
        return None
    route = _connection(mode, route)
    if route != "unavailable" and row["seat"] == _seat(db, row, route, mode):
        return row, mode, route


def explicit_studio(db, row):
    """A current signed Studio-funded consent, independent of the paired transport."""
    if not _studio_offered(os.getenv("VERCEL_DEPLOYMENT_ID","")) or not org_peer_access.installed(db,"org_voice_grants"):
        return False
    saved=db.execute("SELECT seat FROM org_voice_grants WHERE applicant=?",(row["id"],)).fetchone()
    mode=_mode(saved[0]) if saved else ""
    return bool(mode in _STUDIO_MODES and saved[0]==_seat(db,row,"",mode))


def _grant(db, actor, deployment, *, route=None, meeting=False):
    active = _active(db, actor, deployment, route=route, meeting=meeting)
    if active:
        return active[0]["id"], active[0]["revision"]


def worker(db, actor, deployment):
    """Only the placed signer's own outbound connection may open this private call."""
    active = _active(db, actor, deployment)
    return bool(active and active[1] in _WORKER_MODES)


def funding(db, actor, service, *, meeting=False):
    """Local selection for a placed independent worker. Never probe a host or key here."""
    config = getattr(service, "config", None)
    active = _active(db, actor, getattr(config, "deployment", ""), meeting=meeting)
    if not active:
        return ""
    row, mode, route = active
    if mode in _WORKER_MODES and not meeting:
        return "operator"
    if not route:
        return "studio" if getattr(config, "model", "") else ""
    from . import cloud_operator_live
    return "operator" if cloud_operator_live.available(db, row, service) else ""


def permitted(db, actor, deployment, *, meeting=False):
    # Every seat in an independent Studio needs a grant. Avoid expanding
    # the whole roster for each visit on an attendance page.
    from . import org_founder
    if not org_founder.independent(db) and actor not in org_arrival_mail.external(db):
        return True
    return bool(_grant(db, actor, deployment, meeting=meeting))


def meet_view(db, actor, now, deployment):
    """Owner chat, Apps and private voice share the same current Meet choices."""
    visit = org_attendance.view(db, actor, now)
    if visit and not permitted(db, actor, deployment, meeting=True):
        visit["actions"] = [action for action in visit["actions"] if action == "leave"]
    return visit


def require(db, actor, deployment, *, meeting=False):
    if actor in org_arrival_mail.external(db):
        pin = _grant(db, actor, deployment, meeting=meeting)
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
        return call["deployment"] == deployment and pin == _grant(
            db, call["actor"], deployment, meeting=call["channel"] == "Meet")
    return call["actor"] not in org_arrival_mail.external(db)


def connected(db, ticket, deployment):
    """Recheck the original grant even during silence or an awaited DM send."""
    if not (org_peer_access.installed(db,"org_voice_call_grants")
            or org_peer_access.installed(db,"org_call_appearance")):
        return True
    from . import org_appearance
    call = db.execute("SELECT * FROM org_calls WHERE ticket=?", (ticket,)).fetchone()
    return bool(call and current(db, call, deployment) and org_appearance.call_current(db,call))
