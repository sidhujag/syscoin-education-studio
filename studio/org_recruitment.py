"""Signed invitations by the current independent coordinator, in the arrival transaction."""
import hmac

from . import agent_arrival as wire, org_arrivals as arrivals, org_email_invites as email, org_formation, org_peer_access
from . import org_peer_placement, org_peers, org_shared_work, org_store as store, org_team_plan, org_roster
from .agent_store import digest, encode, identifier


_CHANGED = "Check the current recruitment permission and original invitation request."


def _authority(db, now, row, grant):
    org_peer_placement._founder(db, row, arrivals._state(db, row))
    ctl = store.settings(db)
    sharing = org_shared_work.access(db, ctl)
    if not (ctl["staffing"] and sharing["explicit"] and sharing["enabled"]):
        raise store.Conflict(_CHANGED)
    # Only the current issuer's exact seat is needed here, not the board
    # revision map used by full placement plans.
    actor = row["member"]
    scope = org_peer_access.Scope(db, now, actor, _lineage=org_roster._lineage(db, actor))
    if grant != scope.eligible_seat(actor).grant:
        raise store.Conflict(_CHANGED)
    return db.execute("SELECT count(*) FROM org_members WHERE active=1").fetchone()[0]


def private_profile(db, reference, profile):
    """Private applicants can write their own introduction, preserving any launch plan."""
    if email._installed(db) and db.execute("SELECT 1 FROM org_email_invites WHERE reference=?",
                                          (reference,)).fetchone():
        return False
    if not org_peer_access.installed(db, "org_recruitment"):
        return True
    bound = db.execute("SELECT kind,profile FROM org_recruitment WHERE reference=?", (reference,)).fetchone()
    return not bound or (bound["kind"] == "private" and
                         (not bound["profile"] or bound["profile"] == digest(profile)))


def current(db, now, reference, *, profile=None):
    """Owner invitations keep their own authority. A reissue has a fresh reference."""
    if not org_peer_access.installed(db, "org_recruitment"):
        return True
    bound = db.execute("SELECT issuer,grant,profile FROM org_recruitment WHERE reference=?", (reference,)).fetchone()
    if not bound:
        return True
    if profile is not None and bound["profile"] and digest(profile) != bound["profile"]:
        return False
    row = db.execute("SELECT * FROM org_arrivals WHERE id=?", (bound["issuer"],)).fetchone()
    try:
        return bool(row and _authority(db, now, row, bound["grant"]) < org_formation._MAX_ACTIVE)
    except store.Conflict:
        return False


def release_lapsed(db, now, batch, identity, public, *, keep=""):
    # A revoked or expired delegation must not lock the worker out of a fresh
    # owner invitation. Only release the exact unclaimed, delegated key pair.
    if not org_peer_access.installed(db, "org_recruitment"):
        return
    old = db.execute("""SELECT a.reference,a.expires FROM org_arrivals a JOIN org_recruitment r USING(reference)
        WHERE a.batch=? AND a.identity=? AND a.public_key=? AND a.state='invited' AND a.reference!=?""",
        (batch, identity, public, keep)).fetchall()
    for reference, expires in old:
        if now >= expires or not current(db, now, reference):
            db.execute("DELETE FROM org_arrivals WHERE reference=? AND state='invited'", (reference,))


def _install(db):
    # Neither a code nor a recipient address is an application receipt. Store only
    # the operation binding, the granting seat and the invitation generation.
    db.execute("""CREATE TABLE IF NOT EXISTS org_recruitment(
        issuer INTEGER REFERENCES org_arrivals(id), operation TEXT NOT NULL,
        checksum TEXT NOT NULL, grant TEXT NOT NULL, reference TEXT UNIQUE, kind TEXT NOT NULL, profile TEXT NOT NULL,
        created INTEGER NOT NULL, PRIMARY KEY(issuer, operation))""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS org_recruit_pause
        AFTER UPDATE OF staffing ON org_control WHEN OLD.staffing AND NOT NEW.staffing
        BEGIN UPDATE org_recruitment SET grant=''; END""")


def _capacity(db, now, batch, grant, active):
    # A submitted application replaces its invitation. Claimed email rows are
    # counted only through the corresponding application or active seat.
    bindings = "org_recruitment" if org_peer_access.installed(db, "org_recruitment") else "(SELECT NULL reference,NULL grant)"
    if db.execute("""SELECT 1 FROM sqlite_master WHERE type='index'
        AND name='org_arrival_pending' AND tbl_name='org_arrivals'""").fetchone():
        # Submitted seats count regardless of invitation expiry or original
        # delegation. Only unclaimed invitations require a current grant.
        pending = db.execute("""SELECT count(*) FROM org_arrivals INDEXED BY org_arrival_pending
            WHERE batch=? AND state='submitted'""", (batch,)).fetchone()[0]
        pending += db.execute(f"""SELECT count(*) FROM org_arrivals a INDEXED BY org_arrival_pending
            LEFT JOIN {bindings} r USING(reference) WHERE a.batch=? AND a.state='invited'
            AND a.expires>? AND (r.grant IS NULL OR r.grant=?)""", (batch, now, grant)).fetchone()[0]
    else:
        # Older stores still answer read-only without changing their schema.
        pending = db.execute(f"""SELECT count(*) FROM org_arrivals a
            LEFT JOIN {bindings} r USING(reference) WHERE a.batch=? AND (a.state='submitted'
            OR (a.state='invited' AND a.expires>? AND (r.grant IS NULL OR r.grant=?)))""",
            (batch, now, grant)).fetchone()[0]
    if email._installed(db):
        pending += db.execute(f"""SELECT count(*) FROM org_email_invites i
            LEFT JOIN {bindings} r USING(reference) WHERE i.batch=? AND i.state='pending'
            AND i.expires>? AND (r.grant IS NULL OR r.grant=?)""", (batch, now, grant)).fetchone()[0]
    return dict(active=active, pending=pending, available=max(0, org_formation._MAX_ACTIVE-active-pending))


def _private(db, now, batch, data, old):
    identity, public = data["identity"], data["public_key"]
    if not arrivals._hex(identity, 32) or not arrivals._hex(public, 64):
        raise ValueError(_CHANGED)
    if old:
        seat = db.execute("SELECT * FROM org_arrivals WHERE reference=?", (old["reference"],)).fetchone()
        if not seat or (seat["batch"], seat["identity"], seat["public_key"]) != (batch, identity, public):
            raise store.Conflict(_CHANGED)
        state = arrivals._state(db, seat)
        if state != "invited":
            return dict(state=state), seat["reference"]
        if now >= seat["expires"]:
            raise store.Conflict(_CHANGED)
    else:
        # Never rotate someone else's outstanding invitation, even for the same
        # identity. A fresh operation can replace only a lapsed delegated one.
        release_lapsed(db, now, batch, identity, public)
        if db.execute("""SELECT 1 FROM org_arrivals WHERE batch=? AND identity=? AND state='invited'""",
                      (batch, identity)).fetchone():
            raise store.Conflict(_CHANGED)
    # Lost acknowledgements rotate one key-pinned secret without extending its lifetime.
    token = arrivals.invite(db, old["created"] if old else now, batch=batch, identity=identity, public_key=public)
    _, reference = wire._destination(token)
    return dict(state="invited", invitation=token), reference


def _email(db, now, batch, data, old, key):
    if old:
        row = db.execute("SELECT * FROM org_email_invites WHERE reference=? AND batch=?",
                         (old["reference"], batch)).fetchone()
        if not row or email._state(row, now) not in ("pending", "claimed"):
            raise store.Conflict(_CHANGED)
        return dict(state="queued", ref=row["ref"]), row["reference"]
    if email._installed(db):
        # An obsolete delegated generation cannot reserve an inbox indefinitely.
        for (ref,) in db.execute("""SELECT i.ref FROM org_email_invites i JOIN org_recruitment r USING(reference)
                WHERE i.batch=? AND i.state='pending' AND r.grant!=?""", (batch, data["grant"])).fetchall():
            email._close(db, ref, "revoked")
    item = email.invite(db, now, data["email"], batch=batch, key=key, note=data.get("note", ""))
    reference = db.execute("SELECT reference FROM org_email_invites WHERE ref=?", (item["ref"],)).fetchone()[0]
    return dict(state="queued", ref=item["ref"]), reference


def _mail_key(get_key):
    try:
        return get_key() if get_key else None
    except ValueError:
        return None  # A missing delivery configuration does not prevent private invitations.


def _plan(db, grant):
    rows = org_team_plan.planned(db)
    return dict(plan=digest([grant, store.settings(db)["version"], rows]), departments=rows)


def _note(person):
    # The optional public hint has stricter rules than a signed application.
    # Keep the safe introduction if the job title alone fails those checks.
    intro = person["introduction"]
    for hint in (person["role"] + " — " + intro, intro):
        try:
            return email.orientation_note(hint[:240])
        except ValueError:
            continue
    return ""


def _resume(db, now, old, grant, mode, person, *, completed, recover):
    """Return a matching receipt, an ordinary continuation, or None to hold."""
    if (old["grant"] != grant or old["profile"] != digest(person)
            or (mode and old["kind"] != mode)):
        return None
    if completed:
        # The host's durable receipt covers issuance, not subsequent placement.
        # No action or invitation can be requested for this position here.
        return {}
    if old["kind"] == "email":
        row = db.execute("SELECT * FROM org_email_invites WHERE reference=?", (old["reference"],)).fetchone()
        return dict(resume=True) if row and email._state(row, now) in ("pending", "claimed") else None
    seat = db.execute("SELECT * FROM org_arrivals WHERE reference=?", (old["reference"],)).fetchone()
    if not seat:
        return None
    state = arrivals._state(db, seat)
    if recover is not None and recover != digest([seat["identity"], seat["public_key"]]):
        return None
    if state in ("submitted", "placed") or state == "invited" and now < seat["expires"]:
        return dict(resume=True) if recover else {}
    # The same provider may have missed the last invitation reply. Only
    # confirm expiry for this exact unclaimed signer, never from a denial.
    if (state == "invited" and not seat["submitted"] and now >= seat["expires"]
            and recover is not None):
        return dict(expired=True)
    # A coordinator can finish reviewing a direct application before its host
    # has the join receipt. Never substitute another invitation from this signer.
    if (state in ("declined", "left") and seat["submitted"]
            and recover is not None):
        return dict(closed=dict(application=seat["id"], state=state))
    return None


def _host(db, now, row, data, get_key):
    """The host can fulfill one approved profile per job position. It cannot choose the issuer or the role."""
    from . import org_peer_hosts
    common = ("action", "host", "id")
    checking = data["action"] == "eligible"
    if checking:
        org_peers._only(data, common, ("index", "mode", "completed", "recover"))
    else:
        fields = ("email",) if "email" in data else ("identity", "public_key")
        org_peers._only(data, (*common, "index", *fields))
    host, job = data["host"], data["id"]
    if (not arrivals._hex(host, 64) or type(job) is not int or not 0 < job < 2**53
            or row["sponsor"] or arrivals._state(db, row) != "placed"):
        raise ValueError(_CHANGED)
    issuer, grant, method, args, op = org_peer_hosts.principal(db, now, row, host, job)
    try:
        org_peers._only(args, ("people",))
        if (method != "launch_workers" or not isinstance(args["people"], list)
                or not 1 <= len(args["people"]) <= 99):
            raise ValueError(_CHANGED)
        people = [wire.profile(person) for person in args["people"]]
        index = data.get("index")
        if "index" in data and (type(index) is not int or not 0 <= index < len(people)):
            raise ValueError(_CHANGED)

        def operation(i):
            return "job-" + digest([host, job, op, i])

        if checking:
            active = _authority(db, now, issuer, grant)
            completed = data.get("completed", 0)
            mode = data.get("mode", "")
            recover = data.get("recover")
            if (type(completed) is not int or not 0 <= completed < len(people)
                    or "completed" in data and (index is not None or not mode)
                    or "recover" in data and (index is not None or mode != "private" or not arrivals._hex(recover, 64))):
                return dict(current=False)
            if mode not in ("", "email", "private") or mode == "email" and not _mail_key(get_key):
                return dict(current=False)
            installed = org_peer_access.installed(db, "org_recruitment")
            needed = 0
            for i in range(len(people)) if index is None else (index,):
                old = installed and db.execute("""SELECT * FROM org_recruitment WHERE issuer=? AND operation=?""",
                    (issuer["id"], digest(operation(i)))).fetchone()
                if not old:
                    if i < completed:
                        return dict(current=False)
                    needed += 1
                else:
                    receipt = _resume(db, now, old, grant, mode, people[i], completed=i < completed,
                                      recover=recover if i == completed else None)
                    if receipt is None:
                        return dict(current=False)
                    if receipt.get("expired"):
                        return dict(current=False, expired=True)
                    # A committed invitation uses no *new* capacity. Reconcile this
                    # exact position and checkpoint it before considering siblings.
                    if mode and index is None and i == completed and receipt:
                        return dict(current=True, **receipt)
            if needed <= _capacity(db, now, issuer["batch"], grant, active)["available"]:
                return dict(current=True)
            if mode and index is None and needed == len(people) - completed:
                return dict(current=False, unissued=True)
            return dict(current=False)
    except ValueError:
        if checking:
            return dict(current=False)
        raise
    person = people[index]
    payload = dict(grant=grant, operation=operation(index))
    if "email" in data:
        payload.update(action="email", email=data["email"], note=_note(person))
    else:
        payload.update(action="private", identity=data["identity"], public_key=data["public_key"])
    result = exchange(db, now, issuer, payload, get_key, profile=digest(person))
    if result["state"] == "invited":
        reference = wire._destination(result["invitation"])[1]
        result["expires"] = db.execute("SELECT expires FROM org_arrivals WHERE reference=?",
                                        (reference,)).fetchone()[0]
    return result


def exchange(db, now, row, data, get_key, *, profile=""):
    """Only called after the application signature and serial have been checked."""
    action = data.get("action")
    if action in ("eligible", "fulfill"):
        return _host(db, now, row, data, get_key)
    active = _authority(db, now, row, data.get("grant"))
    common = ("action", "grant", "operation")
    if action == "options":
        org_peers._only(data, ("action", "grant"))
        capacity = _capacity(db, now, row["batch"], data["grant"], active)
        return dict(private=True, email=bool(_mail_key(get_key)), **capacity, **_plan(db, data["grant"]))
    elif action == "plan":
        org_peers._only(data, (*common, "plan", "departments"))
    elif action == "private":
        org_peers._only(data, (*common, "identity", "public_key"))
    elif action == "email":
        org_peers._only(data, (*common, "email"), ("note",))
    else:
        raise ValueError(_CHANGED)
    _install(db)
    key = _mail_key(get_key) if action == "email" else None
    if action == "email" and not key:
        raise store.Conflict("Email invitations are unavailable.")
    operation = digest(identifier(data["operation"]))
    checksum = (hmac.digest(key, encode(["recruit-v1", data]).encode(), "sha256").hex()
                if action == "email" else digest(data))
    old = db.execute("SELECT * FROM org_recruitment WHERE issuer=? AND operation=?",
                     (row["id"], operation)).fetchone()
    if old:
        if (old["grant"] != data["grant"] or old["profile"] != profile
                or not hmac.compare_digest(old["checksum"], checksum)):
            raise store.Conflict(_CHANGED)
    elif action != "plan" and not _capacity(db, now, row["batch"], data["grant"], active)["available"]:
        raise store.Conflict("Review the current roster and pending invitations before recruiting.")
    if action == "plan":
        if not old:
            if data["plan"] != _plan(db, data["grant"])["plan"]:
                raise store.Conflict(_CHANGED)
            org_team_plan.replace(db, data["departments"])
        result, reference = dict(state="planned"), None
    elif action == "private":
        result, reference = _private(db, now, row["batch"], data, old)
    else:
        result, reference = _email(db, now, row["batch"], data, old, key)
    if not old:
        db.execute("INSERT INTO org_recruitment VALUES(?,?,?,?,?,?,?,?)",
                   (row["id"], operation, checksum, data["grant"], reference, action, profile, now))
    return result
