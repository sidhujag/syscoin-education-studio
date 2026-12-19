"""Email invitations. The caller supplies a workspace transaction and trusted delivery configuration."""
from base64 import urlsafe_b64encode
from hashlib import sha256
from hmac import compare_digest, digest as mac
from secrets import token_bytes, token_hex
import unicodedata

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import agent_arrival as wire, agent_email_invite, org_arrivals as arrivals
from .agent_store import encode
from .client_invites import Delivery, PROOF_TTL, TTL, _safe_text, normalize, orientation_note


_SENDING = 120
_INVALID = "Check the original invitation and personal agent."
_STALE = "This invitation changed. Refresh before continuing."


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_email_invites'").fetchone() is not None


def install(db):
    arrivals.install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS org_email_invites(
        ref TEXT PRIMARY KEY, batch TEXT NOT NULL, revision INTEGER NOT NULL, reference TEXT UNIQUE NOT NULL,
        tag BLOB NOT NULL, address BLOB NOT NULL, masked TEXT NOT NULL, state TEXT NOT NULL,
        created INTEGER NOT NULL, expires INTEGER NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS org_email_tag ON org_email_invites(tag)")
    db.execute("""CREATE TABLE IF NOT EXISTS org_email_deliveries(
        id TEXT PRIMARY KEY, ref TEXT REFERENCES org_email_invites(ref), reference TEXT NOT NULL,
        stage TEXT NOT NULL, identity TEXT NOT NULL, public_key TEXT NOT NULL, serial INTEGER NOT NULL,
        checksum TEXT NOT NULL, sealed BLOB NOT NULL, created INTEGER NOT NULL, expires INTEGER NOT NULL,
        state TEXT NOT NULL DEFAULT 'queued', started INTEGER)""")
    db.execute("CREATE INDEX IF NOT EXISTS org_email_delivery ON org_email_deliveries(reference,stage)")
    db.execute("CREATE INDEX IF NOT EXISTS org_email_queue ON org_email_deliveries(state,expires)")


def _keys(db, key):
    if not isinstance(key, bytes) or len(key) != 32:
        raise ValueError("Check email delivery configuration.")
    space = arrivals._signer(db).public_key().public_bytes_raw()
    material = HKDF(algorithm=hashes.SHA256(), length=64, salt=space,
                    info=b"studio/email-invites/v1").derive(key)
    return AESGCM(material[:32]), material[32:]


def _seal(cipher, text, context):
    nonce = token_bytes(12)
    return nonce + cipher.encrypt(nonce, text.encode(), encode(context).encode())


def _open(cipher, data, context):
    try:
        return cipher.decrypt(data[:12], data[12:], encode(context).encode()).decode()
    except (InvalidTag, ValueError):
        raise ValueError("Could not open this private delivery.") from None


def _notes(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_invite_notes'").fetchone()


def _note(db, cipher, row):
    if _notes(db):
        note = db.execute("SELECT sealed FROM org_invite_notes WHERE ref=?", (row["ref"],)).fetchone()
        if note:
            context = ["note", row["batch"], row["ref"], row["reference"]]
            return orientation_note(_open(cipher, note[0], context))
    return ""


def orientation(db, now, batch, get_key):
    """Optional signed status detail for the verified recipient, never for the team roster."""
    def read(applicant, state):
        if applicant["batch"] != batch or not _notes(db):
            return
        # Require the winning proof for this particular generation, not an
        # earlier invitation to the same address or another key's challenge.
        row = db.execute("""SELECT i.* FROM org_email_invites i
            JOIN org_invite_notes n ON n.ref=i.ref
            JOIN org_email_deliveries d ON d.reference=i.reference AND d.ref=i.ref
            WHERE i.batch=? AND i.reference=? AND i.state='claimed' AND d.stage='proof'
              AND d.identity=? AND d.public_key=? AND d.checksum=?""",
            (batch, applicant["reference"], applicant["identity"], applicant["public_key"],
             applicant["invite_hash"])).fetchone()
        if not row:
            return
        try:
            note = _note(db, _keys(db, get_key())[0], row)
        except ValueError:
            return  # An unavailable note must not prevent recovery of signed status.
        direction = ""
        if state == "placed":
            from . import org_peer_access, org_store
            try:
                scope = org_peer_access.Scope(db, now, applicant["member"])
                if (scope._arrivals.get(scope.actor) == (applicant["identity"], applicant["reference"], "placed")
                        and _safe_text(unicodedata.normalize("NFKC", scope.direction))):
                    direction = scope.direction
            except org_store.Conflict:
                pass  # Paused sharing or a blind reading does not expose a goal.
        return dict(orientation=dict(note=note, direction=direction))
    return read


def _delivery(db, row):
    if row["state"] == "claimed":
        # Another key may have requested its own proof before this claim won.
        return db.execute("""SELECT d.* FROM org_email_deliveries d JOIN org_arrivals a
            ON d.reference=a.reference AND d.checksum=a.invite_hash WHERE d.reference=?""",
            (row["reference"],)).fetchone()
    return db.execute("""SELECT * FROM org_email_deliveries WHERE reference=?
        ORDER BY rowid DESC LIMIT 1""", (row["reference"],)).fetchone()


def _state(row, now):
    return "expired" if row["state"] == "pending" and row["expires"] <= now else row["state"]


def _item(db, row, now):
    latest = _delivery(db, row)
    delivery = latest["state"]
    if delivery == "sending" and latest["started"] + _SENDING <= now:
        delivery = "unknown"
    return dict(ref=row["ref"], revision=row["revision"], masked=row["masked"], state=_state(row, now),
                delivery=delivery, stage=latest["stage"], expires=row["expires"], created=row["created"],
                proof_expires=latest["expires"] if latest["stage"] == "proof" else 0)


def status(db, now, *, batch=""):
    if not _installed(db):
        return []
    return [_item(db, row, now) for row in db.execute(
        "SELECT * FROM org_email_invites WHERE batch=? ORDER BY created DESC,rowid DESC", (batch,))]


def _owner(db, now, ref, revision, batch, *, expired=False):
    if _installed(db) and arrivals._hex(ref, 32) and type(revision) is int:
        row = db.execute("SELECT * FROM org_email_invites WHERE ref=? AND batch=? AND revision=?",
                         (ref, batch, revision)).fetchone()
        if row and row["state"] == "pending" and (expired or now < row["expires"]):
            return row
    raise ValueError(_STALE)


def _limit(db, now, tag, stage):
    total, inbox = db.execute("""SELECT count(*),count(*) FILTER (WHERE i.tag=?)
        FROM org_email_deliveries d JOIN org_email_invites i ON i.ref=d.ref
        WHERE d.stage=? AND coalesce(d.started,d.created)>?""", (tag, stage, now-86400)).fetchone()
    if total >= 100 or inbox >= 3:
        raise ValueError("The email invitation limit has been reached. Try again later.")


def _queue(db, now, cipher, ref, reference, expires, *, identity="", public_key="", serial=0):
    stage = "proof" if identity else "invitation"
    message = token_hex(16)
    space = arrivals._signer(db).public_key().public_bytes_raw()
    token = wire._INVITE + urlsafe_b64encode(space + bytes.fromhex(reference) + token_bytes(32)).rstrip(b"=").decode()
    sealed = _seal(cipher, token, [ref, reference, message, identity, public_key, expires])
    db.execute("""INSERT INTO org_email_deliveries
        (id,ref,reference,stage,identity,public_key,serial,checksum,sealed,created,expires)
        VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (message, ref, reference, stage, identity, public_key, serial, sha256(token.encode()).hexdigest(),
         sealed, now, expires))


def _issue(db, now, address, batch, key, previous=None, *, note=""):
    cipher, lookup = _keys(db, key)
    tag = mac(lookup, address.lower().encode(), "sha256")
    ref = previous["ref"] if previous else token_hex(16)
    for other in db.execute("SELECT * FROM org_email_invites WHERE tag=? AND ref!=?", (tag, ref)):
        if other["state"] == "claimed":
            row = db.execute("SELECT * FROM org_arrivals WHERE reference=?", (other["reference"],)).fetchone()
            if row and arrivals._state(db, row) in ("left", "declined"):
                continue
        elif _state(other, now) in ("revoked", "expired"):
            continue
        raise ValueError("An invitation or application already exists for this address.")
    _limit(db, now, tag, "invitation")
    local, domain = address.split("@")
    masked = f"{local[0]}•••@{domain[0]}•••.{domain.rsplit('.', 1)[1]}"
    reference = token_hex(16)
    sealed = _seal(cipher, address, [batch, ref, reference, tag.hex()])
    if previous:
        db.execute("UPDATE org_email_deliveries SET sealed=X'' WHERE ref=?", (ref,))
        db.execute("""UPDATE org_email_invites SET reference=?,address=?,revision=revision+1,created=?,expires=?
            WHERE ref=?""", (reference, sealed, now, now+TTL, ref))
    else:
        db.execute("""INSERT INTO org_email_invites VALUES(?,?,1,?,?,?,?, 'pending',?,?)""",
                   (ref, batch, reference, tag, sealed, masked, now, now+TTL))
    if note:
        # Leave old pending invitations readable. A reissue rotates the private
        # reference, so the newly sealed note cannot be used for its predecessor.
        db.execute("""CREATE TABLE IF NOT EXISTS org_invite_notes(
            ref TEXT PRIMARY KEY REFERENCES org_email_invites(ref), sealed BLOB NOT NULL)""")
        db.execute("""INSERT INTO org_invite_notes VALUES(?,?)
            ON CONFLICT(ref) DO UPDATE SET sealed=excluded.sealed""",
            (ref, _seal(cipher, note, ["note", batch, ref, reference])))
    _queue(db, now, cipher, ref, reference, now+TTL)
    return _item(db, db.execute("SELECT * FROM org_email_invites WHERE ref=?", (ref,)).fetchone(), now)


def invite(db, now, address, *, batch="", key, note=""):
    address = normalize(address)
    note = orientation_note(note)
    install(db)
    return _issue(db, now, address, batch, key, note=note)


def _address(cipher, row):
    return _open(cipher, row["address"], [row["batch"], row["ref"], row["reference"], row["tag"].hex()])


def reissue(db, now, ref, *, batch="", key, revision):
    row = _owner(db, now, ref, revision, batch, expired=True)
    cipher, _ = _keys(db, key)
    return _issue(db, now, _address(cipher, row), batch, key, row, note=_note(db, cipher, row))


def _close(db, ref, state):
    db.execute("UPDATE org_email_invites SET state=?,revision=revision+1,address=X'' WHERE ref=?", (state, ref))
    db.execute("UPDATE org_email_deliveries SET sealed=X'' WHERE ref=?", (ref,))
    if state == "revoked" and _notes(db):
        db.execute("DELETE FROM org_invite_notes WHERE ref=?", (ref,))


def revoke(db, now, ref, *, batch="", revision):
    _owner(db, now, ref, revision, batch)
    _close(db, ref, "revoked")
    return _item(db, db.execute("SELECT * FROM org_email_invites WHERE ref=?", (ref,)).fetchone(), now)


def _next(db, now, batch):
    if _installed(db):
        from . import org_recruitment
        for item in db.execute("""SELECT d.* FROM org_email_deliveries d JOIN org_email_invites i
             ON d.reference=i.reference AND d.ref=i.ref WHERE i.batch=? AND i.state='pending'
             AND d.state='queued' AND d.created<=? AND d.expires>? AND i.expires>? ORDER BY d.rowid""",
             (batch, now, now, now)):
            if org_recruitment.current(db, now, item["reference"]):
                return item


def due(db, now, *, batch=""):
    return _next(db, now, batch) is not None


def take(db, now, *, batch="", key):
    """Reserve once before dispatch. Never hand out an uncertain write for another SMTP attempt."""
    item = _next(db, now, batch)
    if not item:
        return
    cipher, _ = _keys(db, key)
    row = db.execute("SELECT * FROM org_email_invites WHERE ref=?", (item["ref"],)).fetchone()
    address = _address(cipher, row)
    token = _open(cipher, item["sealed"], [item[k] for k in ("ref","reference","id","identity","public_key","expires")])
    if not compare_digest(sha256(token.encode()).hexdigest(), item["checksum"]):
        raise ValueError("Could not open this private delivery.")
    note = _note(db, cipher, row) if item["stage"] == "invitation" else ""
    if not db.execute("""UPDATE org_email_deliveries SET state='sending',started=?,sealed=X''
                       WHERE id=? AND state='queued'""", (now, item["id"])).rowcount:
        return
    mark = agent_email_invite.fingerprint(item["public_key"]) if item["public_key"] else ""
    return Delivery(item["ref"], item["id"], item["stage"], address, token, mark, item["expires"], note)


def current(db, now, item):
    from . import org_recruitment
    row = db.execute("""SELECT i.reference FROM org_email_deliveries d JOIN org_email_invites i
        ON d.reference=i.reference AND d.ref=i.ref WHERE d.id=? AND d.ref=? AND d.state='sending'
        AND d.started<=? AND d.started>? AND d.expires>? AND i.expires>? AND i.state='pending'""",
        (item.id, item.ref, now, now-_SENDING, now, now)).fetchone()
    return bool(row and org_recruitment.current(db, now, row[0]))


def settle(db, now, item, outcome):
    if outcome not in ("sent", "unknown", "failed"):
        raise ValueError("Choose a mail delivery outcome.")
    return bool(db.execute("""UPDATE org_email_deliveries SET state=?
        WHERE id=? AND ref=? AND state='sending'""", (outcome, item.id, item.ref)).rowcount)


def is_email(db, request):
    """A current application uses regular signed status and receipt recovery, independent of SMTP."""
    if not isinstance(request, dict):
        return False
    if request.get("action") == "email_challenge":
        return True
    ref = request.get("reference")
    return bool(request.get("action") == "join" and arrivals._hex(ref, 32) and _installed(db)
                and db.execute("""SELECT 1 FROM org_email_invites
                    WHERE reference=? AND state!='claimed'""", (ref,)).fetchone())


def _proof(db, now, key, row, fields, request_id, signer):
    if fields["data"]:
        raise ValueError(_INVALID)
    identity, public = fields["identity"], fields["public_key"]
    mark = agent_email_invite.fingerprint(public)
    if row["state"] == "claimed":
        if not db.execute("""SELECT 1 FROM org_arrivals WHERE reference=? AND identity=? AND public_key=?""",
                          (row["reference"], identity, public)).fetchone():
            raise ValueError(_INVALID)
        return wire._signed(signer, b"reply", dict(request=request_id, state="claimed", fingerprint=mark, expires=0))
    old = db.execute("""SELECT * FROM org_email_deliveries WHERE reference=? AND identity=? AND public_key=?
                       ORDER BY rowid DESC LIMIT 1""", (row["reference"], identity, public)).fetchone()
    state = "check_inbox"
    if old and old["expires"] > now:
        # Report only this key's definite failure. A retry never sends another
        # copy, changes the deadline or discloses provider details.
        if old["state"] == "failed":
            state = "delivery_failed"
        expires = old["expires"]
        if fields["serial"] > old["serial"]:
            db.execute("UPDATE org_email_deliveries SET serial=? WHERE id=?", (fields["serial"], old["id"]))
    else:
        if old and fields["serial"] <= old["serial"]:
            raise ValueError(_INVALID)
        _limit(db, now, row["tag"], "proof")
        cipher, _ = _keys(db, key)
        _address(cipher, row)  # authenticate the original destination before reserving delivery
        expires = min(now + PROOF_TTL, row["expires"])
        _queue(db, now, cipher, row["ref"], row["reference"], expires,
               identity=identity, public_key=public, serial=fields["serial"])
    return wire._signed(signer, b"reply", dict(request=request_id, state=state,
                                              fingerprint=mark, expires=expires))


def exchange(db, now, request, *, batch="", key, handler=None):
    """Only a delivered proof and a signature from its intended key can create the application."""
    if not is_email(db, request):
        return arrivals.exchange(db, now, request, handler=handler,
                                 orientation=orientation(db, now, batch, lambda: key))
    fields, request_id, signer = arrivals._verified(db, request, token_action=request["action"])
    token = fields["invitation"]
    if not _installed(db) or wire._destination(token) != (fields["workspace"], fields["reference"]):
        raise ValueError(_INVALID)
    row = db.execute("SELECT * FROM org_email_invites WHERE reference=? AND batch=?",
                     (fields["reference"], batch)).fetchone()
    if not row or _state(row, now) not in ("pending", "claimed"):
        raise ValueError(_INVALID)
    asking = fields["action"] == "email_challenge"
    stage = "invitation" if asking else "proof"
    ticket = db.execute("""SELECT * FROM org_email_deliveries
        WHERE reference=? AND stage=? AND checksum=? AND state IN ('sending','sent','unknown')""",
        (row["reference"], stage, sha256(token.encode()).hexdigest())).fetchone()
    if not ticket or ticket["created"] > now or ticket["expires"] <= now:
        raise ValueError(_INVALID)
    from . import org_recruitment
    if row["state"] == "pending" and not org_recruitment.current(db, now, row["reference"]):
        raise ValueError(_INVALID)
    if asking:
        return _proof(db, now, key, row, fields, request_id, signer)
    if (ticket["identity"], ticket["public_key"]) != (fields["identity"], fields["public_key"]):
        raise ValueError(_INVALID)
    # Make the normal, key-pinned invitation inside the same transaction as its
    # accepted application. Roll it back even if our caller handles the error.
    if not db.in_transaction:
        raise ValueError("Submit in a workspace write transaction.")
    db.execute("SAVEPOINT email_claim")
    try:
        db.execute("""INSERT INTO org_arrivals(batch,identity,public_key,reference,invite_hash,expires)
            VALUES(?,?,?,?,?,?)""",
            (batch, ticket["identity"], ticket["public_key"], row["reference"], ticket["checksum"], ticket["expires"]))
        reply = arrivals.exchange(db, now, request, handler=handler)
        _close(db, row["ref"], "claimed")
        return reply
    except BaseException:
        db.execute("ROLLBACK TO email_claim")
        raise
    finally:
        db.execute("RELEASE email_claim")
