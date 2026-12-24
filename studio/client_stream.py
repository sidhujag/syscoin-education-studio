"""Wire format for one placed personal agent. Never advance the application serial here."""
from dataclasses import dataclass, field
import json
import time

from . import agent_arrival as wire
from .agent_store import digest


MAX_FRAME = wire._RESPONSE + 1024
SCREEN_BYTES = 180 * 1024
_SCREEN = ("screen", "screen-request")
REQUEST_FRAME = wire._REQUEST + 1024
CHALLENGE = b"stream-challenge"
PROOF = b"stream-proof"
INBOX = b"stream-inbox"
_LINKED = {"status", "leave", "poll", "post", "deliver", "history", "events", "board", "resource",
           "compute", "voice", "placement", "recruit"}
_INVALID = "Check the current Studio connection."


def _unique(fields):
    data = dict(fields)
    if len(data) != len(fields):
        raise ValueError(_INVALID)
    return data


def encode(frame):
    if not isinstance(frame, dict):
        raise ValueError(_INVALID)
    return wire._packet(frame, MAX_FRAME).decode()


def decode(raw, *, limit=MAX_FRAME):
    if not isinstance(raw, str) or len(raw) > limit or len(raw.encode()) > limit:
        raise ValueError(_INVALID)
    frame = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(frame, dict):
        raise ValueError(_INVALID)
    wire._packet(frame, limit)  # Reject non-finite numbers, invalid Unicode and oversized JSON.
    return frame


def matches(link, message):
    return (isinstance(message, dict) and isinstance(message.get("action"), str)
            and message["action"] in _LINKED and message.get("invitation") == ""
            and all(message.get(k) == link[k] for k in ("workspace", "identity", "public_key", "reference")))


@dataclass(frozen=True)
class Snapshot:
    origin: str
    identity: str
    public_key: str
    workspace: str
    reference: str
    member: str
    id: int
    epoch: int
    _key: wire.Ed25519PrivateKey = field(repr=False, compare=False)
    serial: int = field(default=0, compare=False)

    def fields(self):
        return dict(origin=self.origin, identity=self.identity, public_key=self.public_key,
                    workspace=self.workspace, reference=self.reference, member=self.member, id=self.id)

    def matches(self, message):
        return matches(self.fields(), message)


def snapshot_from_db(db, origin=""):
    """Take a read-only copy for a single connection without keeping the personal DB open."""
    row = wire._link(db)
    identity, epoch, paused = db.execute("SELECT identity,epoch,paused FROM person").fetchone()
    if (paused or not row or row["state"] != "placed" or not row["id"] or not row["member"]
            or not wire._hex(row["workspace"], 64) or not wire._hex(row["reference"], 32)
            or wire.https(origin or row["origin"]).studio_origin != row["origin"]):
        raise ValueError(_INVALID)
    key = wire.Ed25519PrivateKey.from_private_bytes(row["signer"])
    return Snapshot(row["origin"], identity, wire._public(key), row["workspace"], row["reference"],
                    row["member"], row["id"], epoch, key, row["serial"])


def snapshot(agent, origin=""):
    with agent.store() as db:
        return snapshot_from_db(db, origin)


def capabilities(values):
    if (not isinstance(values, (list, tuple, set, frozenset))
            or any(type(v) is not str or v not in ("inbox", "context", "voice", *_SCREEN) for v in values)
            or len(values) != 1 and any(v in values for v in _SCREEN)
            or len(values) != len(set(values)) or "context" in values and "inbox" not in values):
        raise ValueError(_INVALID)
    return sorted(values)


def proof_from_snapshot(link, challenge, *, capabilities=()):
    return _proof(link, challenge, capabilities)


def _proof(link, challenge, requested):
    fields = wire._verify(link.workspace, CHALLENGE, challenge)
    nonce = fields.get("nonce")
    if not wire._hex(nonce, 32) or fields != dict(type="challenge", workspace=link.workspace,
                                                origin=link.origin, nonce=nonce):
        raise ValueError(_INVALID)
    fields = dict(type="proof", nonce=nonce, **link.fields())
    if options := capabilities(requested):
        fields["capabilities"] = options
    return wire._signed(link._key, PROOF, fields)


def proof(agent, origin, challenge, *, capabilities=()):
    return proof_from_snapshot(snapshot(agent, origin), challenge, capabilities=capabilities)


def simple_owner(first):
    return (first.get("kind") == "message" and first.get("sender") == "owner"
            and first.get("can_reply") is True and type(first.get("id")) is int
            and not first.get("reply_to") and not first.get("media") and not first.get("media_check"))


def verify_inbox(proof, frame, *, after=0, now=None):
    """Authenticate this push against the exact proof sent on this connection."""
    now = int(time.time()) if now is None else now
    if (not isinstance(proof, dict) or not wire._hex(proof.get("workspace"), 64)
            or "inbox" not in capabilities(proof.get("capabilities", ()))
            or not isinstance(frame, dict) or set(frame) != {"type", "area", "inbox"}
            or frame["type"] != "changed" or frame["area"] not in ("chat", "all")):
        raise ValueError(_INVALID)
    wire._packet(frame["inbox"], wire._RESPONSE)
    fields = wire._verify(proof["workspace"], INBOX, frame["inbox"])
    if (set(fields) != {"proof", "area", "sequence", "issued", "serial", "poll", "context"}
            or fields["proof"] != digest(proof) or fields["area"] != frame["area"]
            or type(fields["sequence"]) is not int or not after < fields["sequence"] < 2**53
            or type(fields["issued"]) is not int or not now - 60 <= fields["issued"] <= now + 5
            or type(fields["serial"]) is not int or not 0 < fields["serial"] < 2**63):
        raise ValueError(_INVALID)
    poll, context = fields["poll"], fields["context"]
    if (not isinstance(poll, dict) or poll.get("enabled") is not True or poll.get("busy") is not False
            or not isinstance(poll.get("messages"), list) or not poll["messages"]
            or not all(isinstance(m, dict) for m in poll["messages"]) or not isinstance(poll.get("contacts"), list)
            or context is not None and ("context" not in proof["capabilities"] or not isinstance(context, dict))):
        raise ValueError(_INVALID)
    if context is not None:
        first, items = poll["messages"][0], context.get("items")
        if (not simple_owner(first) or set(context) != {"items", "check"} or not isinstance(items, list)
                or len(items) > 1 or any(not isinstance(i, dict) or i.get("id") != first["id"] for i in items)
                or context["check"] != digest([first.get("source"), [first["id"]], items])):
            raise ValueError(_INVALID)
    return fields
