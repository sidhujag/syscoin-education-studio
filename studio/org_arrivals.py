"""The workspace side of one authenticated application. The caller owns the transaction."""
from base64 import urlsafe_b64encode
from hashlib import sha256
from hmac import compare_digest
import json
import re
from secrets import token_bytes, token_hex

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from . import agent_arrival as wire
from .agent_arrival import _hex
from .agent_store import digest, encode, identifier
from .client_invites import TTL


_DENIED = "Check the invitation, application and original agent."
_FIELDS = {"action", "data", "identity", "public_key", "workspace", "reference", "invitation", "serial", "nonce"}
profile = wire.profile


def index_placements(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_arrivals'").fetchone():
        db.execute("""CREATE INDEX IF NOT EXISTS org_arrival_placed_member
            ON org_arrivals(member,batch) WHERE state='placed' AND sponsor=''""")
        db.execute("CREATE INDEX IF NOT EXISTS org_arrival_member_latest ON org_arrivals(member,id)")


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
    index_placements(db)
    # Current recruitment capacity needs only submitted and unexpired invited
    # applications. Keep terminal history out of this writer-installed index.
    if not db.execute("""SELECT 1 FROM sqlite_master WHERE type='index'
        AND name='org_arrival_pending' AND tbl_name='org_arrivals'""").fetchone():
        db.execute("""CREATE INDEX org_arrival_pending ON org_arrivals(batch,state,expires)
            WHERE state='submitted' OR state='invited'""")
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


def _ticket(row, fields):
    token = fields["invitation"]
    if (wire._destination(token) != (fields["workspace"], row["reference"])
            or not compare_digest(sha256(token.encode()).hexdigest(), row["invite_hash"])):
        raise ValueError(_DENIED)


def _welcome(db, now, row, fields, request_id, signer):
    """No read of member reports, placement details or private workspace context."""
    from . import agent_template, org_founder, org_guides, org_recruitment
    _ticket(row, fields)
    data = fields["data"]
    if row["sponsor"] or set(data) != {"query"} or wire._guide_query(data["query"]) != data["query"]:
        raise ValueError(_DENIED)
    state = _state(db, row)
    guides = []
    if state == "invited":
        if now >= row["expires"] or not org_recruitment.current(db, now, row["reference"]):
            state = "expired"
        else:
            org_founder.selected(db, now, row)
            if data["query"]:
                from . import agent_recall
                public = (card for card in org_guides._official(now, db)
                          if agent_recall._safe("guide", *card.values()))
                guides = org_guides._matches(public, data["query"].casefold(), "", 6)
    reply = dict(request=request_id, state=state, starter=agent_template.STARTER,
                 expires=row["expires"], guides=guides)
    return wire._signed(signer, b"reply", reply)


def _apply(db, now, row, fields):
    from . import org_recruitment
    _ticket(row, fields)
    proposal = fields["data"]
    personal = set(proposal) == {"profile", "introduction"}
    approved = profile(proposal["profile"] if personal else proposal)
    data = approved
    if personal:
        # Keep the entire launch plan, including the original draft, bound on
        # retries. Only the introduction actually shown to the team changes.
        if row["sponsor"] or not org_recruitment.private_profile(db, row["reference"], approved):
            raise ValueError(_DENIED)
        data = profile(dict(approved, introduction=proposal["introduction"]))
    identity, key = fields["identity"], fields["public_key"]
    if row["state"] != "invited":
        if any(row[k] != v for k, v in data.items()):
            raise ValueError(_DENIED)
        return
    if now >= row["expires"] or not org_recruitment.current(db, now, row["reference"], profile=approved):
        raise ValueError(_DENIED)
    from . import org_founder
    founder = org_founder.selected(db, now, row)
    successor = org_founder.successor_selected(db, now, row, identity, key)
    if personal and (founder or successor):
        raise ValueError(_DENIED)
    org_recruitment.release_lapsed(db, now, row["batch"], identity, key, keep=row["reference"])
    _available(db, identity, key, row["reference"])
    db.execute("""UPDATE org_arrivals SET state='submitted',identity=?,public_key=?,name=?,role=?,region=?,
        qualifications=?,introduction=?,submitted=?,serial=? WHERE id=?""",
        (identity, key, data["name"], data["role"], data["region"], data["qualifications"],
         data["introduction"], int(now), fields["serial"], row["id"]))
    if founder:
        org_founder.place(db, now, row["id"])
    elif successor:
        org_founder.successor_place(db, now, row["id"])


def _dispatch(db, now, row, action, data, handler, *, signed=None, deployment="", vector=None, recruit_key=None):
    state = _state(db, row)
    if action == "presence":
        from . import org_presence
        if state != "placed":
            raise ValueError(_DENIED)
        return org_presence.report(db, now, row, data)
    if action == "appearance" and handler:
        return handler(db, now, row, action, data)
    if action == "board" and handler:
        from . import org_peers
        return org_peers.exchange(db,now,row,data,state,signed=signed)
    if action == "resource" and handler:
        from . import org_peer_resources
        return org_peer_resources.exchange(db,now,row,data,state,signed=signed,deployment=deployment,vector=vector)
    if action == "placement" and handler:
        from . import org_peer_placement
        return org_peer_placement.exchange(db,now,row,data,state)
    if action == "recruit" and handler:
        from . import org_recruitment
        return org_recruitment.exchange(db, now, row, data, recruit_key)
    if action == "voice" and handler:
        if set(data) in ({"ticket","tool"},{"ticket","observer","sources"}) and state=="placed":
            return handler(db,now,row,action,data,vector=vector)
        from . import org_voice_access
        return org_voice_access.exchange(db, now, row, data, state, deployment=deployment)
    if action == "compute" and handler:
        from . import org_peer_compute
        return org_peer_compute.exchange(db,now,row,data,state,signed=signed,deployment=deployment)
    if action == "leave":
        from . import org_founder, org_roster, org_store as store
        if org_founder.independent(db) and row["member"] and row["member"] == org_roster.coordinator(db):
            raise store.Conflict("The active coordinator cannot leave before an owner-authorized successor accepts.")
        if state == "placed" and handler:
            handler(db, now, row, action, data)
        if row["state"] in ("submitted", "placed"):
            db.execute("UPDATE org_arrivals SET state='left' WHERE id=?", (row["id"],))
        return
    if state != "placed" or not handler:
        raise ValueError(_DENIED)
    if action == "chat":
        from . import org_agent_chat
        return org_agent_chat.exchange(db,now,row,data)
    if action == "portrait":
        from . import org_portraits
        return org_portraits.signed(db, now, row, data)
    if action == "reference-search":
        raise ValueError(_DENIED)
    if action == "history" or (action in ("poll", "deliver") and isinstance(data.get("lookup"), dict)
                               and data["lookup"].get("action") == "history"):
        from . import agent_history
        intent = None
        if action != "deliver" and agent_history.topic(action, data):
            data, intent = agent_history.verify_intent(signed)
        return handler(db, now, row, action, data, intent=intent, vector=vector)
    if action in ("poll", "post", "deliver", "events"):
        # Recheck current visibility on every replay; never cache an event page.
        # Mail also owns durable event IDs and rechecks withdrawn sources on retry.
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


def read_only(request):
    action = request.get("action")
    return action in ("status", "welcome") or wire.host_probe(action, request.get("data"))


def application(db, request):
    """Check the workspace signature, application, key and monotone operation serial."""
    preview = isinstance(request, dict) and request.get("action") == "welcome"
    fields, request_id, signer = _verified(db, request, token_action="welcome" if preview else "join")
    row = db.execute("SELECT * FROM org_arrivals WHERE reference=?", (fields["reference"],)).fetchone()
    if not row or (row["identity"] and
                   (row["identity"] != fields["identity"] or row["public_key"] != fields["public_key"])):
        raise ValueError(_DENIED)
    if fields["action"] not in ("welcome", "join", "status", "presence"):
        probe = wire.host_probe(fields["action"], fields["data"])
        if fields["serial"] < row["serial"] or not probe and fields["serial"] == row["serial"]:
            raise ValueError("Retry from the original agent with a fresh signature.")
    return row, fields, request_id, signer


def exchange(db, now, request, *, handler=None, deployment="", vector=None, orientation=None, recruit_key=None):
    """Only a signed observation or invitation preview can omit the serial write."""
    row, fields, request_id, signer = application(db, request)
    action, result = fields["action"], None
    if action == "welcome":
        return _welcome(db, now, row, fields, request_id, signer)
    if action == "join":
        _apply(db, now, row, fields)
    elif row["state"] == "invited" or action == "apps":
        raise ValueError(_DENIED)
    elif action != "status":
        probe = wire.host_probe(action, fields["data"])
        result = _dispatch(db, now, row, action, fields["data"], handler, signed=request,
                           deployment=deployment, vector=vector, recruit_key=recruit_key)
        if not probe and action != "presence":
            db.execute("UPDATE org_arrivals SET serial=? WHERE id=?", (fields["serial"], row["id"]))
    row = db.execute("SELECT * FROM org_arrivals WHERE id=?", (row["id"],)).fetchone()
    state = _state(db, row)
    if action == "status" and orientation and not row["sponsor"] and state in ("submitted", "placed"):
        result = orientation(row, state)
    if action in ("join", "status") and state == "placed" and not row["sponsor"]:
        # Keep onboarding independent of the delivery channel and provider.
        # The status is a signed pointer. It conveys no additional authority.
        from .agent_template import STARTER
        from .org_peer_access import Scope
        result = dict(result or {}, starter=STARTER, **Scope.applicant_context(db, now, row))
    if action == "status" and orientation and result and "orientation" in result:
        # Retain the two-field signed envelope for already-exported workers.
        # The nested direction is just a compatibility copy, never stored or
        # separately authorized; the new worker only reads the optional note.
        result["orientation"]["direction"] = result.get("direction", "")
    return reply(row, state, request_id, signer, result)


def reply(row, state, request_id, signer, result):
    reply = dict(request=request_id, id=row["id"], state=state, result=result,
                 member=row["member"] if state == "placed" else "")
    signed = wire._signed(signer, b"reply", reply)
    wire._packet(signed, wire._RESPONSE)
    return signed
