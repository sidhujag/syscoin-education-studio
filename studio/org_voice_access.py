"""Signed consent to the shared voice service, separate from work and worker keys."""
import os

from . import agent_arrival as wire, org_arrival_mail, org_attendance, org_peer_access, org_roster, org_store as store
from .agent_store import digest


def _offered(deployment):
    return bool(isinstance(deployment, str) and deployment.strip() and os.getenv("STUDIO_SHARED_VOICE") == "1")


def _route():
    if not os.getenv("STUDIO_LIVE_OPERATOR"):
        return ""
    from . import cloud_operator_live
    return cloud_operator_live.route() or "unavailable"


_WORKER_MODES = ("worker", "worker-meet")


def _mode(seat):
    # Unmarked digests may retain an actual signed paired-operator route.
    return next((mode for mode in _WORKER_MODES if seat.startswith(mode + ":")), "")


def _connection(mode, route=None):
    if mode == "worker":
        return ""  # The worker's own connection never needs a paired host.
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
            or db.execute("SELECT 1 FROM org_arrivals WHERE member=%s AND state='placed' AND id!=%s",
                          (actor, row["id"])).fetchone()
            or db.execute("SELECT 1 FROM org_reading WHERE member_id=%s", (actor,)).fetchone()):
        return ""
    try:
        path = org_roster._lineage(db, actor)
    except ValueError:
        return ""
    changes = dict(db.execute("""SELECT actor,revision FROM org_peer_positions
        WHERE actor = ANY(%s)""", ([p["id"] for p in path],)))
    chain = [(p["id"], p["rank"], p["role"], p["sector"], p["created_at"], changes.get(p["id"], 0))
             for p in path]
    fields = [row["batch"], row["reference"], row["identity"], row["public_key"], chain]
    if route:
        # Keep legacy grants byte-for-byte. A new payer, unavailable connection
        # or return to vault funding cannot inherit consent to another route.
        fields.append(route)
    return mode + ":" + digest([mode, fields]) if mode else digest(fields)


def _approved(db, row, data, operator):
    from . import org_arrivals
    space = wire._public(org_arrivals._signer(db))
    expected = wire._voice_terms(space, row["identity"], row["public_key"], row["reference"],
                                 row["member"], data["scope"], data["revision"],
                                 worker=data.get("worker", False), meet=data.get("meet", False))
    fields = wire._verify(operator, b"live-operator", data["approval"])
    if digest(fields) != digest(expected):
        raise store.Conflict("Check the operator approval for this worker.")


def exchange(db, now, row, data, state, *, deployment):
    """Only org_arrivals' verified signer can approve its own current placement."""
    if row["sponsor"]:
        raise ValueError("Use the original independent worker.")
    if set(data) == {"ticket"} or set(data) == {"ticket","observer"} and data["observer"] is True:
        from . import cloud_operator_live
        return cloud_operator_live.receipt(db, row, data["ticket"],observer=data.get("observer",False),deployment=deployment)
    options = {}
    if "studio" in data:
        raise ValueError("Choose a worker-owned provider connection.")
    if "worker" in data or "meet" in data:
        if data.get("worker") is not True or type(data.get("meet")) is not bool:
            raise ValueError("Choose worker voice before adding Meet.")
        options = dict(worker=True, meet=data["meet"])
    writing = not wire.voice_status(data)
    if state != "placed":
        if writing:
            raise store.Conflict("Check your current placement before changing shared voice.")
        return dict(state="pending" if state == "submitted" else "left", enabled=False,
                    available=False, revision=0, scope="", **options)
    previous = db.execute("SELECT revision,seat FROM org_voice_grants WHERE applicant=%s",
                          (row["id"],)).fetchone()
    revision, saved = previous or (0, "")
    # A plain status read describes the existing grant. A different route
    # requires its own scope and a new explicit decision at this revision.
    mode = "worker-meet" if options.get("meet") else "worker" if options else ""
    # Revocation may use the current signed route without selecting it anew.
    plain_withdrawal = data.get("enabled") is False and not options
    if (not data or plain_withdrawal) and (mode := _mode(saved)):
        options = dict(worker=True, meet=mode == "worker-meet")
    route = _connection(mode)
    operator = ""
    if route and route != "unavailable":
        from . import cloud_operator_live
        operator = cloud_operator_live.operator()
    seat = _seat(db, row, route, mode)
    scope = digest(["voice", deployment, seat, row["reference"]])
    available = bool(seat and _offered(deployment) and (mode=="worker" or operator))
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
            db.execute("""INSERT INTO org_voice_grants VALUES(%s,%s,%s) ON CONFLICT(applicant)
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
        JOIN org_voice_grants g ON g.applicant=a.id WHERE member=%s AND state='placed' AND sponsor=''
        AND g.seat!=''""", (actor,)).fetchone()
    if not row:
        return None
    mode = _mode(row["seat"])
    if meeting and mode == "worker":
        return None
    route = _connection(mode, route)
    if route != "unavailable" and (mode=="worker" or route) and row["seat"] == _seat(db, row, route, mode):
        return row, mode, route


def _grant(db, actor, deployment, *, route=None, meeting=False):
    active = _active(db, actor, deployment, route=route, meeting=meeting)
    if active:
        return active[0]["id"], active[0]["revision"]


def event_grant(db, placed):
    """Recheck the recipient's current voice consent for a signed Calendar observation."""
    if os.getenv("STUDIO_SHARED_VOICE")!="1":
        return None
    g=db.execute("SELECT revision,seat FROM org_voice_grants WHERE applicant=%s",(placed["id"],)).fetchone()
    if not g or not g["seat"]:
        return None
    mode=_mode(g["seat"])
    route=_connection(mode)
    if mode!="worker" and route and route!="unavailable" and g["seat"]==_seat(db,placed,route,mode):
        return placed["id"],g["revision"]


def worker(db, actor, deployment, *, meeting=False):
    """Only the placed signer's current worker-owned voice consent."""
    active = _active(db, actor, deployment, meeting=meeting)
    return bool(active and active[1] in _WORKER_MODES)


def funding(db, actor, service, *, meeting=False):
    """Local selection for a placed independent worker. Never probe a host or key here."""
    config = getattr(service, "config", None)
    active = _active(db, actor, getattr(config, "deployment", ""), meeting=meeting)
    if not active:
        return ""
    row, mode, route = active
    if not meeting:
        # A private call requires its own outbound worker session. Paired
        # SSH approval remains a valid Meet transport, not an audio fallback.
        return "operator" if mode else ""
    if not route:
        return ""
    from . import cloud_operator_live
    return "operator" if cloud_operator_live.available(db, row, service) else ""


def permitted(db, actor, deployment, *, meeting=False):
    return bool(_grant(db, actor, deployment, meeting=meeting))


def meet_view(db, actor, now, deployment, *, own=False):
    """Owner status is read-only; only the actor sees its attendance choices."""
    visit = org_attendance.view(db, actor, now)
    if visit:
        if not own:
            visit.pop("actions",None)
        elif not permitted(db, actor, deployment, meeting=True):
            visit["actions"] = [action for action in visit["actions"] if action == "leave"]
    return visit


def require(db, actor, deployment, *, meeting=False):
    pin = _grant(db, actor, deployment, meeting=meeting)
    if not pin:
        raise ValueError("This independent worker has no approved voice connection.")
    return pin


def install(db):
    """Install current consent and immutable call receipt bindings at bootstrap."""
    db.execute("""CREATE TABLE IF NOT EXISTS org_voice_grants(
        applicant BIGINT PRIMARY KEY REFERENCES org_arrivals(id),
        revision BIGINT NOT NULL, seat TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_voice_call_grants(
        call BIGINT PRIMARY KEY REFERENCES org_calls(id),
        applicant BIGINT NOT NULL REFERENCES org_arrivals(id), revision BIGINT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_operator_voice_calls(
        call BIGINT PRIMARY KEY REFERENCES org_calls(id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_private_voice_calls(
        call BIGINT PRIMARY KEY REFERENCES org_calls(id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_meet_contacts(
        call BIGINT PRIMARY KEY REFERENCES org_calls(id), proof TEXT NOT NULL)""")


def bind(db, call, pin, *, operator=False, private_transcript=False):
    if private_transcript and not (pin and operator):
        raise ValueError("Private transcript custody requires the worker's own call.")
    if pin:
        db.execute("INSERT INTO org_voice_call_grants VALUES(%s,%s,%s)", (call, *pin))
        if operator:
            db.execute("INSERT INTO org_operator_voice_calls VALUES(%s)", (call,))
        if private_transcript:
            db.execute("INSERT INTO org_private_voice_calls VALUES(%s)",(call,))


def operator_call(db,call):
    return bool(org_peer_access.installed(db,"org_operator_voice_calls") and db.execute(
        "SELECT 1 FROM org_operator_voice_calls WHERE call=%s",(call["id"],)).fetchone())


def private_transcript(db,call):
    """Immutable admission choice, even after withdrawal or route changes.

    The existing Meet channel is itself a private external audience, regardless
    of payer. Also refuse new speech on older Meet tickets after upgrade.
    """
    return call["channel"]=="Meet" or bool(org_peer_access.installed(db,"org_private_voice_calls") and db.execute(
        "SELECT 1 FROM org_private_voice_calls WHERE call=%s",(call["id"],)).fetchone())


def pinned(db, call):
    if org_peer_access.installed(db, "org_voice_call_grants"):
        row = db.execute("SELECT applicant,revision FROM org_voice_call_grants WHERE call=%s",
                         (call["id"],)).fetchone()
        if row:
            return tuple(row)


def current(db, call, deployment):
    return _current(db, call, deployment, pinned(db, call))


def _current(db, call, deployment, pin):
    if pin:
        return call["deployment"] == deployment and pin == _grant(
            db, call["actor"], deployment, meeting=call["channel"] == "Meet")
    return call["actor"] not in org_arrival_mail.external(db,[call["actor"]])


def connected_call(db, call, deployment, pin):
    """Check a call and its original grant read together in this transaction."""
    from . import org_appearance
    return _current(db, call, deployment, pin) and org_appearance.call_current(db, call)


def connected(db, ticket, deployment):
    """Recheck the original grant even during silence or an awaited DM send."""
    if not (org_peer_access.installed(db,"org_voice_call_grants")
            or org_peer_access.installed(db,"org_call_appearance")):
        return True
    call = db.execute("SELECT * FROM org_calls WHERE ticket=%s", (ticket,)).fetchone()
    return bool(call and connected_call(db, call, deployment, pinned(db, call)))
