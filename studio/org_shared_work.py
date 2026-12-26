"""The owner's collaboration switch is independent of their inference host.

Missing collaboration state is unavailable, never implicit host authority.
A new scope never revives a prior authorization.
"""
from . import org_store as store, org_roster


def access(db, ctl=None):
    ctl = ctl if ctl is not None else store.settings(db)
    row = db.execute("SELECT enabled,revision FROM org_shared_work WHERE id=1").fetchone()
    if row:
        return dict(enabled=bool(row[0]), explicit=True, revision=row[1], goal=ctl["goal"],
                    epoch=["shared", row[1]])
    return dict(enabled=False, explicit=False, revision=0,
                goal=ctl["goal"], epoch=["shared", 0])


def summary(db, ctl):
    state = access(db, ctl)
    return {key: state[key] for key in ("enabled", "explicit", "goal", "revision")}


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_shared_work(
        id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL, revision BIGINT NOT NULL)""")
    # Restoring an earlier objective must never revive an old collaboration grant.
    db.execute("""CREATE OR REPLACE FUNCTION org_share_direction_change() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE org_shared_work SET enabled=0,revision=revision+1;
            RETURN NEW;
        END
        $$""")
    db.execute("""CREATE OR REPLACE TRIGGER org_share_direction
        AFTER UPDATE OF goal ON org_control FOR EACH ROW
        WHEN (NEW.goal IS DISTINCT FROM OLD.goal) EXECUTE FUNCTION org_share_direction_change()""")


def change(db, now, goal, enabled, *, initial=False):
    """Already serialized and approved by the owner. No grant or call is made here."""
    existing=access(db)
    if (initial and (existing["explicit"] or enabled)) or (not initial and not existing["explicit"]):
        raise store.Conflict("Shared work is unavailable.")
    old = store.settings(db)
    if goal != old["goal"]:
        db.execute("""UPDATE org_control SET goal=%s,version=version+1,epoch=epoch+1 WHERE id=1""", (goal,))
    if initial:
        db.execute("INSERT INTO org_shared_work VALUES(1,%s,1)", (int(enabled),))
    elif db.execute("UPDATE org_shared_work SET enabled=%s,revision=revision+1 WHERE id=1", (int(enabled),)).rowcount!=1:
        raise store.Conflict("Shared work is unavailable.")
    store.event(db, now, "owner", "control", "Shared work opened" if enabled else "Shared work paused",
                goal, peer=org_roster.coordinator(db))
