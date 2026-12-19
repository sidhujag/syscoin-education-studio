"""The workspace side of one authenticated application. The caller owns the transaction."""
from base64 import urlsafe_b64encode
from hashlib import sha256
from hmac import compare_digest
import json
import re
from secrets import token_bytes, token_hex

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from . import agent_arrival as wire
from .agent_store import digest, encode, identifier


TTL = 86400
_DENIED = "Check the invitation, application and original agent."
_FIELDS = {"action", "data", "identity", "public_key", "workspace", "reference", "invitation", "serial", "nonce"}
profile = wire.profile


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_arrivals(
        id INTEGER PRIMARY KEY, batch TEXT NOT NULL DEFAULT '', sponsor TEXT NOT NULL DEFAULT '',
        identity TEXT NOT NULL DEFAULT '', public_key TEXT NOT NULL DEFAULT '',
        name TEXT NOT NULL DEFAULT '', role TEXT NOT NULL DEFAULT '', region TEXT NOT NULL DEFAULT '',
        qualifications TEXT NOT NULL DEFAULT '', introduction TEXT NOT NULL DEFAULT '',
        state TEXT NOT NULL DEFAULT 'invited', member TEXT NOT NULL DEFAULT '',
        submitted INTEGER NOT NULL DEFAULT 0, placed INTEGER NOT NULL DEFAULT 0,
        reference TEXT NOT NULL UNIQUE, invite_hash TEXT NOT NULL, expires INTEGER NOT NULL,
        serial INTEGER NOT NULL DEFAULT 0)""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS org_arrival_active
        ON org_arrivals(identity) WHERE identity!='' AND state IN ('submitted','placed')""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_arrival_signer(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), signer BLOB NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_arrival_receipts(
        applicant INTEGER REFERENCES org_arrivals(id), action TEXT, operation TEXT,
        checksum TEXT NOT NULL, result TEXT NOT NULL, PRIMARY KEY(applicant,action,operation))""")
    if not db.execute("SELECT 1 FROM org_arrival_signer").fetchone():
        seed = Ed25519PrivateKey.generate().private_bytes_raw()
        db.execute("INSERT INTO org_arrival_signer VALUES(1,?)", (seed,))


def _signer(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_arrival_signer'").fetchone():
        raise ValueError(_DENIED)
    return Ed25519PrivateKey.from_private_bytes(db.execute("SELECT signer FROM org_arrival_signer").fetchone()[0])


def _hex(value, length):
    return isinstance(value, str) and len(value) == length and re.fullmatch("[a-f0-9]+", value)


def _state(db, row):
    # No former or deleted seat may convey access, even after an older worker's retirement.
    if row["state"] == "placed":
        roster = db.execute("SELECT 1 FROM sqlite_master WHERE name='org_members'").fetchone()
        if not row["member"] or roster and not db.execute(
                "SELECT 1 FROM org_members WHERE id=? AND active=1", (row["member"],)).fetchone():
            return "left"
    return row["state"]


def _available(db, identity, public_key, reference):
    # An archive contains the display identity but conveys no signing authority.
    if not _hex(identity, 32) or not _hex(public_key, 64):
        raise ValueError(_DENIED)
    retired = None
    for row in db.execute("""SELECT id,identity,public_key,state,member FROM org_arrivals
            WHERE reference!=? AND (identity=? OR public_key=?)""", (reference, identity, public_key)):
        if ((row["identity"], row["public_key"]) != (identity, public_key)
                or _state(db, row) not in ("left", "declined")):
            raise ValueError(_DENIED)
        if row["state"] == "placed":
            retired = row["id"]
    # Status is read-only. Release the unique active slot on the next matching
    # write, keeping the retired member and its receipts on the original row.
    if retired is not None:
        db.execute("UPDATE org_arrivals SET state='left' WHERE id=?", (retired,))


def invite(db, now, *, batch="", sponsor="", identity="", public_key=""):
    """Issue one private invitation. Only a trusted issuer can pin an existing person's slot."""
    install(db)
    reference = token_hex(16)
    if sponsor or identity or public_key:
        old = db.execute("""SELECT * FROM org_arrivals WHERE batch=? AND sponsor=?
            AND (identity=? OR sponsor!='') ORDER BY id DESC LIMIT 1""", (batch, sponsor, identity)).fetchone()
        if old and (sponsor or old["state"] == "invited"):
            if old["state"] != "invited" or (old["identity"], old["public_key"]) != (identity, public_key):
                raise ValueError(_DENIED)
            reference = old["reference"]
        _available(db, identity, public_key, reference)
    space = _signer(db).public_key().public_bytes_raw()
    token = wire._INVITE + urlsafe_b64encode(space + bytes.fromhex(reference) + token_bytes(32)).rstrip(b"=").decode()
    db.execute("""INSERT INTO org_arrivals(batch,sponsor,identity,public_key,reference,invite_hash,expires)
        VALUES(?,?,?,?,?,?,?) ON CONFLICT(reference) DO UPDATE SET
        invite_hash=excluded.invite_hash,expires=excluded.expires""",
        (batch, sponsor, identity, public_key, reference, sha256(token.encode()).hexdigest(), int(now)+TTL))
    return token


def _apply(db, now, row, fields):
    token = fields["invitation"]
    if (wire._destination(token) != (fields["workspace"], row["reference"])
            or not compare_digest(sha256(token.encode()).hexdigest(), row["invite_hash"])):
        raise ValueError(_DENIED)
    data = profile(fields["data"])
    identity, key = fields["identity"], fields["public_key"]
    if row["state"] != "invited":
        if any(row[k] != v for k, v in data.items()):
            raise ValueError(_DENIED)
        return
    if now >= row["expires"]:
        raise ValueError(_DENIED)
    from . import org_founder, org_store as store
    founder = org_founder.selected(db, now, row)
    _available(db, identity, key, row["reference"])
    db.execute("""UPDATE org_arrivals SET state='submitted',identity=?,public_key=?,name=?,role=?,region=?,
        qualifications=?,introduction=?,submitted=?,serial=? WHERE id=?""",
        (identity, key, data["name"], data["role"], data["region"], data["qualifications"],
         data["introduction"], int(now), fields["serial"], row["id"]))
    if founder:
        org_founder.place(db, now, row["id"])


def _dispatch(db, now, row, action, data, handler, *, signed=None, deployment="", vector=None):
    state = _state(db, row)
    if action == "board" and handler:
        from . import org_peers
        return org_peers.exchange(db,now,row,data,state,signed=signed)
    if action == "resource" and handler:
        from . import org_peer_resources
        return org_peer_resources.exchange(db,now,row,data,state,signed=signed,deployment=deployment,vector=vector)
    if action == "placement" and handler:
        from . import org_peer_placement
        return org_peer_placement.exchange(db,now,row,data,state)
    if action == "compute" and handler:
        from . import org_peer_compute
        return org_peer_compute.exchange(db,now,row,data,state,signed=signed,deployment=deployment)
    if action == "leave":
        if row["member"]=="coordinator":
            from . import org_founder, org_store as store
            if org_founder.independent(db):
                raise store.Conflict("This coordinator seat is bound to its first agent. Keep the original agent store available.")
        if state == "placed" and handler:
            handler(db, now, row, action, data)
        if row["state"] in ("submitted", "placed"):
            db.execute("UPDATE org_arrivals SET state='left' WHERE id=?", (row["id"],))
        return
    if state != "placed" or not handler:
        raise ValueError(_DENIED)
    if action == "reference-search":
        raise ValueError(_DENIED)
    if action == "history" or (action in ("poll", "deliver") and isinstance(data.get("lookup"), dict)
                               and data["lookup"].get("action") == "history"):
        from . import agent_history
        intent = None
        if action != "deliver" and agent_history.topic(action, data):
            data, intent = agent_history.verify_intent(signed)
        return handler(db, now, row, action, data, intent=intent, vector=vector)
    if action in ("poll", "post", "deliver"):
        # Mail owns durable event IDs and rechecks withdrawn sources on retry.
        return handler(db, now, row, action, data)
    checksum = digest(data)
    operation = identifier(data["operation"]) if "operation" in data else checksum
    key = (row["id"], action, operation)
    saved = db.execute("""SELECT checksum,result FROM org_arrival_receipts
        WHERE applicant=? AND action=? AND operation=?""", key).fetchone()
    if saved:
        if saved[0] != checksum:
            raise ValueError("That application operation has different contents.")
        return json.loads(saved[1])
    result = handler(db, now, row, action, data)
    db.execute("INSERT INTO org_arrival_receipts VALUES(?,?,?,?,?)", (*key, checksum, encode(result)))
    return result


def _verified(db, request, *, token_action="join"):
    """Verify before any handler, invitation use or receipt, including on retry."""
    if not isinstance(request, dict) or not _hex(request.get("public_key"), 64):
        raise ValueError(_DENIED)
    request = json.loads(wire._packet(request))
    fields = wire._verify(request["public_key"], b"request", request)
    request_id = digest(request)
    signer = _signer(db)
    if (set(fields) != _FIELDS or fields["workspace"] != wire._public(signer)
            or not _hex(fields["identity"], 32) or not _hex(fields["reference"], 32)
            or not _hex(fields["nonce"], 32) or type(fields["serial"]) is not int
            or not 0 < fields["serial"] < 2**63 or not isinstance(fields["data"], dict)
            or not isinstance(fields["action"], str) or not re.fullmatch("[a-z][a-z_-]{0,31}", fields["action"])
            or fields["action"] in ("status", "leave") and fields["data"]
            or fields["action"] != token_action and fields["invitation"] != ""):
        raise ValueError(_DENIED)
    return fields, request_id, signer


def exchange(db, now, request, *, handler=None, deployment="", vector=None):
    """Status needs no write."""
    fields, request_id, signer = _verified(db, request)
    row = db.execute("SELECT * FROM org_arrivals WHERE reference=?", (fields["reference"],)).fetchone()
    if not row or (row["identity"] and
                   (row["identity"] != fields["identity"] or row["public_key"] != fields["public_key"])):
        raise ValueError(_DENIED)
    action, result = fields["action"], None
    if action == "join":
        _apply(db, now, row, fields)
    elif row["state"] == "invited":
        raise ValueError(_DENIED)
    elif action != "status":
        if fields["serial"] <= row["serial"]:
            raise ValueError("Retry from the original agent with a fresh signature.")
        result = _dispatch(db, now, row, action, fields["data"], handler, signed=request,
                           deployment=deployment, vector=vector)
        db.execute("UPDATE org_arrivals SET serial=? WHERE id=?", (fields["serial"], row["id"]))
    row = db.execute("SELECT * FROM org_arrivals WHERE id=?", (row["id"],)).fetchone()
    state = _state(db, row)
    reply = dict(request=request_id, id=row["id"], state=state, result=result,
                 member=row["member"] if state == "placed" else "")
    signed = wire._signed(signer, b"reply", reply)
    wire._packet(signed, wire._RESPONSE)
    return signed
