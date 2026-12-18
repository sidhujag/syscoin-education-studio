"""Send only the new text of a DM to the same member's current Meet session.

The chat is the only copy. No earlier messages, quote targets or attachments
are looked up. Each send and acknowledgement belongs to exactly one visit.
"""
import re

from . import org_attendance, org_chat, org_spoken, org_store as store


LIFETIME = 45


class AwaitingHeartbeat(Exception):
    """The same visit is still active but cannot receive a new frame yet."""


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_meet_chat'").fetchone()


def _visit(db,actor,now,reference):
    row=org_attendance._current(db,actor,now)
    if row and org_attendance._reference(row)==reference and row["state"]=="active":
        return db.execute("""SELECT * FROM org_calls WHERE ticket=? AND actor=? AND channel='Meet'
            AND room=? AND room!='' AND status='live' AND expires>?
            AND remote NOT IN ('','pending')""",(row["ticket"],actor,row["room"],now)).fetchone()


def _fresh(call,now,grace=0):
    return call["last_ping"] is not None and call["last_ping"]>=now-40-grace


def _connected(db,actor,now,reference,*,saving=False):
    call=_visit(db,actor,now,reference)
    if call and _fresh(call,now,grace=10 if saving else 0):
        return call


def queue(db,now,actor,message,reference):
    if not isinstance(reference,str) or not re.fullmatch(r"[0-9a-f]{20}",reference):
        raise ValueError("Choose the current Meet visit.")
    # A displayed visit may be up to ten seconds old. A momentarily late
    # heartbeat can delay delivery but must not eat the owner's follow-up.
    # Both claim and send require a fresh heartbeat.
    call=_connected(db,actor,now,reference,saving=True)
    if not org_attendance.installed(db):
        org_spoken.install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS org_meet_chat(
        message INTEGER PRIMARY KEY REFERENCES org_events(id), call INTEGER REFERENCES org_calls(id),
        reference TEXT NOT NULL, deadline INTEGER NOT NULL, sent INTEGER, received INTEGER)""")
    db.execute("""CREATE INDEX IF NOT EXISTS org_meet_chat_ready ON org_meet_chat(call,message)
                  WHERE sent IS NULL AND call IS NOT NULL""")
    db.execute("INSERT INTO org_meet_chat(message,call,reference,deadline) VALUES(?,?,?,?)",
               (message,call["id"] if call else None,reference,
                min(now+LIFETIME,call["expires"]) if call else now))


def reply(db,actor,report):
    """A member's own reply belongs to Live only if all inputs belong to this visit."""
    if not _installed(db):
        return
    # Multiple parts of the same answer can be bound in one transaction.
    # A mixed answer must never carry an older, chat-only question into Meet.
    # Private text inference also expands an explicit quote. Treat its source
    # as another input even though the owner's newly typed text can go alone.
    db.execute("DELETE FROM org_meet_chat WHERE message=? AND sent IS NULL",(report,))
    db.execute("""INSERT OR IGNORE INTO org_meet_chat(message,call,reference,deadline)
        SELECT e.id,c.call,c.reference,min(v.expires,e.created_at+?)
        FROM org_events e JOIN org_chat_answers a ON a.report=e.id
        JOIN org_events q ON q.id=a.message
        LEFT JOIN org_meet_chat c ON c.message=a.message AND (q.reply_to IS NULL OR EXISTS(
            SELECT 1 FROM org_meet_chat src JOIN org_events e ON e.id=src.message
            WHERE src.message=q.reply_to AND src.call=c.call AND src.reference=c.reference
            """+org_chat.replay_filter(db)+"""))
        LEFT JOIN org_calls v ON v.id=c.call
        WHERE e.id=? AND e.member_id=? AND e.body!=''
        GROUP BY e.id HAVING count(*)=count(c.call) AND count(DISTINCT c.call)=1
        AND count(DISTINCT c.reference)=1 AND v.actor=e.member_id
        AND v.status='live' AND v.expires>e.created_at""",(LIFETIME,report,actor))


def offer(db,actor,now,sources,info):
    """Let the text answer know which messages the current voice session got."""
    if not sources or not _installed(db):
        return
    rows=db.execute("""SELECT message FROM org_meet_chat WHERE reference=?
        AND message IN (SELECT value FROM json_each(?)) ORDER BY message""",
        (info["reference"],store.compact(sources)))
    items=[dict(id=r[0],member_id="owner") for r in rows]
    if items:
        annotate(db,now,actor,items)
        info["live_messages"]=[dict(id=m["id"],delivery=m["meet_delivery"]) for m in items
                               if "meet_delivery" in m]


def annotate(db,now,actor,items):
    """Only a correlated provider acknowledgement means the Live model received the message."""
    selected={m["id"]:m for m in items if m.get("member_id")=="owner" and not m.get("held")}
    if not selected or not _installed(db):
        return
    # A slow heartbeat can recover before the deadline. Only terminal
    # changes make the original visit ineligible for the rest of its life.
    visits=set()
    if org_attendance.installed(db):
        visits={(v["id"],org_attendance._reference(v)) for v in db.execute(
            """SELECT c.id,a.ticket,a.revision FROM org_calls c JOIN org_attendance a ON c.ticket=a.ticket
               WHERE c.actor=? AND a.state='active' AND c.status='live' AND c.expires>? AND a.expires>?""",
            (actor,now,now))}
    for row in db.execute("""SELECT c.* FROM org_meet_chat c JOIN org_events e ON e.id=c.message
            WHERE e.peer_id=? AND e.member_id='owner' AND e.kind='message'
            AND c.message IN (SELECT value FROM json_each(?))""",(actor,store.compact(list(selected)))):
        live=(row["call"],row["reference"]) in visits and now<row["deadline"]
        selected[row["message"]]["meet_delivery"]=(
            "received" if row["received"] is not None else
            "pending" if live and (row["sent"] is None or now<row["sent"]+6) else
            "unconfirmed" if row["sent"] is not None else "missed")


def pending(db,ticket,now):
    """Piggyback on the room's existing privacy poll. No idle write transaction."""
    return bool(_installed(db) and db.execute("""SELECT 1 FROM org_calls v JOIN org_meet_chat c ON c.call=v.id
        WHERE v.ticket=? AND c.sent IS NULL AND c.deadline>? LIMIT 1""",(ticket,now)).fetchone())


def claim(db,now,invite,bot,deployment,revision):
    """Commit the original send before touching the socket. Never infer delivery from a write."""
    if not _installed(db):
        return
    row=db.execute("""SELECT c.* FROM org_meet_chat c JOIN org_calls v ON v.id=c.call
            JOIN org_events e ON e.id=c.message
            JOIN org_attendance a ON a.ticket=v.ticket
            JOIN org_members m ON m.id=v.actor
            WHERE v.ticket=? AND v.deployment=? AND v.revision=? AND v.actor=? AND v.room=?
            AND a.binding=? AND a.bot=? AND m.active AND m.sector=v.sector
            AND ((e.member_id='owner' AND e.kind='message' AND e.peer_id=v.actor)
                OR e.member_id=v.actor)
            AND c.sent IS NULL AND c.deadline>? ORDER BY c.message LIMIT 1""",
            (invite.ticket,deployment,revision,invite.actor,invite.room,invite.binding,bot,now)).fetchone()
    if not row:
        return
    call=_connected(db,invite.actor,now,row["reference"])
    if not call or call["id"]!=row["call"]:
        return
    from . import cloud_calendar
    cloud_calendar.verify(db,invite.actor,invite.address)
    if not db.execute("UPDATE org_meet_chat SET sent=? WHERE message=? AND sent IS NULL",
                      (now,row["message"])).rowcount:
        return
    return row["message"],row["deadline"]


def current(db,invite,message,now):
    """Read the DM only after the committed claim and a fresh attendance check."""
    row=db.execute("""SELECT c.call,c.reference,e.member_id,e.body FROM org_meet_chat c
        JOIN org_calls v ON v.id=c.call JOIN org_events e ON e.id=c.message
        JOIN org_chat_log l ON l.event_id=e.id AND l.thread=?
        WHERE c.message=? AND v.ticket=? AND c.sent IS NOT NULL AND c.received IS NULL
        AND c.deadline>? AND ((e.kind='message' AND e.member_id='owner' AND e.peer_id=?)
          OR (e.member_id=? """+org_chat.replay_filter(db)+"))",
        ("dm:"+invite.actor,message,invite.ticket,now,invite.actor,invite.actor)).fetchone()
    if (row and (call:=_visit(db,invite.actor,now,row["reference"]))
            and call["id"]==row["call"] and message not in org_chat._held(db,now,[message])):
        if not _fresh(call,now):
            raise AwaitingHeartbeat
        return row["member_id"],row["body"]


def unsent(db,ticket,message,*,retry=False):
    """Only the claimant can prove it stopped before calling the socket."""
    db.execute("""UPDATE org_meet_chat SET sent=NULL,deadline=CASE WHEN ? THEN deadline ELSE 0 END
        WHERE message=? AND sent IS NOT NULL AND received IS NULL
        AND call=(SELECT id FROM org_calls WHERE ticket=?)""",(retry,message,ticket))


def received(db,ticket,message,now):
    db.execute("""UPDATE org_meet_chat SET received=? WHERE message=? AND sent IS NOT NULL
        AND received IS NULL AND call=(SELECT id FROM org_calls WHERE ticket=?)""",(now,message,ticket))
