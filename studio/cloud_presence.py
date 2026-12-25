"""Small, owner-only activity labels. Only current tracked calls count."""
import json

from . import org_store


def speaking(db, call, value, now):
    if type(value) is not bool:
        raise ValueError("Invalid voice activity.")
    # One current call marker per member. A replaced call cannot show
    # the prior call's speaking state.
    db.execute("""CREATE TABLE IF NOT EXISTS org_activity_now(
        actor TEXT, source TEXT, ref INTEGER, phase TEXT, detail TEXT,
        PRIMARY KEY(actor,source)) WITHOUT ROWID""")
    db.execute("INSERT OR REPLACE INTO org_activity_now VALUES(?,?,?,?,?)",
               (call["actor"],"call",call["id"],"Speaking" if value else "",
                org_store.compact({"threads":[],"groups":[],"at":now})))


def read(db, now):
    active = {}
    def add(actor, phase):
        active.setdefault(actor,[]).append({"label":phase})
    objects = {r[0] for r in db.execute("""SELECT name FROM sqlite_master
               WHERE type='table' OR (type='index' AND name='org_calls_presence')""")}
    # Each call marker belongs to the latest exact call of its actor.
    # Join those current rows by the existing primary key; never load or
    # parse an archive of retired markers during an owner dashboard poll.
    marked = "org_activity_now" in objects
    marker_fields = "m.phase,m.detail" if marked else "NULL AS phase,NULL AS detail"

    marker_join = (" LEFT JOIN org_activity_now m ON m.actor=c.actor AND m.source='call' AND m.ref=c.id"
                   if marked else "")

    if "org_calls" in objects:
        # The planner can prefer a full rowid scan to avoid the tiny current
        # result's sort. Require the expiry seek once the writer installs it.
        # Older read-only snapshots keep the unindexed call fallback.
        seek = " INDEXED BY org_calls_presence" if "org_calls_presence" in objects else ""
        for call in db.execute(f"""SELECT c.id,c.actor,c.channel,c.status,c.last_ping,{marker_fields}
                   FROM org_calls c{seek}{marker_join}
                   WHERE c.status IN ('opening','live') AND c.expires>? AND
                   ((c.status='opening' AND c.start>?-CASE WHEN c.room='' THEN 120 ELSE 320 END)
                    OR (c.status='live' AND coalesce(c.last_ping,c.start)>?)) ORDER BY c.id""",(now,now,now-45)):
            speaking_now = call["phase"] and json.loads(call["detail"]).get("at",0)>now-6
            label = "Connecting" if call["status"]=="opening" else "In Meet" if call["channel"]=="Meet" else "On a call"
            add(call["actor"],"Speaking" if speaking_now else label)
    return active


def reported(db, now):
    """Independent self-reports are separate from current tracked server work."""
    from . import org_presence
    return org_presence.current(db, now)
