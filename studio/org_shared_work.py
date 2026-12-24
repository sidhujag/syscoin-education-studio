"""The owner's collaboration switch is independent of their inference host.

Old teams retain their original Stop contract until the owner explicitly
opens or pauses sharing. A new scope never revives a prior authorization.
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
    return dict(enabled=bool(ctl["enabled"]), explicit=False, revision=0,
                goal=ctl["goal"], epoch=ctl["epoch"])


def summary(db, ctl):
    state = access(db, ctl)
    enabled = state["enabled"]
    if not state["explicit"]:
        # An owner must open invitations before a new workspace is shared.
        from . import org_peer_access
        enabled = enabled and org_peer_access.active(db)
    return dict(enabled=enabled, explicit=state["explicit"], goal=state["goal"], revision=state["revision"])


def change(db, now, goal, enabled):
    """Already serialized and approved by the owner. No grant or call is made here."""
    from . import org_peer_access
    org_peer_access.install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS org_shared_work(
        id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL, revision INTEGER NOT NULL)""")
    # Also covers changes through Start or an older build. Changing back to an
    # earlier objective must not resume the external workers' old permission.
    db.execute("""CREATE TRIGGER IF NOT EXISTS org_share_direction
        AFTER UPDATE OF goal ON org_control WHEN NEW.goal IS NOT OLD.goal
        BEGIN UPDATE org_shared_work SET enabled=0,revision=revision+1; END""")
    old = store.settings(db)
    if goal != old["goal"]:
        db.execute("""UPDATE org_control SET goal=?,version=version+1,epoch=epoch+1 WHERE id=1""", (goal,))
    db.execute("""INSERT INTO org_shared_work VALUES(1,?,1)
        ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled,revision=revision+1""", (enabled,))
    store.event(db, now, "owner", "control", "Shared work opened" if enabled else "Shared work paused",
                goal, peer=org_roster.coordinator(db))
