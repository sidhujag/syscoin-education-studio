"""The owner's collaboration switch is independent of their inference host.

Missing collaboration state is unavailable, never implicit host authority.
A new scope never revives a prior authorization.
"""
from . import org_store as store, org_roster


def access(db, ctl=None):
    ctl = ctl if ctl is not None else store.settings(db)
    row = None
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_shared_work'").fetchone():
        row = db.execute("SELECT enabled,revision FROM org_shared_work WHERE id=1").fetchone()
    if row:
        return dict(enabled=bool(row[0]), explicit=True, revision=row[1], goal=ctl["goal"],
                    epoch=["shared", row[1]])
    return dict(enabled=False, explicit=False, revision=0,
                goal=ctl["goal"], epoch=["shared", 0])


def summary(db, ctl):
    state = access(db, ctl)
    return {key: state[key] for key in ("enabled", "explicit", "goal", "revision")}


def change(db, now, goal, enabled, *, initial=False):
    """Already serialized and approved by the owner. No grant or call is made here."""
    existing=access(db)
    if (initial and (existing["explicit"] or enabled)) or (not initial and not existing["explicit"]):
        raise store.Conflict("Shared work is unavailable.")
    from . import org_peer_access
    org_peer_access.install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS org_shared_work(
        id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL, revision INTEGER NOT NULL)""")
    # Changing back to an earlier objective must not resume the external
    # workers' old permission.
    db.execute("""CREATE TRIGGER IF NOT EXISTS org_share_direction
        AFTER UPDATE OF goal ON org_control WHEN NEW.goal IS NOT OLD.goal
        BEGIN UPDATE org_shared_work SET enabled=0,revision=revision+1; END""")
    old = store.settings(db)
    if goal != old["goal"]:
        db.execute("""UPDATE org_control SET goal=?,version=version+1,epoch=epoch+1 WHERE id=1""", (goal,))
    if initial:
        db.execute("INSERT INTO org_shared_work VALUES(1,?,1)", (enabled,))
    elif db.execute("UPDATE org_shared_work SET enabled=?,revision=revision+1 WHERE id=1", (enabled,)).rowcount!=1:
        raise store.Conflict("Shared work is unavailable.")
    store.event(db, now, "owner", "control", "Shared work opened" if enabled else "Shared work paused",
                goal, peer=org_roster.coordinator(db))
