"""Send only the new text of a DM to the same member's current Meet session.

The chat is the only copy. Source checks never append earlier messages, quote
targets or attachments. Each send and acknowledgement belongs to one visit.
"""
import re

from . import org_attendance, org_chat, org_peer_access, org_spoken, org_store as store
from .agent_store import digest


LIFETIME = 45


class AwaitingHeartbeat(Exception):
    """The same visit is still active but cannot receive a new frame yet."""


def _installed(db):
    return db.table_exists("org_meet_chat")


def install(db):
    """Install current exact typed Meet DM route, exposure and speech proofs."""
    db.execute("""CREATE TABLE IF NOT EXISTS org_meet_chat(
        message BIGINT PRIMARY KEY REFERENCES org_events(id), call BIGINT REFERENCES org_calls(id),
        reference TEXT NOT NULL, deadline BIGINT NOT NULL, sent BIGINT, received BIGINT)""")
    db.execute("""CREATE INDEX IF NOT EXISTS org_meet_chat_ready ON org_meet_chat(call,message)
                  WHERE sent IS NULL AND call IS NOT NULL""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_meet_context_sources(
        report BIGINT NOT NULL REFERENCES org_meet_chat(message) ON DELETE CASCADE,
        source BIGINT NOT NULL REFERENCES org_events(id), amended INTEGER NOT NULL,
        PRIMARY KEY(report,source))""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_meet_speech_replies(
        report BIGINT PRIMARY KEY REFERENCES org_meet_chat(message) ON DELETE CASCADE,
        source BIGINT NOT NULL REFERENCES org_events(id), stamp TEXT NOT NULL)""")


def _visit(db,actor,now,reference):
    row=org_attendance._current(db,actor,now)
    if row and org_attendance._reference(row)==reference:
        return live_call(db,row,now)


def live_call(db,row,now):
    """Bind the current attendance row to a call in this same transaction."""
    if row["state"]=="active":
        return db.execute("""SELECT * FROM org_calls WHERE ticket=%s AND actor=%s AND channel='Meet'
            AND room=%s AND room!='' AND status='live' AND expires>%s
            AND remote NOT IN ('','pending')""",(row["ticket"],row["actor"],row["room"],now)).fetchone()


def fresh(call,now,grace=0):
    return call["last_ping"] is not None and call["last_ping"]>=now-40-grace


def _connected(db,actor,now,reference,*,saving=False):
    call=_visit(db,actor,now,reference)
    if call and fresh(call,now,grace=10 if saving else 0):
        return call


def _private_media(db,*messages):
    """Follow only recorded quotes, answer inputs and worker references, never file contents."""
    if not org_peer_access.installed(db,"org_private_media"):
        return False
    refs=""
    if org_peer_access.installed(db,"org_arrival_references"):
        refs="UNION SELECT r.message FROM org_arrival_references r WHERE r.report=s.id"
    if org_peer_access.installed(db,"org_meet_context_sources"):
        refs+=" UNION SELECT r.source FROM org_meet_context_sources r WHERE r.report=s.id"
    return bool(db.execute(f"""WITH RECURSIVE sources(id) AS (
        SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb)
        UNION SELECT edge.id FROM sources s CROSS JOIN LATERAL (
            SELECT e.reply_to AS id FROM org_events e WHERE e.id=s.id AND e.reply_to IS NOT NULL
            UNION SELECT a.message FROM org_chat_answers a WHERE a.report=s.id
            {refs}
        ) edge)
        SELECT 1 FROM sources s JOIN org_private_media m ON m.event=s.id LIMIT 1""",
        (store.compact(sorted(messages)),)).fetchone())


def queue(db,now,actor,message,reference):
    if not isinstance(reference,str) or not re.fullmatch(r"[0-9a-f]{20}",reference):
        raise ValueError("Choose the current Meet visit.")
    if _private_media(db,message):
        return
    # A displayed visit may be up to ten seconds old. A momentarily late
    # heartbeat can delay delivery but must not eat the owner's follow-up.
    # Both claim and send require a fresh heartbeat.
    call=_connected(db,actor,now,reference,saving=True)
    if not org_attendance.installed(db):
        org_spoken.install(db)
    db.execute("INSERT INTO org_meet_chat(message,call,reference,deadline) VALUES(%s,%s,%s,%s)",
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
    db.execute("DELETE FROM org_meet_chat WHERE message=%s AND sent IS NULL",(report,))
    db.execute("""INSERT INTO org_meet_chat(message,call,reference,deadline)
        SELECT e.id,min(c.call),min(c.reference),LEAST(min(v.expires),e.created_at+%s)
        FROM org_events e JOIN org_chat_answers a ON a.report=e.id
        JOIN org_events q ON q.id=a.message
        LEFT JOIN org_meet_chat c ON c.message=a.message AND (q.reply_to IS NULL OR EXISTS(
            SELECT 1 FROM org_meet_chat src JOIN org_events e ON e.id=src.message
            WHERE src.message=q.reply_to AND src.call=c.call AND src.reference=c.reference
            """+org_chat.replay_filter(db)+"""))
        LEFT JOIN org_calls v ON v.id=c.call
        WHERE e.id=%s AND e.member_id=%s AND e.body!=''
        GROUP BY e.id HAVING count(*)=count(c.call) AND count(DISTINCT c.call)=1
        AND count(DISTINCT c.reference)=1
        AND bool_and(v.actor=e.member_id AND v.status='live' AND v.expires>e.created_at)
        ON CONFLICT(message) DO NOTHING""",(LIFETIME,report,actor))


def context(db, actor, event):
    """An owner explicitly routed this message to one exact external audience."""
    if _installed(db):
        return db.execute("""SELECT c.call,c.reference FROM org_meet_chat c
            JOIN org_events e ON e.id=c.message
            JOIN org_calls v ON v.id=c.call AND v.actor=e.peer_id
            WHERE c.message=%s AND e.member_id='owner' AND e.peer_id=%s""",(event,actor)).fetchone()


def destination(db, actor, event, now):
    """The owner's exact explicit live visit, not the presence of any call."""
    routed=context(db,actor,event)
    if routed:
        call=_visit(db,actor,now,routed["reference"])
        if call and call["id"]==routed["call"]:
            from . import org_voice_access
            if org_voice_access.connected(db,call["ticket"],call["deployment"]):
                return routed["reference"]


def _exposure_current(db, call, reference, ids, now):
    # Actual exposed sources must still be visible to this exact visit.
    # A private media/evidence hold can arrive after generation or claim.
    if not ids:
        return True
    visible={r[0] for r in db.execute("""SELECT c.message FROM org_meet_chat c
        JOIN org_events e ON e.id=c.message
        WHERE c.call=%s AND c.reference=%s AND c.message IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))"""
        +org_chat.replay_filter(db),(call,reference,store.compact(sorted(ids))))}
    return (visible==set(ids) and not org_chat._held(db,now,ids)
            and not _private_media(db,*ids))


def restrict_reply(db, report, ids):
    """Retain actual exposed context only as an automatic-delivery boundary."""
    if not ids or not _installed(db):
        return
    row=db.execute("""SELECT c.call,c.reference,e.created_at FROM org_meet_chat c
        JOIN org_events e ON e.id=c.message WHERE c.message=%s AND c.sent IS NULL""",(report,)).fetchone()
    if not row:
        return
    if not _exposure_current(db,row["call"],row["reference"],ids,row["created_at"]):
        db.execute("DELETE FROM org_meet_chat WHERE message=%s AND sent IS NULL",(report,))
        return
    from . import org_chat_sources
    amended=org_chat_sources.replaced(db,ids)
    db.executemany("INSERT INTO org_meet_context_sources VALUES(%s,%s,%s)",
                   ((report,source,int(source in amended)) for source in sorted(ids)))


def _exposure_unchanged(db,row,message,now):
    if not org_peer_access.installed(db,"org_meet_context_sources"):
        return True
    # Earlier answers can themselves have opened sources no longer in the
    # bounded prompt window. Follow recorded exposure, not inferred facts.
    # UNION deduplicates each source/snapshot, including conflicting snapshots.
    sources={tuple(r) for r in db.execute("""WITH RECURSIVE exposure(source,amended) AS (
        SELECT source,amended FROM org_meet_context_sources WHERE report=%s
        UNION SELECT r.source,r.amended FROM exposure e
              JOIN org_meet_context_sources r ON r.report=e.source)
        SELECT source,amended FROM exposure""",(message,))}
    from . import org_chat_sources
    ids={source for source,_ in sources}
    amended=org_chat_sources.replaced(db,ids)
    return (_exposure_current(db,row["call"],row["reference"],ids,now)
            and all(bool(snapshot)==(source in amended) for source,snapshot in sources))


def context_current(db,call,reference,message,now):
    """An invalidated answer is private history, not ambient live context."""
    return (not _private_media(db,message)
            and _exposure_unchanged(db,dict(call=call,reference=reference),message,now))


def offer(db,actor,now,sources,info):
    """Let the text answer know which messages the current voice session got."""
    if not sources or not _installed(db):
        return
    rows=db.execute("""SELECT message FROM org_meet_chat WHERE reference=%s
        AND message IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb)) ORDER BY message""",
        (info["reference"],store.compact(sources)))
    items=[dict(id=r[0],member_id="owner") for r in rows]
    if items:
        annotate(db,now,actor,items)
        info["live_messages"]=[dict(id=m["id"],delivery=m["meet_delivery"]) for m in items
                               if "meet_delivery" in m]


def _stamp(db, row, now, anchor):
    grant=org_peer_access.Scope(db,now,row["member_id"]).grant
    return digest([row["call"],row["reference"],row["body"],grant,anchor])


def spoken_reply(db,report,anchor):
    """Keep a receipt only for a direct answer based on this visit's own words."""
    lines=anchor["speech"]
    if not _installed(db) or any(s["via"]!="Meet" for s in lines):
        return
    row=db.execute("""SELECT c.call,c.reference,e.member_id,e.body,e.created_at FROM org_meet_chat c
        JOIN org_events e ON e.id=c.message WHERE c.message=%s AND e.reply_to=%s
        """+org_chat.replay_filter(db),(report,anchor["id"])).fetchone()
    if not row:
        return
    refs=store.compact([s["ref"] for s in lines])
    if db.execute("""SELECT count(*) FROM org_spoken WHERE call=%s AND speaker!='draft'
            AND 'meet:'||note IN (SELECT value FROM jsonb_array_elements_text(%s::jsonb))""",(row["call"],refs)).fetchone()[0]!=len(lines):
        return
    db.execute("INSERT INTO org_meet_speech_replies VALUES(%s,%s,%s)",
               (report,anchor["id"],_stamp(db,row,row["created_at"],anchor)))


def _spoken_current(db,row,message,now):
    """Recheck the exact participant evidence only while sending this isolated answer."""
    if not org_peer_access.installed(db,"org_meet_speech_replies"):
        return False
    saved=db.execute("SELECT source,stamp FROM org_meet_speech_replies WHERE report=%s",(message,)).fetchone()
    if not saved:
        return False
    from . import org_agent_history
    source,stamp=saved
    try:
        items=org_agent_history.anchors(db,now,row["member_id"],source,[source])
        return len(items)==1 and _stamp(db,row,now,items[0])==stamp
    except ValueError:
        return False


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
               WHERE c.actor=%s AND a.state='active' AND c.status='live' AND c.expires>%s AND a.expires>%s""",
            (actor,now,now))}
    for row in db.execute("""SELECT c.* FROM unnest(%s::bigint[]) k(id)
            CROSS JOIN LATERAL (SELECT * FROM org_meet_chat WHERE message=k.id LIMIT 1) c
            CROSS JOIN LATERAL (SELECT id FROM org_events WHERE id=c.message
                AND peer_id=%s AND member_id='owner' AND kind='message' LIMIT 1) e""",(list(selected),actor)):
        live=(row["call"],row["reference"]) in visits and now<row["deadline"]
        selected[row["message"]]["meet_delivery"]=(
            "received" if row["received"] is not None else
            "pending" if live and (row["sent"] is None or now<row["sent"]+6) else
            "unconfirmed" if row["sent"] is not None else "missed")


def pending(db,ticket,now):
    """Piggyback on the room's existing privacy poll. No idle write transaction."""
    return bool(_installed(db) and db.execute("""SELECT 1 FROM org_calls v JOIN org_meet_chat c ON c.call=v.id
        WHERE v.ticket=%s AND c.sent IS NULL AND c.deadline>%s LIMIT 1""",(ticket,now)).fetchone())


def claim(db,now,invite,bot,deployment,revision,*,config=None):
    """Commit the original send before touching the socket. Never infer delivery from a write."""
    if not _installed(db):
        return
    row=db.execute("""SELECT c.* FROM org_meet_chat c JOIN org_calls v ON v.id=c.call
            JOIN org_events e ON e.id=c.message
            JOIN org_attendance a ON a.ticket=v.ticket
            JOIN org_members m ON m.id=v.actor
            WHERE v.ticket=%s AND v.deployment=%s AND v.revision=%s AND v.actor=%s AND v.room=%s
            AND a.binding=%s AND a.bot=%s AND m.active=1 AND m.sector=v.sector
            AND ((e.member_id='owner' AND e.kind='message' AND e.peer_id=v.actor)
                OR e.member_id=v.actor)
            AND c.sent IS NULL AND c.deadline>%s ORDER BY c.message LIMIT 1""",
            (invite.ticket,deployment,revision,invite.actor,invite.room,invite.binding,bot,now)).fetchone()
    if not row:
        return
    call=_connected(db,invite.actor,now,row["reference"])
    if not call or call["id"]!=row["call"]:
        return
    from . import cloud_calendar
    cloud_calendar.verify(db,invite.actor,invite.address,config=config)
    if not db.execute("UPDATE org_meet_chat SET sent=%s WHERE message=%s AND sent IS NULL",
                      (now,row["message"])).rowcount:
        return
    return row["message"],row["deadline"]


def current(db,invite,message,now):
    """Read the DM only after the committed claim and a fresh attendance check."""
    from . import org_chat_sources
    row=db.execute("""SELECT c.call,c.reference,e.member_id,e.body,(TRUE """+org_chat.replay_filter(db)+""") AS visible
        FROM org_meet_chat c
        JOIN org_calls v ON v.id=c.call JOIN org_events e ON e.id=c.message
        JOIN org_chat_log l ON l.event_id=e.id AND l.thread=%s
        WHERE c.message=%s AND v.ticket=%s AND c.sent IS NOT NULL AND c.received IS NULL
        AND c.deadline>%s AND ((e.kind='message' AND e.member_id='owner' AND e.peer_id=%s)
          OR e.member_id=%s)""",
        ("dm:"+invite.actor,message,invite.ticket,now,invite.actor,invite.actor)).fetchone()
    if (row and (call:=_visit(db,invite.actor,now,row["reference"]))
            and call["id"]==row["call"] and message not in org_chat._held(db,now,[message])):
        # An answer's private sources can be recorded after the queue entry.
        if org_chat_sources.replaced(db,[message]) or _private_media(db,message) or not _exposure_unchanged(db,row,message,now):
            return
        # A signed worker binds earlier sources after queuing its reply.
        # The owner can still get that answer privately. It is context for
        # this call only if its recorded sources belong to this visit too.
        if (row["member_id"]!="owner" and not row["visible"]
                and not _spoken_current(db,row,message,now)):
            return
        if (row["member_id"]!="owner" and org_peer_access.installed(db,"org_arrival_references")
                and db.execute("""SELECT 1 FROM org_arrival_references r WHERE r.report=%s
                    AND NOT EXISTS (SELECT 1 FROM org_meet_chat src JOIN org_events e ON e.id=src.message
                        WHERE src.message=r.message AND src.call=%s AND src.reference=%s
                        """+org_chat.replay_filter(db)+""") LIMIT 1""",
                    (message,row["call"],row["reference"])).fetchone()):
            return
        if not fresh(call,now):
            raise AwaitingHeartbeat
        return row["member_id"],row["body"]


def unsent(db,ticket,message,*,retry=False):
    """Only the claimant can prove it stopped before calling the socket."""
    db.execute("""UPDATE org_meet_chat SET sent=NULL,deadline=CASE WHEN %s THEN deadline ELSE 0 END
        WHERE message=%s AND sent IS NOT NULL AND received IS NULL
        AND call=(SELECT id FROM org_calls WHERE ticket=%s)""",(retry,message,ticket))


def received(db,ticket,message,now):
    saved=db.execute("""UPDATE org_meet_chat SET received=%s WHERE message=%s AND sent IS NOT NULL
        AND received IS NULL AND call=(SELECT id FROM org_calls WHERE ticket=%s)""",(now,message,ticket))
    # This exact visit acknowledged every frame. Subsequent transcript
    # segments can now distinguish speech and DMs in the same second.
    if saved.rowcount:
        db.execute("""UPDATE org_calls SET dm_cursor=GREATEST(dm_cursor,%s)
            WHERE ticket=%s AND channel='Meet' AND room!='' AND status='live' AND expires>%s""",
            (message,ticket,now))
