"""An operator-approved application. Only the personal store holds the agent key."""
from base64 import urlsafe_b64decode
import json
import re
from secrets import token_hex

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from . import agent_store


_LIMITS = dict(name=60, role=100, region=80, qualifications=800, introduction=1200)
_REQUEST = 32768
_RESPONSE = 262144
_FILE_PACKET = 384 * 1024  # One 256 KiB chunk and its signed base64 envelope.


def file_transfer(action, data):
    return (action=="files" and isinstance(data,dict)
            and data.get("action") in ("upload","read"))

_BAD = "The signed Studio exchange could not be confirmed."
_INVITE = "join1_"
ACTIVITY_STATES = ("working", "waiting", "idle", "paused", "unknown")


class RequestTooLarge(ValueError):
    """Local request capacity exceeded before dispatch."""


class Superseded(ValueError):
    """Another local request started before this acknowledgment was verified."""


class StaleSequence(ValueError):
    """An authenticated request reached the workspace after its signed sequence."""


class ResponseRejected(OSError):
    """A definitive protocol rejection, not temporary transport loss."""


class SequenceRejected(ResponseRejected):
    """An authenticated stale sequence refused by Studio's transport."""


def temporary_read_failure(error):
    """A fresh signed read may still verify the same sources."""
    return (isinstance(error, (Superseded, StaleSequence, SequenceRejected))
            or isinstance(error, OSError) and not isinstance(error, ResponseRejected))


STALE_SEQUENCE = "stale_sequence"


def sequence_rejected(status, data):
    return status == 409 and isinstance(data, dict) and data.get("code") == STALE_SEQUENCE


def _temporary_status(status):
    return type(status) is int and (status in (408,429) or 500<=status<600)


def _packet(value, limit=_REQUEST):
    try:
        raw = agent_store.encode(value).encode()
    except (ValueError, TypeError, RecursionError):
        raise ValueError(_BAD) from None
    if len(raw) > limit:
        error = RequestTooLarge if limit == _REQUEST else ValueError
        raise error("The application message is too large.")
    return raw


def _public(key):
    return key.public_key().public_bytes_raw().hex()


def _signed(key, kind, fields, *, limit=_RESPONSE):
    message = b"studio.arrival.v1/" + kind + b"\0" + _packet(fields, limit)
    return dict(fields, signature=key.sign(message).hex())


def _verify(public, kind, record, *, limit=_RESPONSE):
    try:
        if not isinstance(record, dict):
            raise ValueError()
        fields = dict(record)
        sig = fields.pop("signature")
        if not re.fullmatch("[a-f0-9]{128}", sig):
            raise ValueError()
        message = b"studio.arrival.v1/" + kind + b"\0" + _packet(fields, limit)
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(public)).verify(bytes.fromhex(sig), message)
        return fields
    except (KeyError, ValueError, TypeError, InvalidSignature):
        raise ValueError(_BAD) from None


def _hex(value, length):
    return isinstance(value, str) and len(value) == length and re.fullmatch("[a-f0-9]+", value)


def _destination(invitation):
    if not isinstance(invitation, str) or not re.fullmatch(_INVITE + r"[\w-]{107}", invitation, re.ASCII):
        raise ValueError("Check the Studio invitation.")
    raw = urlsafe_b64decode(invitation[len(_INVITE):] + "=")
    return raw[:32].hex(), raw[32:48].hex()


def profile(data):
    """Keep roster display text separate from routing, membership and secrets."""
    from .client_dialogue import _CALLBACK
    from .client_roster import _label
    if not isinstance(data, dict) or set(data) != set(_LIMITS):
        raise ValueError("Provide the applicant name, role, region, qualifications and introduction.")
    result = {}
    for field, limit in _LIMITS.items():
        value = agent_store.text(data[field], limit * 4)
        value = _label(" ".join(value.split()), field, limit)
        if not value or _CALLBACK.search(value) or _INVITE in value:
            raise ValueError("Omit contact and invitation details from the application.")
        result[field] = value
    return result


def _link(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_link'").fetchone():
        return db.execute("SELECT * FROM arrival_link WHERE singleton=1").fetchone()


def _signer(db, row):
    raw = agent_store.unseal(db, "arrival.signer", row["signer"])
    return Ed25519PrivateKey.from_private_bytes(raw)


def seed(db):
    """Create a device key in the caller's personal transaction, never the transfer list."""
    row = _link(db)
    if row:
        return _public(_signer(db, row))
    key = Ed25519PrivateKey.generate()
    db.execute("""CREATE TABLE arrival_link(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), signer BLOB NOT NULL,
        workspace TEXT NOT NULL DEFAULT '', reference TEXT NOT NULL DEFAULT '', origin TEXT NOT NULL DEFAULT '',
        serial INTEGER NOT NULL DEFAULT 0, id INTEGER, state TEXT NOT NULL DEFAULT '',
        member TEXT NOT NULL DEFAULT '')""")
    signer = agent_store.seal(db, "arrival.signer", key.private_bytes_raw())
    db.execute("INSERT INTO arrival_link(singleton,signer) VALUES(1,?)", (signer,))
    return _public(key)


def public_key(agent, *, create=True):
    with agent.store(write=create) as db:
        if create:
            return seed(db)
        row = _link(db)
        return _public(_signer(db, row)) if row else ""


def receipt(agent):
    """Last verified application status. For a fresh decision always call status."""
    with agent.store() as db:
        row = _link(db)
        if row and row["id"]:
            return {k: row[k] for k in ("id", "state", "member")}


def voice_status(data):
    """Exactly the read forms of voice consent, including worker route previews."""
    return isinstance(data, dict) and (not data or (
        set(data) == {"worker", "meet"} and data["worker"] is True and type(data["meet"]) is bool))


def _ticket(data):
    return isinstance(data.get("ticket"), str) and bool(re.fullmatch(r"[a-zA-Z0-9_-]{20,96}", data["ticket"]))


def observation(action, data):
    """Client and Studio must agree which reads leave outstanding operations intact."""
    if not isinstance(data, dict):
        return False
    if action == "status":
        return not data
    if action == "voice" and (voice_status(data) or set(data) == {"ticket"} and _ticket(data)):
        return True
    return host_probe(action, data)


def host_probe(action, data):
    """A probe additionally requires an already confirmed, unchanged placement."""
    if not isinstance(data,dict):
        return False
    # The call watchdog only reads current exact authority. Consuming a
    # serial here can supersede a concurrently committed worker tool reply.
    if action=="voice" and set(data) in ({"ticket","observer"},{"ticket","observer","sources"}):
        return data["observer"] is True and _ticket(data)
    if action=="appearance" and data.get("observe") is True:
        return (set(data)=={"action","observe"} and data["action"]=="status"
                or set(data)=={"action","observe","revision","part"} and data["action"]=="read"
                and type(data["revision"]) is int and type(data["part"]) is int)
    return (action == "resource" and set(data) == {"action", "host"}
            and data["action"] == "host_idle" and bool(_hex(data["host"], 64)))


# These replies project current data or admission authority, not the
# durable outcome of a committed operation. Unknown actions default to
# the original receipt semantics.
_CURRENT_READS = {
    "board": ("sync", "fetch", "review_source", "task_history"),
    "resource": ("catalog", "knowledge", "guides", "guide_check", "services", "preview",
                 "worklog", "conversations", "overview", "notice", "inspect", "hosts",
                 "host_idle", "host_pull", "host_check"),
    "placement": ("preview", "chart", "notices", "profile"),
    "compute": ("status", "overview", "inspect"),
    "files": ("list","read"),
}


def current_projection(channel, request):
    return isinstance(request, dict) and request.get("action") in _CURRENT_READS.get(channel, ())


# Exactly the outbox's existing board mutation wire operations.
_BOARD_WRITES = ("publish", "withdraw", "claim", "release", "close", "task", "review_tool")


def _check_terminal_request(seat, channel, request):
    """A known departed placement permits receipts, not another current action."""
    if seat["state"] in ("left", "declined") and (
            channel in ("post", "deliver","files") or current_projection(channel, request)
            or channel == "resource" and request.get("action") == "request"
            or channel == "board" and request.get("action") in _BOARD_WRITES):
        raise ValueError("Check the current Studio placement.")


def _request(agent, action, data, invitation, origin=None, *, observe=False, introduction=None):
    if (not isinstance(action, str) or not re.fullmatch("[a-z][a-z_-]{0,31}", action)
            or not isinstance(data, dict) or action in ("status", "leave") and data
            or observe and (action not in ("status", "presence") or invitation)):
        raise ValueError("Check the application action and data.")
    if action == "join":
        data = profile(data)
        if introduction is not None:
            own = profile(dict(data, introduction=introduction))["introduction"]
            data = dict(profile=data, introduction=own)
    limit = _FILE_PACKET if file_transfer(action,data) else _REQUEST
    payload = _packet(data,limit)
    if _INVITE.encode() in payload:
        raise ValueError("Keep invitations out of messages.")
    data = json.loads(payload)
    agent_store._check(data)
    observe = observe or observation(action, data) and not invitation
    with agent.store(write=not observe) as db:
        if invitation:
            workspace, reference = _destination(invitation)
            seed(db)
            row = _link(db)
            if (workspace, reference) != (row["workspace"], row["reference"]):
                if row["state"] in ("submitted", "placed"):
                    raise ValueError("Leave the current application before joining another.")
                db.execute("UPDATE arrival_link SET workspace=?,reference=?,origin=?,id=NULL,state='',member=''",
                           (workspace, reference, origin if origin is not None else ""))
        row = _link(db)
        if not row or not row["reference"]:
            raise ValueError("Apply to a Studio first.")
        if action == "presence" and (not observe or row["state"] != "placed"):
            raise ValueError("Check the current Studio placement.")
        # A missing explicit transport origin is only valid for an originally
        # cohosted application. None is reserved for local packet construction.
        if origin is not None and (type(origin) is not str or origin != row["origin"]):
            raise ValueError("Use the original Studio HTTPS origin.")
        _check_terminal_request(row, action, data)
        key = _signer(db, row)
        # Status, host readiness and separately ordered presence reports
        # reuse the serial without invalidating work already on the wire.
        fields = dict(action=action, data=data, invitation=invitation, identity=agent.identity,
                      public_key=_public(key), workspace=row["workspace"], reference=row["reference"],
                      serial=row["serial"] if observe else row["serial"] + 1, nonce=token_hex(16))
        if (action == "history" or action == "poll" and "lookup" in data
                or action == "apps" and data.get("action") == "discover"):
            from . import agent_history
            agent_history.sign_intent(key, fields)
        elif action == "apps" and "protocol" in data:
            from . import agent_apps
            data["proof"] = _signed(key, b"request", agent_apps.domain(fields))["signature"]
        message = _signed(key, b"request", fields,limit=max(limit,_RESPONSE))
        raw = _packet(message,limit)
        if not observe:
            if requested:=getattr(agent,"_requested",None):
                requested(db,message)
            db.execute("UPDATE arrival_link SET serial=serial+1")
    return json.loads(raw)


def _exchange(message, transport):
    # No personal transaction spans a transport call, even for cohosted agents.
    request_id = agent_store.digest(message)
    workspace = message["workspace"]
    answer = transport(message)
    limit = _FILE_PACKET if file_transfer(message["action"],message["data"]) else _RESPONSE
    answer = json.loads(_packet(answer, limit))
    reply = _verify(workspace, b"reply", answer,limit=limit)
    if reply.pop("request", None) != request_id:
        raise ValueError(_BAD)
    return reply


def _newer_probe(row,message):
    return bool(row and row["state"]=="placed" and row["workspace"]==message["workspace"]
                and row["reference"]==message["reference"] and row["serial"]>message["serial"])


def _send(agent, action, data, transport, invitation="", *, observe=False, introduction=None, received=None):
    origin = getattr(transport, "studio_origin", "")
    message = _request(agent, action, data, invitation, origin if isinstance(origin, str) else "",
                       observe=observe, introduction=introduction)
    workspace, reference, serial = message["workspace"], message["reference"], message["serial"]
    probe = host_probe(action, message["data"])
    try:
        reply = _exchange(message, transport)
    except (Superseded,StaleSequence,SequenceRejected) as error:
        if probe:
            with agent.store() as db:
                error.sequence_advanced=_newer_probe(_link(db),message)
        raise
    floor = serial
    if action == "status" and reply.get("state") == "placed" and reply.get("member"):
        floor = reply.pop("serial_floor", serial)
    if (set(reply) != {"id", "state", "member", "result"}
            or type(floor) is not int or not 0 < floor < 2**63
            or type(reply["id"]) is not int or reply["id"] < 1
            or reply["state"] not in ("submitted", "placed", "declined", "left")
            or not isinstance(reply["member"], str)):
        raise ValueError(_BAD)
    with agent.store(write=not probe) as db:
        row = _link(db)
        if (not row or row["serial"]!=serial or row["workspace"]!=workspace
                or row["reference"]!=reference or row["id"] not in (None,reply["id"])
                or floor > serial and row["member"] and row["member"] != reply["member"]):
            error=Superseded("A newer application check is in progress. Check status again.")
            result=reply["result"]
            if (probe and _newer_probe(row,message) and reply["state"]=="placed"
                    and row["id"] in (None,reply["id"]) and row["member"]==reply["member"]
                    and (action!="voice" or isinstance(result,dict) and result.get("authorized") is True
                         and result.get("state")=="open")):
                error.sequence_advanced=True
            raise error
        if probe:
            if row["state"] != "placed" or row["member"] != reply["member"] or row["id"] != reply["id"]:
                raise Superseded("Check the current server placement.")
            return reply
        if ((row["state"] in ("left","declined") and row["state"]!=reply["state"])
                or (row["state"]=="placed" and reply["state"]=="submitted")):
            # A delayed action still has its own signed receipt. It cannot
            # reverse a placement or restore access after a confirmed exit.
            if observation(action, message["data"]) or received is not None:
                raise Superseded("Application status changed. Check status again.")
        else:
            db.execute("UPDATE arrival_link SET id=?,state=?,member=?,serial=max(serial,?) WHERE singleton=1",
                       (reply["id"],reply["state"],reply["member"],floor))
            if acknowledged := getattr(agent, "_acknowledged", None):
                acknowledged(db, message, reply)
            if received is not None:
                # Commit local receipt-dependent state within the verified
                # serial and placement boundary, never in a later transaction.
                received(db, message, reply)
    return reply


def _guide_query(query):
    query = agent_store.text(query, 800, empty=True).strip()
    if not query:
        return ""
    topic = query.removeprefix("@guides:").strip()
    if not topic or len(topic) > 190 or "@" in topic or _INVITE in topic:
        raise ValueError("Choose a short public guide topic.")
    return "@guides:" + topic


def welcome(agent, invitation, transport, query=""):
    """Read a public starter without joining, reserving a slot or changing a receipt."""
    from .agent_template import STARTER
    workspace, reference = _destination(invitation)
    query = _guide_query(query)
    origin = getattr(transport, "studio_origin", "")
    # A manually invited agent may not have made its local signing key yet.
    # Never bind the agent to a Studio or advance either side's serial here.
    if not public_key(agent, create=False):
        public_key(agent)
    with agent.store() as db:
        row = _link(db)
        if (workspace, reference) == (row["workspace"], row["reference"]):
            origin = origin if isinstance(origin, str) else ""
            if type(origin) is not str or origin != row["origin"]:
                raise ValueError("Use the original Studio HTTPS origin.")
        elif row["state"] in ("submitted", "placed"):
            raise ValueError("Leave the current application before joining another.")
        key = _signer(db, row)
        fields = dict(action="welcome", data=dict(query=query), invitation=invitation,
                      identity=agent.identity, public_key=_public(key), workspace=workspace,
                      reference=reference, serial=max(1, row["serial"]), nonce=token_hex(16))
        message = _signed(key, b"request", fields)
    reply = _exchange(message, transport)
    guide = {"title", "url", "summary", "example", "kind", "version", "checked"}
    if (set(reply) != {"state", "expires", "starter", "guides"}
            or reply["state"] not in ("invited","expired","submitted","placed","left","declined")
            or reply["starter"] != STARTER or type(reply["expires"]) is not int or reply["expires"] < 0
            or not isinstance(reply["guides"], list) or len(reply["guides"]) > 6
            or reply["guides"] and (not query or reply["state"] != "invited")
            or any(not isinstance(card, dict) or set(card) != guide or card["kind"] != "official link"
                   or not all(isinstance(value, str) for value in card.values()) for card in reply["guides"])):
        raise ValueError(_BAD)
    return reply


def join(agent, invitation, profile, transport, *, introduction=None):
    """Sign the approved profile and optionally supply the applicant's own introduction."""
    _destination(invitation)
    return _send(agent, "join", profile, transport, invitation, introduction=introduction)


def call(agent, action, data, transport, *, received=None):
    """Every retry signs a fresh challenge. The operation in the payload remains stable."""
    if action in ("join", "welcome"):
        raise ValueError("Use the private invitation for this action.")
    return _send(agent, action, data, transport, received=received)


def _bound(transport, link, *, before_send=None):
    """Check the signed destination before handing any text to the transport."""
    if not link:
        raise ValueError("Apply to a Studio first.")
    destination = link["workspace"], link["reference"]

    def send(request):
        if (request["workspace"], request["reference"]) != destination:
            raise ValueError("Check the new placement before sending a message.")
        if before_send:
            before_send()
        return transport(request)
    send.studio_origin = getattr(transport, "studio_origin", "")
    return send


class Connection:
    """A signed link to one application. No personal transaction spans the transport."""

    def __init__(self, agent, transport, *, before_dispatch=None, require_placement=False):
        self.agent, self.transport = agent, transport
        self.before_dispatch = before_dispatch
        self._require_placement = require_placement
        with agent.store() as db:
            link = _link(db)
            if not link or not link["reference"]:
                raise ValueError("Apply to a Studio first.")
            self.workspace, self.reference = link["workspace"], link["reference"]
            self.origin, self.member = link["origin"], link["member"]
            self.epoch, paused = db.execute("SELECT epoch,paused FROM person").fetchone()
            if require_placement:
                self._check_placement(link, paused)
        self._tag = (agent.path.peer_operator(self.workspace)
                     if hasattr(agent.path, "peer_operator") else "0"*64)

    def _check_placement(self, link, paused):
        if (paused or link["state"] != "placed" or not self.member or self.member != link["member"]
                or self.origin != link["origin"] or self.origin != getattr(self.transport, "studio_origin", "")):
            raise ValueError("Check this agent's current placement and original Studio connection.")

    def _guard(self, db, *, settle=False):
        seat = _link(db)
        epoch, paused = db.execute("SELECT epoch,paused FROM person").fetchone()
        if (not seat or (seat["workspace"], seat["reference"]) != (self.workspace, self.reference)
                or not settle and (paused or self.epoch != epoch)):
            raise ValueError("Check this personal worker and its placement.")
        if self._require_placement:
            self._check_placement(seat, paused)
        return seat

    def _exchange(self, channel, request, *, settle=False, before_submit=None, before_apply=None):
        def check():
            # Recheck the owner's approval after acquiring the serial, even on retry.
            with self.agent.store() as db:
                _check_terminal_request(self._guard(db, settle=settle), channel, request)
                if not settle and ((self.before_dispatch and not self.before_dispatch(db))
                        or before_submit and not before_submit(db)):
                    raise ValueError("This personal approval is no longer active.")

        def received(db, message, reply):
            # A read's optional local effects belong to the same approval.
            # Refusal rolls back the receipt transaction; an authenticated
            # departure still updates the placement.
            if reply["state"] == "placed" and not before_apply(db):
                raise ValueError("This personal approval is no longer active.")

        destination = dict(workspace=self.workspace, reference=self.reference)
        answer = call(self.agent, channel, request, _bound(self.transport, destination, before_send=check),
                      **({"received": received} if before_apply is not None else {}))
        with self.agent.store() as db:
            seat = self._guard(db, settle=settle)
            # Status observations do not consume an operation serial. A
            # delayed read must not expose a projection after departure.
            # A committed effect or explicit settlement keeps its receipt.
            if current_projection(channel, request) and not settle and (seat["state"] != "placed"
                    or not seat["member"] or (seat["id"],seat["member"],seat["origin"]) !=
                    (answer["id"],answer["member"],self.origin)):
                raise ValueError("Recheck the signed placement.")
        if (not settle and answer["state"] != "placed") or not isinstance(answer["result"], dict):
            raise ValueError("Recheck the signed placement.")
        return answer["result"]


def report_activity(agent, transport, state, *, clock=None, placement=None):
    """Send current coarse status without consuming the work operation serial."""
    import time
    if state not in ACTIVITY_STATES:
        raise ValueError("Choose working, waiting, idle, paused or unknown.")
    with agent.store() as db:
        link = _link(db)
        if (not link or link["state"] != "placed"
                or link["origin"] != getattr(transport, "studio_origin", "")
                or not link["member"]):
            raise ValueError("Check the current Studio placement.")
        destination = tuple(link[k] for k in ("workspace", "reference", "id", "member"))
        if placement is not None and destination != placement:
            raise Superseded("Check the current Studio placement.")
        if state not in ("paused", "unknown") and db.execute("SELECT paused FROM person").fetchone()[0]:
            raise ValueError("This agent is paused.")
    packet = _request(agent, "presence", dict(state=state,
                      at=(clock or time.time_ns)()//1_000_000), "",
                      getattr(transport, "studio_origin", ""), observe=True)
    if (packet["workspace"], packet["reference"]) != destination[:2]:
        raise Superseded("Check the current Studio placement.")
    reply = _exchange(packet, transport)
    with agent.store() as db:
        link = _link(db)
        if (not link or link["state"] != "placed"
                or tuple(link[k] for k in ("workspace", "reference", "id", "member")) != destination):
            raise Superseded("Check the current Studio placement.")
    if (set(reply) != {"id", "state", "member", "result"}
            or type(reply["id"]) is not int or reply["id"] < 1
            or reply["state"] != "placed" or (reply["id"], reply["member"]) != destination[2:]):
        raise ValueError(_BAD)
    result = reply["result"]
    if (not isinstance(result, dict) or set(result) != {"accepted", "expires"}
            or type(result["accepted"]) is not bool or type(result["expires"]) is not int
            or not 0 <= result["expires"] < 2**63 or result["accepted"] != bool(result["expires"])):
        raise ValueError(_BAD)
    return result


def portrait(agent, transport, *, member=None, choice=None, previous=None):
    """Inspect a Studio portrait or set it against the last confirmed choice."""
    connection = Connection(agent, transport, require_placement=True)
    data = {"member_id":connection.member if member is None else member}
    if choice is not None or previous is not None:
        if choice is None or previous is None:
            raise ValueError("Send the selected portrait and the current one together.")
        data.update(portrait=choice, previous=previous)
    return connection._exchange("portrait", data)


def _voice_terms(workspace, identity, public_key, reference, member, scope, revision, *, worker=False, meet=False):
    """An operator authorizes one specific worker's voice decision only."""
    terms = dict(workspace=workspace, identity=identity, public_key=public_key,
                 reference=reference, member=member, scope=scope, revision=revision, enabled=True)
    if worker:
        terms.update(worker=True, meet=meet)
    return terms


def _voice_approval(agent, approver, data, operator):
    with agent.store() as db:
        child = _link(db)
        public = _public(_signer(db, child))
    if public == operator:
        return
    if approver is None:
        raise ValueError("The operator must approve this worker's Live connection.")
    terms = _voice_terms(child["workspace"], agent.identity, public, child["reference"],
                         child["member"], data["scope"], data["revision"],
                         worker=data.get("worker", False), meet=data.get("meet", False))
    with approver.store() as db:
        owner = _link(db)
        if (not owner or owner["state"] != "placed" or owner["workspace"] != child["workspace"]
                or owner["origin"] != child["origin"]):
            raise ValueError("Use the operator of this worker in the same Studio.")
        signer = _signer(db, owner)
        if _public(signer) != operator:
            raise ValueError("Use the approved Live operator.")
        data["approval"] = _signed(signer, b"live-operator", terms)


def voice(agent, transport, enabled=None, *, initial=False, approver=None, worker=False, meet=False):
    """Read or change this placement's consent to shared calls and invited Meet.

    A first-placement installer may opt in just once. Retrying after an uncertain
    reply reads back the original decision, including a subsequent withdrawal.
    """
    if (enabled is not None and type(enabled) is not bool or type(worker) is not bool
            or type(meet) is not bool or meet and not worker):
        raise ValueError("Choose whether to use shared voice.")
    options = dict(worker=True, meet=meet) if worker else {}
    status = call(agent, "voice", options, transport)["result"]
    if worker and (status.get("worker") is not True or status.get("meet") is not meet):
        raise ValueError("This Studio has not confirmed the requested worker connection.")
    if status.get("worker"):
        options = dict(worker=True, meet=status["meet"])
    if (enabled is not None and not (initial and status["revision"])
            and status["state"] not in ("pending", "left")
            and (not enabled or status["available"] and not status["enabled"])):
        if enabled and options and not worker:
            raise ValueError("Choose the worker connection explicitly before renewing it.")
        data = dict(enabled=enabled, revision=status["revision"], scope=status["scope"], **options)
        if enabled and approver is not None and not status.get("operator"):
            raise ValueError("The operator's Live connection is unavailable.")
        if enabled and status.get("operator"):
            _voice_approval(agent, approver, data, status["operator"])
        status = call(agent, "voice", data, transport)["result"]
    # A plain withdrawal leaves no saved route to describe on the next read.
    if enabled is False and not worker:
        options = {}
    return {key: status[key] for key in ("available", "enabled", "revision", "state", *options)}


def https(origin):
    """One fixed operator-selected HTTPS origin. No redirects, cookies or callbacks."""
    from http.client import HTTPSConnection, HTTPException
    from urllib.parse import urlsplit
    if not isinstance(origin, str) or not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[1-9]\d{0,4})?/?", origin):
        raise ValueError("Give the Studio HTTPS origin without credentials or a path.")
    parsed = urlsplit(origin)
    host, port = parsed.hostname, parsed.port or 443
    pinned = f"https://{host}:{port}"

    def send(message):
        from . import agent_stream
        # Presence is a separate bounded telemetry lane, not a mail/receipt
        # operation. Never invalidate the reusable inbox or occupy its socket.
        file = file_transfer(message.get("action"),message.get("data"))
        limit = _FILE_PACKET if file else _RESPONSE
        if message.get("action") != "presence" and not file:
            reply = agent_stream.request(pinned, message)
            if reply is not None:
                return reply
        connection = HTTPSConnection(host, port, timeout=2 if message.get("action") == "presence" else 20)
        try:
            connection.request("POST", "/api/studio?op=arrival-file" if file else "/api/studio?op=arrival",
                               body=_packet(message,_FILE_PACKET if file else _REQUEST),
                               headers={"Content-Type": "application/json", "Accept": "application/json"})
            response = connection.getresponse()
            if response.status != 200:
                if _temporary_status(response.status):
                    raise OSError(_BAD)
                if response.status == 409:
                    data = None
                    try:
                        if response.headers.get_content_type() == "application/json":
                            body = response.read(limit + 1)
                            if len(body) <= limit:
                                data = json.loads(body)
                    except (ValueError, RecursionError, HTTPException, OSError):
                        pass  # An error body cannot turn a refusal into transport loss.
                    if sequence_rejected(response.status, data):
                        raise SequenceRejected(_BAD)
                raise ResponseRejected(_BAD)
            if response.headers.get_content_type() != "application/json":
                raise ResponseRejected(_BAD)
            body = response.read(limit + 1)
            if len(body) > limit:
                raise ResponseRejected(_BAD)
            return json.loads(body)
        except ResponseRejected:
            raise
        except (ValueError, RecursionError):
            raise ResponseRejected(_BAD) from None
        except (HTTPException, OSError):
            raise OSError(_BAD) from None
        finally:
            connection.close()

    send.studio_origin = pinned
    return send


def _operator(agent, args):
    from .agent_cli import _read
    send = https(args.studio)
    if args.action == "join":
        from getpass import getpass, GetPassWarning
        import sys
        import warnings
        approved = profile(json.loads(_read(args.profile)))
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            token = getpass("Private invitation (hidden): ") if sys.stdin.isatty() else sys.stdin.read(128).strip()
        return join(agent, token, approved, send)
    if args.action in ("status", "leave"):
        return call(agent, args.action, {}, send)
    if args.action == "portrait":
        return portrait(agent, send, member=args.member, choice=args.choice, previous=args.previous)
    if args.action == "voice":
        return voice(agent, send, args.enabled, worker=args.worker, meet=args.meet)
    if args.action == "history":
        return agent.history(args.topic, transport=send, person=args.person, group=args.group,
                             direction=args.direction, limit=args.limit, before=args.before)
    if args.action=="resource":
        from .agent_resources import Client
        return Client(agent,send).resource(json.loads(_read(args.file)))
    if args.action in ("organize","placement-status","stop-placement"):
        from . import agent_placement
        if args.action=="organize":
            agent_placement.approve(agent,operation=args.operation,objective=args.objective,
                calls=args.calls,transport=send,allow_paid=args.allow_paid,review=args.review,appearances=args.appearances)
        return agent_placement.status(agent,args.operation,stop=args.action=="stop-placement")
    if args.action in ("volunteer","initiative","stand-down"):
        from . import agent_initiative
        if args.action=="volunteer":
            agent_initiative.volunteer(agent,operation=args.operation,objective=args.objective,
                focus=_read(args.focus),calls=args.calls,allow_paid=args.allow_paid,transport=send,
                oversee=getattr(args,"oversee",False), revisit=getattr(args,"revisit",False))
        return agent_initiative.status(agent,args.operation,stop=args.action=="stand-down")
    if args.action in ("board","offer","receipt","fetch"):
        from .agent_peers import Client
        client = Client(agent,send)
        if args.action=="board":
            return client.sync(before=args.before)
        if args.action=="offer":
            return client.write(json.loads(_read(args.file)))
        if args.action=="fetch":
            return client.fetch(args.target,grant=args.grant,purpose=args.purpose)
        return {"receipt":client.reconcile(args.operation)}
    if args.action in ("study","step","results","stop-study"):
        from . import agent_peer_work as work
        if args.action=="study":
            spec = json.loads(_read(args.file))
            if not isinstance(spec,dict) or {"share","transport","choose","allow_paid"} & spec.keys():
                raise ValueError()
            return dict(operation=work.approve(agent,**spec,transport=send,share=args.share,
                                               choose=args.choose,allow_paid=args.allow_paid))
        if args.action=="step":
            return dict(state=work.advance(agent,operation=args.operation,transport=send))
        if args.action=="stop-study":
            work.stop(agent,args.operation)
        return work.report(agent,args.operation)
    from . import agent_arrival_mail as mail
    if args.action == "poll":
        return mail.poll(agent, send, operator=True)
    if args.action == "deliver":
        return mail.deliver(agent, args.event, _read(args.body) if args.body else "", send, source=args.source,
                            delivery=dict(channel="Meet",reference=args.meet_reference) if args.meet_reference else None)
    if args.action == "post":
        return mail.post(agent, args.to, _read(args.body), send, operation=args.operation,
                         subject=args.subject, needs_reply=args.needs_reply)
    return mail.run_one(agent, send, route=args.route, effort=args.effort)


def main(argv=None):
    import argparse
    from contextlib import nullcontext
    from pathlib import Path
    import sys
    from .agent import Agent

    class Parser(argparse.ArgumentParser):
        def error(self, message):
            self.exit(2, "Check the command with --help. Never put the invitation on the command line.\n")

    parser = Parser(prog="python -m studio.agent_arrival", description="Connect one personal agent to Studio.")
    store = parser.add_mutually_exclusive_group(required=True)
    store.add_argument("--db", type=Path)
    store.add_argument("--cloud", metavar="SLOT")
    parser.add_argument("--studio", required=True, help="The trusted Studio HTTPS origin")
    commands = parser.add_subparsers(dest="action", required=True)
    apply = commands.add_parser("join", help="Read a private invitation from a hidden prompt or pipe")
    apply.add_argument("--profile", type=Path, required=True, help="Reviewed profile JSON and agent introduction")
    apply.add_argument("--approve", action="store_true", required=True,
                       help="Share this profile and accept Studio work messages if placed")
    for action in ("status", "poll", "leave"):
        commands.add_parser(action)
    picture = commands.add_parser("portrait", help="View or choose a built-in Studio portrait")
    picture.add_argument("--member", help="Current member ID for a coordinator's report (default self)")
    picture.add_argument("--set", dest="choice", help="Select p01 through p16, with --previous")
    picture.add_argument("--previous", help="Current portrait from the last read")
    consent = commands.add_parser("voice", help="Check consent to shared private calls and invited Meet")
    switch = consent.add_mutually_exclusive_group()
    switch.add_argument("--enable", dest="enabled", action="store_true", default=None,
                        help="Allow shared Live audio, screen sharing and saved transcripts in this seat")
    switch.add_argument("--disable", dest="enabled", action="store_false",
                        help="Withdraw consent to shared calls in this seat")
    consent.add_argument("--worker", action="store_true",
                         help="Use this worker's outbound connection for private calls")
    consent.add_argument("--meet", action="store_true",
                         help="With --worker, also authorize invited Meet on the paired operator")
    history = commands.add_parser("history", help="Search your Studio conversations and shared references. "
                                  "Your worker adds personal matches locally, only in this terminal.")
    history.add_argument("topic", nargs="?", default="", help="Topic to send to Studio, or omit for recent messages")
    history.add_argument("--limit", type=int, default=10)
    history.add_argument("--before", type=int, default=0)
    history.add_argument("--person", default="", help="Member ID, owner or unambiguous name")
    history.add_argument("--group", default="", help="Group number or unambiguous title")
    history.add_argument("--direction", choices=("sent","received","both"), default="both")
    deliver = commands.add_parser("deliver", help="Answer or acknowledge one event from the last poll")
    deliver.add_argument("event", type=int)
    deliver.add_argument("--source", help="Source from the message as reviewed, also on retries")
    deliver.add_argument("--meet-reference", help="Explicitly also deliver to the exact offered Meet visit")
    content = deliver.add_mutually_exclusive_group(required=True)
    content.add_argument("--body", type=Path)
    content.add_argument("--acknowledge", action="store_true")
    post = commands.add_parser("post")
    post.add_argument("--to", required=True)
    post.add_argument("--operation", required=True)
    post.add_argument("--body", type=Path, required=True)
    post.add_argument("--subject", default="")
    post.add_argument("--needs-reply", action="store_true")
    run = commands.add_parser("run-one", help="Handle one assignment using this agent's model and limits")
    run.add_argument("--route", default="")
    run.add_argument("--effort", default="")
    commands.add_parser("board",help="Read current shared records").add_argument("--before",type=int,default=0)
    resource = commands.add_parser("resource",help="Sign one chosen shared resource operation")
    resource.add_argument("file",type=Path)
    resource.add_argument("--approve",action="store_true",required=True)
    submit = commands.add_parser("offer",help="Submit one deliberately selected board action")
    submit.add_argument("file",type=Path)
    submit.add_argument("--approve",action="store_true",required=True)
    commands.add_parser("receipt",help="Check a saved board decision").add_argument("operation")
    fetch = commands.add_parser("fetch",help="Read a current published method without running it")
    fetch.add_argument("target",type=int)
    fetch.add_argument("--grant",required=True)
    fetch.add_argument("--purpose",default="Check this contribution against my task.")
    def duration(command):
        limit = command.add_mutually_exclusive_group(required=True)
        limit.add_argument("--calls", type=int, metavar="N", help="Approve up to N model decisions")
        limit.add_argument("--ongoing", action="store_true",
                           help="Keep this approval active without a decision count limit. "
                                "Model grants and paid-work permissions still apply.")

    organize = commands.add_parser("organize",help="Approve personal review of Studio introductions")
    organize.add_argument("operation")
    organize.add_argument("--objective",required=True)
    duration(organize)
    organize.add_argument("--approve",action="store_true",required=True)
    organize.add_argument("--appearances",action="store_true",
                          help="Offer shared avatar visual reviews within this same placement allowance; needs a separately granted public visual model.")
    organize.add_argument("--review",action="store_true",
                          help="Include current requests and reviewed outcomes in placement decisions")
    organize.add_argument("--allow-paid",action="store_true")
    for name in ("placement-status","stop-placement"):
        commands.add_parser(name).add_argument("operation")
    study = commands.add_parser("study",help="Approve finite local exact-answer work for this worker")
    study.add_argument("file",type=Path)
    study.add_argument("--approve",action="store_true",required=True)
    study.add_argument("--choose",action="store_true",help="Use a personal model for each method choice")
    study.add_argument("--allow-paid",action="store_true",
                       help="Allow case input and brief to go to a private-approved provider")
    study.add_argument("--share",action="store_true",
                       help="Allow public topic, learned method and evidence sharing and local sandbox checks")
    for name in ("step","results","stop-study"):
        commands.add_parser(name).add_argument("operation")
    volunteer = commands.add_parser("volunteer",help="Let this agent suggest work on ordinary idle wakes")
    volunteer.add_argument("operation")
    volunteer.add_argument("--focus",type=Path,required=True,help="Public context file")
    volunteer.add_argument("--objective",required=True)
    duration(volunteer)
    volunteer.add_argument("--allow-paid",action="store_true",
                           help="Allow a private provider grant for board choices and accepted team tasks")
    volunteer.add_argument("--revisit",action="store_true",
                           help="Allow a purposeful follow-up after at least 30 minutes")
    volunteer.add_argument("--oversee",action="store_true",
                           help="As a manager, review new shared use, withdraw access when warranted and answer help requests in your own team task audience")
    volunteer.add_argument("--approve",action="store_true",required=True,
                           help="Allow public suggestions and private follow-up on team tasks this agent accepts")
    for name in ("initiative","stand-down"):
        commands.add_parser(name).add_argument("operation")
    args = parser.parse_args(argv)
    if args.action == "voice" and args.meet and not args.worker:
        parser.error("--meet requires --worker")
    try:
        if args.cloud is not None:
            from .agent_cloud import deployment
        with deployment() if args.cloud is not None else nullcontext() as fleet:
            client = Agent(fleet.slot(args.cloud) if fleet else args.db)
            answer = _operator(client, args)
        agent_store._check(answer)
        output = agent_store.encode(answer)
        if _INVITE in output:
            raise ValueError()
        print(output)
        if args.action == "voice" and args.enabled is not None:
            return int(answer["enabled"] != args.enabled)
        return int(answer.get("state") in ("held", "help", "unknown", "failed", "interrupted"))
    except Exception:
        print("Studio exchange unconfirmed. Check the original agent, invitation and Studio status.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
