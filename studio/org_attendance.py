"""One member's decision for one Calendar occurrence, shared by chat, voice and Meet.

The connector owns physical presence. A request changes intent, never a call
receipt. Keep the original Calendar authority separate from each visit ticket.
"""
from dataclasses import replace
from hashlib import sha256

from . import org_spoken, org_store as store

FRESH = 60
RECEIPT_GRACE = 8
MAX_RECOVERIES = 2
MAX_RETURNS = 5
GUIDE = """
meet describes only your own current Google Meet invitation. Decide meet_action
from the current request, not quotes, memories, old messages or display names.
Use none for unrelated work. Set meet_status only if answering a question about
attendance. For a change or a status answer, Studio supplies the actual receipt.
Put answers to other questions in other_answer, or leave it empty. In a group,
write only for the group. Join only this invited meeting. Use rejoin for an
audio problem or a requested return. Leave when asked, especially for privacy.
A leave keeps you out until the owner explicitly asks you back. Never use a
work request to bypass that hold. An action requests a change, it cannot prove
admission or departure. Don't announce success ahead of the connector.
If deciding after a disruption, consider who is still there or has returned,
the time left and whether your part is needed. Rejoin if useful, otherwise
choose none and stay out. Don't ask the team to check attendance or retry."""


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_attendance'").fetchone()


def _install(db):
    org_spoken.install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS org_attendance(
        actor TEXT NOT NULL REFERENCES org_members(id), room TEXT NOT NULL,
        binding TEXT NOT NULL, expires INTEGER NOT NULL, cleanup_until INTEGER NOT NULL, checked INTEGER NOT NULL,
        state TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1, after_event INTEGER NOT NULL,
        attempt INTEGER NOT NULL DEFAULT 0, ticket TEXT UNIQUE NOT NULL,
        bot TEXT NOT NULL DEFAULT '', recoveries INTEGER NOT NULL DEFAULT 0,
        physical TEXT NOT NULL DEFAULT '', begins INTEGER NOT NULL DEFAULT 0,
        stay_out INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(actor,room))""")
    if not db.execute("SELECT 1 FROM pragma_table_info('org_attendance') WHERE name='physical'").fetchone():
        db.execute("ALTER TABLE org_attendance ADD COLUMN physical TEXT NOT NULL DEFAULT ''")
        db.execute("ALTER TABLE org_attendance ADD COLUMN begins INTEGER NOT NULL DEFAULT 0")
        db.execute("ALTER TABLE org_attendance ADD COLUMN stay_out INTEGER NOT NULL DEFAULT 0")
        db.execute("UPDATE org_attendance SET stay_out=1 WHERE state='held'")
    db.execute("CREATE INDEX IF NOT EXISTS org_attendance_expiry ON org_attendance(expires)")


def _last(db):
    return db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]


def _register(db, invite, now):
    db.execute("""UPDATE org_attendance SET physical=?,begins=?
                  WHERE actor=? AND room=? AND binding=? AND physical=''""",
               (invite.physical,invite.start,invite.actor,invite.room,invite.binding))
    # A call made before this table existed must never be replayed on upgrade.
    if invite.attempt or db.execute("SELECT 1 FROM org_calls WHERE ticket=?",(invite.ticket,)).fetchone():
        return
    held = bool(db.execute("""SELECT 1 FROM org_attendance WHERE actor=? AND stay_out=1 AND
            ((physical=? AND begins<? AND expires>?) OR binding=?) LIMIT 1""",
            (invite.actor,invite.physical,invite.end,invite.start,invite.binding)).fetchone())
    db.execute("""INSERT OR IGNORE INTO org_attendance(
        actor,room,binding,expires,cleanup_until,checked,state,after_event,ticket,physical,begins,stay_out)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (invite.actor,invite.room,invite.binding,invite.end,invite.end+FRESH,now,
         "held" if held else "ready",_last(db),invite.ticket,invite.physical,invite.start,held))


def _row(db, ticket):
    return db.execute("SELECT * FROM org_attendance WHERE ticket=?",(ticket,)).fetchone()


def _another_visit(db,row):
    # Calendar can recreate an event with a new ID. Neither that new ID nor a
    # fresh poll confirms the previous participant left the physical meeting.
    if "physical" not in row.keys():
        return db.execute("""SELECT 1 FROM org_attendance WHERE actor=? AND room<>?
                           AND binding=? AND bot<>'' LIMIT 1""",
                          (row["actor"],row["room"],row["binding"])).fetchone()
    return db.execute("""SELECT 1 FROM org_attendance WHERE actor=? AND room<>? AND bot<>''
        AND (binding=? OR (physical=? AND physical<>'' AND begins<? AND expires>?)) LIMIT 1""",
        (row["actor"],row["room"],row["binding"],row["physical"],row["expires"],row["begins"])).fetchone()


def _change(db, ticket, state, *, through=None):
    db.execute("""UPDATE org_attendance SET state=?,revision=revision+1,
        after_event=CASE WHEN ?='held' THEN max(after_event,?) ELSE after_event END
        WHERE ticket=?""",(state,state,_last(db) if through is None else through,ticket))


def _pending(db,actor,after,seen=()):
    """Outstanding instructions to this same member, across conversations."""
    params=(actor,after,store.compact(seen))
    if db.execute("""SELECT 1 FROM org_events WHERE member_id='owner' AND peer_id=?
            AND kind='message' AND unread AND id>?
            AND id NOT IN (SELECT value FROM json_each(?))""",params).fetchone():
        return True
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_chat_routes'").fetchone()
        and db.execute("""SELECT 1 FROM org_chat_routes r JOIN org_events e ON r.event=e.id
            WHERE r.member=? AND e.member_id='owner' AND e.id>? AND r.answer IS NULL
            AND e.id NOT IN (SELECT value FROM json_each(?))""",params).fetchone())


def sync(db, events, now):
    """Publish a verified poll. Never extend a cutoff or follow a substituted link."""
    if not events and not installed(db):
        return {}
    _install(db)
    for invite in events.values():
        _register(db,invite,now)
    current={}
    for row in db.execute("SELECT * FROM org_attendance WHERE expires>? ORDER BY actor",(now,)).fetchall():
        actor=row["actor"]
        invite=events.get(actor)
        ticket=row["ticket"]
        if (not invite or row["room"]!=invite.room or row["binding"]!=invite.binding
                or not invite.start<=now<invite.end):
            if row["checked"]:
                # A poll can require departure, but it isn't a later owner
                # instruction and cannot consume a pending stay-out request.
                leaving(db,ticket,now,through=row["after_event"])
                db.execute("UPDATE org_attendance SET checked=0 WHERE ticket=?",(ticket,))
            continue
        invite=replace(invite,end=min(invite.end,row["expires"]),attempt=row["attempt"])
        db.execute("UPDATE org_attendance SET checked=?,expires=? WHERE ticket=?",(now,invite.end,ticket))
        if invite.end<row["expires"]:
            # The watcher publishing a shorter invitation may not own the
            # socket. Close the same receipt window in this transaction.
            db.execute("""UPDATE org_calls SET expires=min(expires,?) WHERE ticket=?
                       AND channel='Meet' AND status IN ('opening','live')""",(invite.end,ticket))
        if row["state"]=="active":
            current[actor]=invite
            continue
        if row["state"]=="waiting" and _pending(db,actor,row["after_event"]):
            continue
        if (row["state"] not in ("ready","return","waiting") or row["bot"]
                or _another_visit(db,row)):
            continue
        if db.execute("""SELECT 1 FROM org_calls WHERE actor=? AND status IN ('opening','live')
                AND ((channel='Meet' AND expires>?) OR
                    (channel='Studio call' AND expires>? AND coalesce(last_ping,start)>=?))""",
                (actor,now-RECEIPT_GRACE,now,now-120)).fetchone():
            continue
        if row["state"] in ("return","waiting"):
            invite=replace(invite,attempt=invite.attempt+1)
            db.execute("""UPDATE org_attendance SET ticket=?,attempt=?,state='ready',revision=revision+1
                          WHERE ticket=?""",(invite.ticket,invite.attempt,ticket))
        current[actor]=invite
    return current


def claim(db, invite, now):
    """Runs inside the call reservation. A second connector cannot take the same turn."""
    _install(db)
    if not invite.start<=now<invite.end:
        raise store.Conflict("The invitation is not current.")
    _register(db,invite,now)
    row=_row(db,invite.ticket)
    if not row or _another_visit(db,row):
        raise store.Conflict("The invitation is not current.")
    if not db.execute("""UPDATE org_attendance SET state='active',revision=revision+1
              WHERE ticket=? AND state='ready' AND bot='' AND binding=?
              AND checked>? AND expires>=? AND expires>?""",
              (invite.ticket,invite.binding,now-FRESH,invite.end,now)).rowcount:
        raise store.Conflict("This Meet invitation changed.")


def allowed(db, ticket, now):
    if not installed(db):
        return True
    row=_row(db,ticket)
    return not row or (row["state"]=="active" and row["expires"]>now and row["checked"]>now-FRESH)


def check(db, ticket, now):
    if not allowed(db,ticket,now):
        raise store.Conflict("Meet attendance changed.")


def leaving(db,ticket,now,*,returning=False,through=None):
    if installed(db) and _row(db,ticket):
        _change(db,ticket,"return" if returning else "held",through=through)
        # Keep the final usage drain, but exclude speech captured after the
        # privacy request even if the connector is still closing its socket.
        db.execute("""UPDATE org_calls SET expires=min(expires,?) WHERE ticket=?
                   AND status IN ('opening','live')""",(now,ticket))


def retired(db,actor,now):
    """Stop the old identity as part of the roster change, without waiting for Calendar."""
    if installed(db):
        for ticket, in db.execute("SELECT ticket FROM org_attendance WHERE actor=? AND expires>?",
                                  (actor,now)).fetchall():
            _change(db,ticket,"held")
    if org_spoken.installed(db):
        db.execute("""UPDATE org_calls SET expires=min(expires,?) WHERE actor=?
                   AND status IN ('opening','live')""",(now,actor))


def finished(db,ticket,now,*,disrupted=False,departed=False):
    """Keep a pending return behind both a closed call and a confirmed bot exit."""
    if not installed(db) or not (row:=_row(db,ticket)):
        return
    if row["state"]=="active":
        recover=(disrupted and row["expires"]>now+15 and row["checked"]>now-FRESH
                 and row["recoveries"]<MAX_RECOVERIES and row["attempt"]<MAX_RETURNS)
        _change(db,ticket,"dropped" if recover else "out")
    if departed or not row["bot"]:
        cleared(db,ticket,now)


def cleared(db,ticket,now):
    """A named participant has actually left. Wake only this member, at normal pace."""
    db.execute("UPDATE org_attendance SET bot='' WHERE ticket=?",(ticket,))
    db.execute("""UPDATE org_attendance SET state='decide',revision=revision+1
            WHERE ticket=? AND state='dropped' AND expires>? AND checked>?""",
            (ticket,now+15,now-FRESH))


def _current(db,actor,now):
    if installed(db):
        rows=db.execute("""SELECT a.*,c.status,c.last_ping FROM org_attendance a
                LEFT JOIN org_calls c ON c.ticket=a.ticket
                WHERE a.actor=? AND a.expires>? AND a.checked>?""",(actor,now,now-FRESH)).fetchall()
        if len(rows)==1:
            return rows[0]


def _reference(row):
    return sha256(f"{row['ticket']}:{row['revision']}".encode()).hexdigest()[:20]


def _occurrence(row):
    return sha256(f"{row['actor']}:{row['room']}:{row['binding']}".encode()).hexdigest()[:32]


def _matching(db,actor,now,reference):
    # Loss of calendar freshness can revoke the right to enter, never the
    # right to leave this exact occurrence. Never look up another member.
    if installed(db):
        for row in db.execute("""SELECT a.*,c.status,c.last_ping FROM org_attendance a
                LEFT JOIN org_calls c ON c.ticket=a.ticket WHERE a.actor=? AND a.expires>?""",
                (actor,now)):
            if _reference(row)==reference:
                return row


def _choices(row,owner):
    state=row["state"]
    if state=="held":
        return ["join"] if owner and row["attempt"]<MAX_RETURNS and row["bot"]!="?" else []
    choices=["leave"]
    if state=="ready":
        choices.append("join")
    if row["attempt"]<MAX_RETURNS and row["bot"]!="?" and (owner or row["recoveries"]<MAX_RECOVERIES):
        # A waiting return may depend on a group the member has since
        # left. Never infer consent from losing access to the message.
        # A newer explicit owner instruction can supersede it.
        if state in ("out","decide","waiting") and (owner or state=="decide"):
            choices.append("rejoin" if state=="decide" else "join")
        elif state=="active" and row["status"]=="live":
            choices.append("rejoin")
    return choices


def _view(db,row,now,owner):
    state=row["state"]
    if row["bot"]=="?" and row["status"]=="interrupted":
        state="admission unconfirmed"
    elif state=="active":
        state="connected" if row["status"]=="live" and (row["last_ping"] or 0)>=now-40 else "connecting"
    elif state=="held" and row["bot"]=="?":
        state="departure unconfirmed"
    elif state=="held":
        state="leaving" if row["bot"] or row["status"] in ("opening","live") else "staying out"
    elif state in ("return","out") and row["bot"] and row["status"] in ("ended","interrupted"):
        state="departure unconfirmed"
    actions=_choices(row,owner)
    if state in ("ready","return","staying out") and _another_visit(db,row):
        state="prior departure unconfirmed"
        actions=["leave"] if row["state"]!="held" else []
    return dict(reference=_reference(row),state=state,ends=row["expires"],actions=actions)


def view(db,actor,now):
    if row:=_current(db,actor,now):
        return _view(db,row,now,True)


def in_call(db,ticket):
    row=installed(db) and _row(db,ticket)
    if row and row["state"]=="active":
        return _reference(row)


def _sources(db,actor,context):
    # Priority can be inherited from a delegated task. It isn't an owner instruction.
    ids=[m["id"] for m in context.get("messages",()) if m.get("sender")=="owner"
         and m.get("kind","message")=="message" and m.get("body") and not m.get("held_event")]
    if group:=context.get("group_request"):
        ids=group["posts"] if not context.get("team_result") else []
    if not ids:
        return []
    return [r[0] for r in db.execute("""SELECT id FROM org_events WHERE member_id='owner'
            AND id IN (SELECT value FROM json_each(?)) AND
            ((kind='message' AND peer_id=?) OR kind='group') ORDER BY id""",(store.compact(ids),actor))]


def due(db,now):
    # A short-lived invitation is an independent reason to wake. It must
    # never pull an unrelated work turn forward after a leave or timeout.
    if not installed(db):
        return set()
    return {a for a, in db.execute("""SELECT actor FROM org_attendance
            WHERE expires>? AND checked>? GROUP BY actor HAVING count(*)=1
            AND max(state)='decide' AND max(expires)>?""",(now,now-FRESH,now+15))}


def current_decision(db,actor,now,info):
    row=_current(db,actor,now)
    return bool(row and row["state"]=="decide" and row["expires"]>now+15
                and _reference(row)==info["reference"])


def offer(db,actor,now,context,schema):
    row=_current(db,actor,now)
    if not row or row["state"]=="decide" and row["expires"]<=now+15:
        return ""
    sources=_sources(db,actor,context)
    owner=bool(sources and sources[-1]>row["after_event"])
    group=context.get("group_request")
    handoff=any(m.get("kind")=="handoff" and m.get("body") and m["id"]>row["after_event"]
                for m in context.get("messages",()))
    if not owner and not handoff and row["state"]!="decide" and not (
            group and max(group["posts"])>row["after_event"] and not context.get("team_result")):
        return ""
    info=_view(db,row,now,owner)
    # Unlike the short-lived action reference, this opaque identifier
    # survives admission and a reconnect to the same invitation.
    info["occurrence"]=_occurrence(row)
    if owner and _pending(db,actor,sources[0],sources):
        info["pending_through"]=_last(db)
    if row["state"]=="decide":
        peers=db.execute("""SELECT m.name,a.attempt FROM org_attendance a
            JOIN org_calls c ON c.ticket=a.ticket JOIN org_members m ON m.id=a.actor
            WHERE a.room=? AND a.state='active' AND c.status='live' AND m.active
              AND a.expires>? AND c.last_ping>=? ORDER BY m.name""",(row["room"],now,now-40)).fetchall()
        info.update(seconds_left=row["expires"]-now,
                    connected_peers=[p["name"] for p in peers[:20]],
                    returned_peers=[p["name"] for p in peers if p["attempt"]][:20])
    context["meet"]=info
    schema["properties"]["meet_action"]={"type":"string","enum":["none",*info["actions"]]}
    schema["properties"]["meet_status"]={"type":"boolean"}
    schema["properties"]["other_answer"]={"type":"string"}
    schema["required"].append("meet_action")
    if len(sources)>1:
        info["current_requests"]=[i for i in sources if i>row["after_event"]]
        schema["properties"]["meet_request"]={"type":"integer","enum":[0,*sources]}
        return GUIDE+("\nSet meet_request to the exact message ID asking for the change. Only current_requests "
                      "can change attendance. Use 0 for no change. Later unrelated questions never renew an old instruction.")
    return GUIDE


def _intent(db,row,now,*,stay_out,through=None):
    """Share a hold, never a right of entry, with an overlapping replacement."""
    fence = _last(db) if through is None else through
    for peer in db.execute("""SELECT ticket,expires FROM org_attendance WHERE actor=? AND
            (ticket=? OR (physical=? AND physical<>'' AND begins<? AND expires>?))""",
            (row["actor"],row["ticket"],row["physical"],row["expires"],row["begins"])).fetchall():
        db.execute("UPDATE org_attendance SET stay_out=?,after_event=max(after_event,?) WHERE ticket=?",
                   (int(stay_out),fence,peer["ticket"]))
        if stay_out and peer["expires"]>now:
            leaving(db,peer["ticket"],now,through=fence)


def decline(db,ticket,now):
    """Ending the current call voluntarily is also a stay-out decision."""
    _install(db)
    if row:=_row(db,ticket):
        _intent(db,row,now,stay_out=True)


def request(db,actor,now,reference,action,*,owner,through=None):
    """The actor and authority always come from the authenticated channel."""
    _install(db)
    row=_matching(db,actor,now,reference) if action=="leave" else _current(db,actor,now)
    reaffirm = row and owner and action=="leave" and row["state"]=="held"
    if (not row or reference!=_reference(row)
            or not reaffirm and action not in _view(db,row,now,owner)["actions"]
            or owner and through is not None and through<=row["after_event"]):
        return {"accepted":False,"status":"Meet attendance changed or this action is unavailable. Check the current invitation."}
    if action=="leave" or owner:
        _intent(db,row,now,stay_out=action=="leave",through=through)
    if action=="leave":
        text="I’ll stay out of this Meet until the owner asks me back."
        if row["bot"] or row["status"] in ("opening","live"):
            text="I’ve requested to leave this Meet. I’ll stay out until the owner asks me back."
    elif row["state"]=="ready":
        text="I’m waiting to join this Meet. Admission is pending."
    else:
        if not owner:
            db.execute("UPDATE org_attendance SET recoveries=recoveries+1 WHERE ticket=?",(row["ticket"],))
        leaving(db,row["ticket"],now,returning=True)
        text="I’ve requested to "+action+" this Meet. Admission is pending."
    return {"accepted":True,"status":text}


def with_answer(receipt,context,result,*,limit=2000):
    """Keep the independently answered parts of a request in the same audience."""
    group=context.get("group_request")
    separate=result.get("other_answer")
    # Older replies can have multiple questions but only one answer field.
    if separate is None:
        ids=group["posts"] if group else [m for m in context.get("messages",())
            if m.get("sender")=="owner" and m.get("kind")=="message" and m.get("body")]
        if len(ids)>1:
            separate=result.get("group_reply" if group else "report")
    if separate and isinstance(separate,str):
        try:
            extra=store.clean(separate[:max(0,limit-len(receipt)-2)],limit,"additional answer",optional=True)
            if extra and extra!=receipt:
                return receipt+"\n\n"+extra
        except ValueError:
            pass
    return receipt


def apply(db,actor,now,context,result):
    info=context.get("meet")
    if not info:
        return
    action=result.get("meet_action","none")
    row=_matching(db,actor,now,info["reference"])
    sources=_sources(db,actor,context)
    # The most recent message in a batch may have nothing to do with Meet.
    # For a previously stored response without a source use the oldest
    # possible instruction, never a later question to lift a privacy hold.
    source=result.get("meet_request",sources[0] if sources else None)
    if action!="none" and sources and source not in sources:
        return "I couldn’t match the attendance change to a current request."
    if action=="leave":
        if source and not row and installed(db):
            for candidate in db.execute("SELECT * FROM org_attendance WHERE actor=? AND expires>?",(actor,now)):
                if _occurrence(candidate)==info.get("occurrence") and source>candidate["after_event"]:
                    row=candidate
                    break
        # A later authenticated return can arrive while a chat leave is being
        # composed. Only fence messages the agent had already received.
        return request(db,actor,now,_reference(row) if row else info["reference"],
                       action,owner=bool(source),through=source)["status"]
    try:
        if action=="none":
            if result.get("meet_status",bool(sources)):
                current=_current(db,actor,now)
                if not current or _occurrence(current)!=info.get("occurrence"):
                    return "I can’t confirm my attendance. The invitation has changed or is no longer current."
                status=_view(db,current,now,True)["state"]
                if status=="decide":
                    status="out" if row else "disconnected"
                if status!=info["state"] or result.get("meet_status"):
                    return "My current Meet status is "+status+"."
            return
        # Don't let an older turn race a newer request to stay out. The next
        # turn has the full conversation, including same-second corrections.
        after=source or (row["after_event"] if row else 0)
        if _pending(db,actor,after,sources):
            # A different thread can already have a newer question queued.
            # Preserve the owner's order, but wait for that question before
            # admission. A later leave cancels the pending return on its own.
            if (source and row and row["state"]!="ready" and info.get("pending_through")
                    and not _pending(db,actor,info["pending_through"])
                    and request(db,actor,now,info["reference"],action,owner=True,through=source)["accepted"]):
                _change(db,row["ticket"],"waiting")
                return "I’ll check the newer message before rejoining. Admission is pending."
            return "A newer message arrived. I haven’t requested admission. Ask me again if I should join."
        return request(db,actor,now,info["reference"],action,owner=bool(source),through=source)["status"]
    finally:
        # A completed decision consumes its wake even if the calendar went
        # stale during inference. A later poll cannot bill the same turn again.
        if row and row["state"]=="decide" and _row(db,row["ticket"])["state"]=="decide":
            _change(db,row["ticket"],"out")
