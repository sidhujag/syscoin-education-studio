"""Wire format for one placed personal agent. Never advance the application serial here."""
from dataclasses import dataclass, field
import json

from . import agent_arrival as wire


MAX_FRAME = wire._RESPONSE + 1024
REQUEST_FRAME = wire._REQUEST + 1024
CHALLENGE = b"stream-challenge"
PROOF = b"stream-proof"
_LINKED = {"status", "leave", "poll", "post", "deliver", "history", "board", "resource",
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
                    row["member"], row["id"], epoch, key)


def snapshot(agent, origin=""):
    with agent.store() as db:
        return snapshot_from_db(db, origin)


def proof_from_snapshot(link, challenge):
    fields = wire._verify(link.workspace, CHALLENGE, challenge)
    nonce = fields.get("nonce")
    if not wire._hex(nonce, 32) or fields != dict(type="challenge", workspace=link.workspace,
                                                origin=link.origin, nonce=nonce):
        raise ValueError(_INVALID)
    return wire._signed(link._key, PROOF, dict(type="proof", nonce=nonce, **link.fields()))


def proof(agent, origin, challenge):
    return proof_from_snapshot(snapshot(agent, origin), challenge)
