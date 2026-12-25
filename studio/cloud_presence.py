"""Small, owner-only activity labels. Only current leases and calls count."""
import json

from . import org_compute, org_sessions, org_store


def _mark(db, actor, source, key, phase, *, threads=(), groups=(), at=0):
    # At most one current call and ordinary turn per member. A replaced lease
    # cannot show an old operation or reply target.
    db.execute("""CREATE TABLE IF NOT EXISTS org_activity_now(
        actor TEXT, source TEXT, ref INTEGER, phase TEXT, detail TEXT,
        PRIMARY KEY(actor,source)) WITHOUT ROWID""")
    db.execute("INSERT OR REPLACE INTO org_activity_now VALUES(?,?,?,?,?)",
               (actor,source,key,phase,org_store.compact({
                   "threads":sorted(threads),"groups":groups,"at":at})))


def turn(db, actor, key, context, *, lookup):
    posts = [*context.get("messages",()),*(m for g in context.get("group_chats",()) for m in g["posts"])]
    ids = [m["id"] for m in posts if m.get("body") and not m.get("held_event")]
    threads = [r[0] for r in db.execute("""SELECT DISTINCT l.thread FROM org_chat_log l
               JOIN org_events e ON e.id=l.event_id WHERE e.member_id!=?
               AND l.event_id IN (SELECT value FROM json_each(?))""",(actor,org_store.compact(ids)))] if ids else []
    if lookup:
        phase = "Checking memory"
    elif threads:
        phase = "Reading messages"
    elif context.get("decision_request"):
        phase = "Considering a decision"
    elif context.get("quality_inbox") or context.get("review_due"):
        phase = "Reviewing work"
    else:
        phase = "Thinking"
    groups = [(g["id"],g["revision"]) for g in context.get("group_chats",())]
    _mark(db,actor,"turn",key,phase,threads=threads,groups=groups)


def speaking(db, call, value, now):
    if type(value) is not bool:
        raise ValueError("Invalid voice activity.")
    _mark(db,call["actor"],"call",call["id"],"Speaking" if value else "",at=now)


def read(db, now):
    active = {}
    def add(actor, phase, threads=()):
        item = {"label":phase}
        if threads:
            item["threads"] = threads
        active.setdefault(actor,[]).append(item)
    objects = {r[0] for r in db.execute("""SELECT name FROM sqlite_master
               WHERE type='table' OR (type='index' AND name='org_calls_presence')""")}
    marks = {}
    if "org_activity_now" in objects:
        marks = {(src,key):(phase,json.loads(detail)) for src,key,phase,detail in
                 db.execute("SELECT source,ref,phase,detail FROM org_activity_now")}
    if "org_calls" in objects:
        # The planner can prefer a full rowid scan to avoid the tiny current
        # result's sort. Require the expiry seek once the writer installs it.
        # Older read-only snapshots still use the original call query.
        seek = " INDEXED BY org_calls_presence" if "org_calls_presence" in objects else ""
        for call in db.execute(f"""SELECT id,actor,channel,status,last_ping FROM org_calls{seek}
                   WHERE status IN ('opening','live') AND expires>? AND
                   ((status='opening' AND start>?-CASE WHEN room='' THEN 120 ELSE 320 END)
                    OR (status='live' AND coalesce(last_ping,start)>?)) ORDER BY id""",(now,now,now-45)):
            marker = marks.get(("call",call["id"]))
            speaking_now = marker and marker[0] and marker[1].get("at",0)>now-6
            label = "Connecting" if call["status"]=="opening" else "In Meet" if call["channel"]=="Meet" else "On a call"
            add(call["actor"],"Speaking" if speaking_now else label)
    # Keep presence tied to active leases even when a worker has thousands of
    # historical turns/reasons. SQLite needs the exact partial-index predicate.
    for actor, in db.execute("""SELECT t.member_id FROM org_turns t
              CROSS JOIN org_reasoning r ON r.turn_id=t.id JOIN org_control c ON c.id=1 AND c.epoch=t.epoch
              WHERE NOT c.enabled AND t.status IN ('preparing','working')
                AND t.status='working' AND t.deadline>? AND r.reason='Private reply'""",(now,)):
        add(actor,"Replying",["dm:"+actor])
    if "org_coding" in objects:
        for actor, state, turn_id in db.execute("""SELECT engineer_id,status,turn_id FROM org_coding j
                  JOIN org_control c ON c.id=1 AND j.epoch=c.epoch
                  WHERE c.enabled AND j.status IN ('working','testing') AND j.deadline>?""",(now,)):
            add(actor,"Running tests" if state=="testing" else "Coding" if turn_id else "Reading code")
    if org_sessions.policy(db):
        for actor,kind in db.execute("""SELECT actor,kind FROM org_sessions WHERE epoch=(SELECT epoch FROM org_control WHERE enabled) AND state='running' AND cancel=0
                  AND started>?-CASE WHEN effort='persistent' THEN ? ELSE ? END""",
                  (now,org_sessions.PERSISTENT_WINDOW,org_sessions.QUICK_WINDOW)):
            add(actor,{"research":"Researching","review":"Reviewing","check":"Checking results"}.get(kind,"Working"))
    if org_compute.installed(db):
        for row in db.execute("SELECT DISTINCT actor FROM org_compute WHERE epoch=(SELECT epoch FROM org_control WHERE enabled) AND state='running' AND deadline>?",(now,)):
            add(row[0],"Running a job")
    for actor,key in db.execute("""SELECT t.member_id,t.id FROM org_turns t
            JOIN org_control c ON c.id=1 AND c.epoch=t.epoch
            WHERE c.enabled AND t.status IN ('preparing','working')
                AND t.status='working' AND t.deadline>?""",(now,)):
        if ("turn",key) in marks:
            phase,detail = marks["turn",key]
            if all(db.execute("""SELECT 1 FROM org_chat_members m JOIN org_chat_groups g ON m.group_id=g.id
                     WHERE g.id=? AND g.revision=? AND m.member_id=?""",(group,rev,actor)).fetchone()
                   for group,rev in detail.get("groups",[])):
                add(actor,phase,detail["threads"])
    return active


def reported(db, now):
    """Independent self-reports are separate from current tracked server work."""
    from . import org_presence
    return org_presence.current(db, now)
