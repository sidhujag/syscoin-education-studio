"""One owner-designated external coordinator, only when creating a new workspace."""
from contextlib import closing
import secrets
import sqlite3

from . import org_roster as roster, org_store as store


_CHANGED = "Refresh the coordinator invitation before continuing."


def initial(sources):
    """Always start from a fresh image. There is no conversion of a saved roster."""
    from . import cloud_assembly, org_arrivals, org_shared_work, pg_workspace
    image = pg_workspace._bootstrap(sources, pending_founder=True)
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(image)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN")
        batch = secrets.token_hex(16)
        now = store.member(db, "coordinator")["created_at"]
        db.execute("""CREATE TABLE org_founder(
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), batch TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1, reference TEXT NOT NULL DEFAULT '',
            email_ref TEXT NOT NULL DEFAULT '', expires INTEGER NOT NULL DEFAULT 0,
            claimed INTEGER REFERENCES org_arrivals(id))""")
        org_arrivals.install(db)
        db.execute("INSERT INTO org_founder(singleton,batch) VALUES(1,?)", (batch,))
        org_shared_work.change(db, now, store.settings(db)["goal"], False)
        db.execute(cloud_assembly._TABLE)
        db.execute("""INSERT INTO org_assembly(batch,state,created,version,roster,build,model,revision,cap,synced)
            SELECT ?,'active',?,version,'existing','','',0,0,1 FROM org_control""", (batch, now))
        db.commit()
        return db.serialize()


def independent(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_founder'").fetchone() is not None


def _owner(db):
    if independent(db):
        return db.execute("SELECT * FROM org_founder WHERE singleton=1").fetchone()


def pending(db):
    return independent(db) and db.execute(
        "SELECT 1 FROM org_founder WHERE singleton=1 AND claimed IS NULL").fetchone() is not None


def status(db, now, team):
    row = _owner(db)
    if not row:
        return
    waiting = row["claimed"] is None
    manual = waiting and not row["email_ref"] and now < row["expires"]
    team.update(independent=True, founder_pending=waiting, founder_revision=row["revision"],
                founder_manual_expires=row["expires"] if manual else 0, hosted=0, cap=0)
    if waiting:
        # Public masked-list ID only. A later manual invitation can supersede
        # every displayed email without leaving an active manual code.
        team["founder_email_ref"] = row["email_ref"]
        team["placed"] = 0
        team["access"].update(can_change=False, can_edit_goal=False, preview="")


def _email(service, db, now, team, row, data):
    from . import cloud_email_invites
    action = data["action"]
    if action == "email_invite":
        # A duplicate request ID may replay a receipt without creating anything.
        # Never adopt an earlier worker's unrelated invitation as this one.
        if (now < row["expires"] or "proposal" in data
                or any(item["state"] == "pending" for item in team["email"]["invites"])):
            raise store.Conflict(_CHANGED)
    elif not row["email_ref"] or data.get("ref") != row["email_ref"]:
        raise store.Conflict(_CHANGED)
    cloud_email_invites.change(service, db, now, team, data)
    if action == "email_revoke":
        return "", "", 0
    # The sender issues a new private reference even when retaining an owner's
    # public reissue ID. Only the live generation can designate the coordinator.
    active = db.execute("""SELECT reference,ref,expires FROM org_email_invites
        WHERE batch=? AND state='pending' AND expires>?""", (row["batch"], now)).fetchall()
    if (len(active) != 1 or active[0]["reference"] == row["reference"]
            or action == "email_reissue" and active[0]["ref"] != row["email_ref"]):
        raise store.Conflict(_CHANGED)
    return tuple(active[0])


def change(service, db, now, team, data):
    """Run only inside the fresh owner check and the serialized assembly transaction."""
    from . import agent_arrival, org_arrivals
    row = _owner(db)
    if (not row or row["claimed"] is not None or data.get("founder") is not True
            or type(data.get("founder_revision")) is not int or data["founder_revision"] != row["revision"]
            or data.get("batch") != row["batch"] or row["batch"] != team["batch"]):
        raise store.Conflict(_CHANGED)
    data = {k:v for k,v in data.items() if k not in ("founder", "founder_revision")}
    action = data.get("action")
    response = {}
    if action in ("invite", "founder_revoke"):
        if set(data) != {"action", "batch"} or row["email_ref"] and now < row["expires"]:
            raise store.Conflict(_CHANGED)
        reference, email_ref, expires = "", "", 0
        if action == "invite":
            if not team["invite"]:
                raise store.Conflict(_CHANGED)
            code = org_arrivals.invite(db, now, batch=row["batch"])
            _, reference = agent_arrival._destination(code)
            expires = now + org_arrivals.TTL
            response = dict(invitation=code, expires=expires)
        elif row["email_ref"] or now >= row["expires"]:
            raise store.Conflict(_CHANGED)
    elif action in ("email_invite", "email_reissue", "email_revoke"):
        reference, email_ref, expires = _email(service, db, now, team, row, data)
    else:
        raise store.Conflict(_CHANGED)
    if row["reference"] and not row["email_ref"]:
        db.execute("DELETE FROM org_arrivals WHERE reference=? AND state='invited'", (row["reference"],))
    db.execute("""UPDATE org_founder SET reference=?,email_ref=?,expires=?,revision=revision+1
        WHERE singleton=1""", (reference, email_ref, expires))
    return response


def selected(db, now, invitation):
    """An ordinary invite, display name or claimed role never supplies founder authority."""
    row = _owner(db)
    if not row:
        return False
    if invitation["sponsor"] or invitation["batch"] != row["batch"]:
        raise store.Conflict(_CHANGED)
    if row["claimed"] is not None:
        return False
    if (row["reference"] != invitation["reference"] or now >= row["expires"]
            or not store.settings(db)["staffing"]
            or db.execute("SELECT 1 FROM org_arrivals WHERE member!='' OR submitted>0").fetchone()
            or db.execute("SELECT 1 FROM org_turns").fetchone()
            or db.execute("SELECT 1 FROM org_events WHERE kind IN ('message','handoff','group')").fetchone()):
        raise store.Conflict(_CHANGED)
    return True


def place(db, now, application):
    # Both manual and email claims arrive here after signature, invitation and
    # profile validation. Only display fields come from the applicant. Keep
    # their free-form statements in the application, outside the roster.
    profile = db.execute("""SELECT a.name,a.role,a.region FROM org_arrivals a
        JOIN org_founder f ON f.batch=a.batch AND f.reference=a.reference
        WHERE a.id=? AND a.state='submitted' AND a.sponsor='' AND f.claimed IS NULL""",
        (application,)).fetchone()
    if not profile:
        raise store.Conflict(_CHANGED)
    placeholder = roster._name_key(store.member(db, "coordinator")["name"])
    if roster._name_key(profile["name"]) != placeholder:
        roster._reserve_name(db, profile["name"], None)
        db.execute("DELETE FROM org_reserved_names WHERE name_key=? AND alias_number IS NULL",
                   (placeholder,))
    db.execute("""UPDATE org_members SET name=?,role=?,region=?,personality='',interests=''
        WHERE id='coordinator'""", tuple(profile))
    db.execute("""UPDATE org_arrivals SET state='placed',member='coordinator',placed=?
        WHERE id=?""", (now, application))
    db.execute("""UPDATE org_founder SET claimed=?,revision=revision+1 WHERE singleton=1""", (application,))
    # A stale owner draft written before the founder was confirmed must be reviewed.
    db.execute("UPDATE org_control SET version=version+1")
