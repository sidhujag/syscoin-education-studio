"""Optional work guidance for one appointment, separate from personal memory and authority."""

from . import org_founder, org_peer_access, org_roster, org_store as store
from .agent_store import digest


def _assignment(db, actor):
    try:
        path = org_roster._lineage(db, actor)
    except ValueError:
        return None
    if db.execute("SELECT 1 FROM org_reading WHERE member_id=?", (actor,)).fetchone():
        return None
    arrival = ()
    if org_peer_access.installed(db, "org_arrivals"):
        placed = db.execute("""SELECT reference, identity, state FROM org_arrivals
            WHERE member=? ORDER BY id DESC LIMIT 1""", (actor,)).fetchone()
        if placed:
            if placed["state"] != "placed":
                return None
            arrival = tuple(placed)
    if not arrival and org_founder.independent(db):
        return None
    # Reuse placement revisions so moving out and back cannot revive old instructions.
    revisions = {}
    if org_peer_access.installed(db, "org_peer_positions"):
        keys = ",".join("?" for _ in path)
        revisions = dict(db.execute(f"SELECT actor,revision FROM org_peer_positions WHERE actor IN ({keys})",
                                    tuple(p["id"] for p in path)))
    chain = [(p["id"], p["rank"], p["role"], p["sector"], p["created_at"], revisions.get(p["id"], 0))
             for p in path]
    return digest([chain, arrival])


def _saved(db, actor):
    if org_peer_access.installed(db, "org_role_briefs"):
        return db.execute("SELECT * FROM org_role_briefs WHERE actor=?", (actor,)).fetchone()


def profile(db, actor):
    """Owner-only edit state. A new appointment starts blank."""
    assignment = _assignment(db, actor)
    if assignment:
        row = _saved(db, actor)
        return dict(member=actor, assignment=assignment, revision=row["revision"] if row else 0,
                    text=row["body"] if row and row["assignment"] == assignment else "")


def current(db, actor):
    """Look up the current recipient only when there is guidance to share."""
    row = _saved(db, actor)
    if row and row["body"] and row["assignment"] == _assignment(db, actor):
        return row["body"]
    return ""


def save(db, request):
    if (set(request) != {"member", "assignment", "revision", "text"}
            or not isinstance(request["member"], str) or not isinstance(request["assignment"], str)
            or type(request["revision"]) is not int or request["revision"] < 0):
        raise ValueError("Choose a current assignment and its saved revision.")
    actor = request["member"]
    body = store.clean(request["text"], 800, "role guidance", optional=True)
    old = profile(db, actor)
    if not old or old["assignment"] != request["assignment"] or old["revision"] != request["revision"]:
        raise store.Conflict("This assignment changed. Check its current guidance before saving.")
    if body == old["text"]:
        return old
    org_peer_access.install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS org_role_briefs(
        actor TEXT PRIMARY KEY REFERENCES org_members(id), assignment TEXT NOT NULL,
        revision INTEGER NOT NULL, body TEXT NOT NULL)""")
    revision = old["revision"] + 1
    db.execute("""INSERT INTO org_role_briefs VALUES(?,?,?,?)
        ON CONFLICT(actor) DO UPDATE SET assignment=excluded.assignment,
            revision=excluded.revision,body=excluded.body""", (actor, old["assignment"], revision, body))
    return dict(old, text=body, revision=revision)
