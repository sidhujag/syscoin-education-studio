"""Deliver a private request to the voice that's already in this specific Meet.

The chat is still the record. Only its event ID and the original visit are
queued. A late receipt cannot send it twice or transfer it to a later call.
"""
import re

from . import org_attendance, org_spoken, org_store as store


LIFETIME = 45


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_meet_chat'").fetchone()


def _connected(db,actor,now,reference):
    row=org_attendance._current(db,actor,now)
    if row and org_attendance._reference(row)==reference and row["state"]=="active":
        return db.execute("""SELECT * FROM org_calls WHERE ticket=? AND actor=? AND channel='Meet'
            AND room=? AND room!='' AND status='live' AND expires>? AND last_ping>=?
            AND remote NOT IN ('','pending')""",(row["ticket"],actor,row["room"],now,now-40)).fetchone()


def queue(db,now,actor,message,reference,body):
    if not isinstance(reference,str) or not re.fullmatch(r"[0-9a-f]{20}",reference):
        raise ValueError("Choose the current Meet visit.")
    if re.match(r"^(?:please[ ,]+)?(?:stop|wait|hold on|never ?mind|cancel|don't|do not)\b",
                body.strip().casefold().replace("’","'")):
        # The same visit can be between heartbeats. Cancellation must still
        # win until submission, including while a claim is being committed.
        # It cannot erase a confirmed receipt or retract a packet already sent.
        if _installed(db):
            db.execute("""UPDATE org_meet_chat SET deadline=0 WHERE reference=? AND message<?
                AND received IS NULL AND deadline>? AND call IN
                (SELECT id FROM org_calls WHERE actor=? AND channel='Meet')""",
                (reference,message,now,actor))
        return
    immediate=_request(body)
    call=_connected(db,actor,now,reference)
    if not call and not immediate:
        return
    if not org_attendance.installed(db):
        org_spoken.install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS org_meet_chat(
        message INTEGER PRIMARY KEY REFERENCES org_events(id), call INTEGER REFERENCES org_calls(id),
        reference TEXT NOT NULL, deadline INTEGER NOT NULL, cue INTEGER NOT NULL, sent INTEGER, received INTEGER)""")
    db.execute("""CREATE INDEX IF NOT EXISTS org_meet_chat_ready ON org_meet_chat(call,message)
                  WHERE cue AND sent IS NULL""")
    db.execute("INSERT INTO org_meet_chat(message,call,reference,deadline,cue) VALUES(?,?,?,?,?)",
               (message,call["id"] if call else None,reference,
                min(now+LIFETIME,call["expires"]) if call else now,int(immediate)))


def offer(db,actor,now,sources,info):
    """The normal text turn can understand a less direct request in any language.

    Offer only the fixed public invitation. The model cannot pick a different
    meeting, transmit text, name a participant or renew a previous request.
    """
    if not sources or not _installed(db):
        return
    rows=db.execute("""SELECT c.message,c.cue,c.deadline FROM org_meet_chat c
        JOIN org_calls v ON v.id=c.call WHERE c.reference=? AND v.actor=?
        AND c.message IN (SELECT value FROM json_each(?)) ORDER BY c.message""",
        (info["reference"],actor,store.compact(sources))).fetchall()
    sent=[r["message"] for r in rows if r["cue"]]
    if sent:
        info["floor_requests"]=sent
    if (rows and rows[-1]["message"]==sources[-1] and not rows[-1]["cue"]
            and rows[-1]["deadline"]>now and not _newer(db,actor,sources[-1])):
        info["call_on_owner_for"]=sources[-1]


def _newer(db,actor,message):
    return db.execute("""SELECT 1 FROM org_events WHERE peer_id=? AND id>?
        AND member_id='owner' AND kind='message' LIMIT 1""",(actor,message)).fetchone()


def invite(db,actor,now,source,info):
    if (source and source==info.get("call_on_owner_for") and not _newer(db,actor,source)
            and (call:=_connected(db,actor,now,info["reference"])) and db.execute(
                """UPDATE org_meet_chat SET cue=1 WHERE message=? AND call=? AND reference=?
                   AND deadline>? AND NOT cue AND sent IS NULL""",
                (source,call["id"],info["reference"],now)).rowcount):
        return "I’ve queued a request to call on you at the next pause. Check the Live receipt on your message."
    return "I couldn’t pass that request to the current Meet."


def receipt(db,actor,now,source):
    item=dict(id=source,member_id="owner")
    annotate(db,now,actor,[item])
    return {
        "received":"My live voice received your request to call on you. That doesn’t confirm playback.",
        "unconfirmed":"I can’t confirm that your request reached my live voice.",
        "pending":"Your request to call on you is queued for my live voice.",
        "missed":"Your request didn’t reach my live voice during this visit."
    }.get(item.get("meet_delivery"))


def annotate(db,now,actor,items):
    """Only a correlated provider acknowledgement means the Live model got the cue."""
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
            WHERE c.cue AND e.peer_id=? AND e.member_id='owner' AND e.kind='message'
            AND c.message IN (SELECT value FROM json_each(?))""",(actor,store.compact(list(selected)))):
        live=(row["call"],row["reference"]) in visits and now<row["deadline"]
        selected[row["message"]]["meet_delivery"]=(
            "received" if row["received"] is not None else
            "pending" if live and (row["sent"] is None or now<row["sent"]+6) else
            "unconfirmed" if row["sent"] is not None else "missed")


def pending(db,ticket,now):
    """Piggyback on the room's existing privacy poll. No idle write transaction."""
    return bool(_installed(db) and db.execute("""SELECT 1 FROM org_calls v JOIN org_meet_chat c ON c.call=v.id
        WHERE v.ticket=? AND c.cue AND c.sent IS NULL AND c.deadline>? LIMIT 1""",(ticket,now)).fetchone())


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
            AND e.member_id='owner' AND e.kind='message' AND e.peer_id=v.actor
            AND c.cue AND c.sent IS NULL AND c.deadline>? ORDER BY c.message LIMIT 1""",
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
    """Re-read the committed claim after any wait for the provider or storage."""
    row=db.execute("""SELECT c.call,c.reference FROM org_meet_chat c JOIN org_calls v ON v.id=c.call
        WHERE c.message=? AND v.ticket=? AND c.sent IS NOT NULL AND c.received IS NULL
        AND c.deadline>?""",(message,invite.ticket,now)).fetchone()
    return bool(row and (call:=_connected(db,invite.actor,now,row["reference"]))
                and call["id"]==row["call"])


def unsent(db,ticket,message,*,retry=False):
    """Only the claimant can prove it stopped before calling the socket."""
    db.execute("""UPDATE org_meet_chat SET sent=NULL,deadline=CASE WHEN ? THEN deadline ELSE 0 END
        WHERE message=? AND sent IS NOT NULL AND received IS NULL
        AND call=(SELECT id FROM org_calls WHERE ticket=?)""",(retry,message,ticket))


def received(db,ticket,message,now):
    db.execute("""UPDATE org_meet_chat SET received=? WHERE message=? AND sent IS NOT NULL
        AND received IS NULL AND call=(SELECT id FROM org_calls WHERE ticket=?)""",(now,message,ticket))


def _request(body):
    # The immediate path accepts a stand-alone invitation to speak. Only a
    # fixed request to yield the floor crosses into the shared session.
    return bool(re.fullmatch(
        r"(?:please )?(?:(?:you can|can you|could you|would you) )?(?:please )?"
        r"(?:(?:call on|call for|ask for) me|give me the floor|let me (?:speak|chime in|weigh in)|"
        r"(?:bring|pull|invite) me (?:in|into (?:(?:this|the) )?(?:conversation|convo|debate|discussion))|"
        r"ask me (?:to (?:speak|chime in|weigh in)|so i can chime in))"
        r"(?: on (?:the |this )?(?:call|meet))?(?: now| please)?[?!.]*",
        " ".join(body.casefold().split())))
