"""One member's decision for one Calendar occurrence, shared by chat, voice and Meet.

The connector owns physical presence. A request changes intent, never a call
receipt. Keep the original Calendar authority separate from each visit ticket.
"""
from dataclasses import replace
from hashlib import sha256

from . import org_spoken, org_store as store
from .client_live import RECEIPT_GRACE

FRESH = 60
HOST_FRESH = 15
MAX_RECOVERIES = 2
MAX_RETURNS = 5
def installed(db):
    return db.table_exists("org_attendance")


# The prior-departure fence includes expired visits, but a confirmed exit
# leaves bot empty. Seek retained unresolved visits without scanning them all.
_PRIOR_BOT_INDEX = """CREATE INDEX IF NOT EXISTS org_attendance_prior_bot
    ON org_attendance(actor) WHERE bot<>''"""


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_attendance(
        actor TEXT NOT NULL REFERENCES org_members(id), room TEXT NOT NULL,
        binding TEXT NOT NULL, expires BIGINT NOT NULL, cleanup_until BIGINT NOT NULL, checked BIGINT NOT NULL,
        state TEXT NOT NULL, revision BIGINT NOT NULL DEFAULT 1, after_event BIGINT NOT NULL,
        attempt INTEGER NOT NULL DEFAULT 0, ticket TEXT UNIQUE NOT NULL,
        bot TEXT NOT NULL DEFAULT '', recoveries INTEGER NOT NULL DEFAULT 0,
        physical TEXT NOT NULL DEFAULT '', begins BIGINT NOT NULL DEFAULT 0,
        stay_out INTEGER NOT NULL DEFAULT 0, leave_after BIGINT NOT NULL DEFAULT 0,
        PRIMARY KEY(actor,room))""")
    db.execute("CREATE INDEX IF NOT EXISTS org_attendance_expiry ON org_attendance(expires)")
    db.execute("CREATE INDEX IF NOT EXISTS org_attendance_actor_expiry ON org_attendance(actor,expires,checked)")
    db.execute(_PRIOR_BOT_INDEX)
    db.execute("""CREATE TABLE IF NOT EXISTS org_meet_hosts(
        ticket TEXT PRIMARY KEY, scheduled BIGINT NOT NULL, ceiling BIGINT NOT NULL,
        observed BIGINT NOT NULL DEFAULT 0)""")


def _install(db):
    # Current schema is installed eagerly. Only admitted writes can restore an
    # explicitly removed performance index; reads never issue DDL.
    if not db.execute("""SELECT 1 FROM pg_indexes WHERE schemaname=current_schema()
            AND tablename='org_attendance' AND indexname='org_attendance_prior_bot'""").fetchone():
        db.execute(_PRIOR_BOT_INDEX)


def _last(db):
    return db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]


def _register(db, invite, now):
    # A committed call ticket is never reusable, even without a matching invite.
    if invite.attempt or db.execute("""SELECT 1 FROM org_attendance WHERE actor=%s AND room=%s
            UNION ALL SELECT 1 FROM org_calls WHERE ticket=%s LIMIT 1""",
            (invite.actor,invite.room,invite.ticket)).fetchone():
        return
    # A replacement may inherit an unprocessed leave, never an older
    # instruction to enter. An explicit later return advances both fences.
    last=_last(db)
    held,prior=db.execute("""SELECT coalesce(max(stay_out),0),coalesce(min(leave_after),%s)
            FROM org_attendance WHERE actor=%s AND
            ((physical=%s AND begins<%s AND expires>%s) OR binding=%s)""",
            (last,invite.actor,invite.physical,invite.end,invite.start,invite.binding)).fetchone()
    db.execute("""INSERT INTO org_attendance(
        actor,room,binding,expires,cleanup_until,checked,state,after_event,ticket,physical,begins,stay_out,leave_after)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (invite.actor,invite.room,invite.binding,invite.end,invite.end+FRESH,now,
         "held" if held else "ready",last,invite.ticket,invite.physical,invite.start,held,prior))


def _row(db, ticket):
    return db.execute("SELECT * FROM org_attendance WHERE ticket=%s",(ticket,)).fetchone()


def _another_visit(db,row):
    # Calendar can recreate an event with a new ID. Neither that new ID nor a
    # fresh poll confirms the previous participant left the physical meeting.
    # A shorter Calendar window stops audio, but does not change the
    # maximum uptime already sent to the participant service. cleanup_until
    # covers that original window and one final reconciliation interval.
    return db.execute("""SELECT 1 FROM org_attendance WHERE actor=%s AND room<>%s AND bot<>''
        AND (binding=%s OR (physical=%s AND physical<>'' AND begins<%s AND cleanup_until>%s)) LIMIT 1""",
        (row["actor"],row["room"],row["binding"],row["physical"],row["expires"],row["begins"]+FRESH)).fetchone()


def _change(db, ticket, state, *, through=None):
    db.execute("""UPDATE org_attendance SET state=%s,revision=revision+1,
        after_event=CASE WHEN %s='held' THEN greatest(after_event,%s) ELSE after_event END
        WHERE ticket=%s""",(state,state,_last(db) if through is None else through,ticket))


def _pending(db,actor,after,now,seen=(),*,through=None):
    """Outstanding instructions to this same member, across conversations."""
    params=(actor,after,through if through is not None else 2**63-1,store.compact(seen))
    if db.execute("""SELECT 1 FROM org_events WHERE member_id='owner' AND peer_id=%s
            AND kind='message' AND unread=1 AND id>%s AND id<=%s
            AND id NOT IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))""",params).fetchone():
        return True
    # "Reply now" is explicit even while the team is stopped. A saved DM
    # without an active reply lease must not postpone attendance indefinitely.
    if db.table_exists("org_direct_replies") and db.execute("""
            SELECT 1 FROM org_direct_replies d JOIN org_turns t ON t.id=d.turn_id
            WHERE t.member_id=%s AND d.message>%s AND d.message<=%s
            AND d.message NOT IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))
            AND t.status IN ('preparing','working') AND t.deadline>%s""",(*params,now)).fetchone():
        return True
    return bool(db.table_exists("org_chat_routes")
        and db.execute("""SELECT 1 FROM org_chat_routes r JOIN org_events e ON r.event=e.id
            WHERE r.member=%s AND e.member_id='owner' AND e.id>%s AND e.id<=%s AND r.answer IS NULL
            AND e.id NOT IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))""",params).fetchone())


def _awaiting_instruction(db,row,now):
    return (row["leave_after"]<row["after_event"] and
            _pending(db,row["actor"],row["leave_after"],now,through=row["after_event"]))


def follow_host(db, ticket, scheduled, ceiling):
    """Reserve the remote cleanup horizon. This does not extend admission."""
    if ceiling <= scheduled:
        return
    db.execute("INSERT INTO org_meet_hosts(ticket,scheduled,ceiling) VALUES(%s,%s,%s)",
               (ticket,scheduled,ceiling))
    db.execute("UPDATE org_attendance SET cleanup_until=greatest(cleanup_until,%s) WHERE ticket=%s",
               (ceiling+FRESH,ticket))


def observe_host(db, ticket, now):
    if now is None:
        # The roster no longer establishes the owner. Preserve the invitation
        # and its scheduled end, but withdraw the basis for extra time.
        db.execute("UPDATE org_meet_hosts SET observed=0 WHERE ticket=%s", (ticket,))
        return
    # Only the active connector can attest presence. No participant identifier
    # or label goes to the workspace or survives the connection.
    # After the scheduled end a gap ends the visit. A delayed fetch
    # cannot restart an expired lease, even before the controller notices.
    db.execute("""UPDATE org_meet_hosts SET observed=%s WHERE ticket=%s AND observed<%s
               AND (scheduled>%s OR observed>=%s)
               AND EXISTS (SELECT 1 FROM org_attendance a JOIN org_calls c ON c.ticket=a.ticket
                    WHERE a.ticket=%s AND a.state='active' AND c.status='live' AND a.checked>%s
                    AND c.expires>=org_meet_hosts.ceiling AND a.expires>%s
                    AND a.expires>=org_meet_hosts.scheduled)""",
               (now,ticket,now,now,now-HOST_FRESH,ticket,now-FRESH,now))


def _host(db, ticket):
    if db.table_exists("org_meet_hosts"):
        return db.execute("SELECT scheduled,observed FROM org_meet_hosts WHERE ticket=%s", (ticket,)).fetchone()


def following(db, now):
    """A short extension requires both a fresh roster and a fresh Calendar snapshot."""
    if not db.table_exists("org_meet_hosts"):
        return {}
    return {(r["actor"],r["room"]): r for r in db.execute("""SELECT a.actor,a.room,
            a.binding,a.ticket,h.scheduled,h.ceiling,h.observed FROM org_attendance a
            JOIN org_meet_hosts h ON h.ticket=a.ticket JOIN org_calls c ON c.ticket=a.ticket
            WHERE a.state='active' AND c.status='live' AND a.expires>%s AND a.checked>%s
            AND a.expires>=h.scheduled AND h.scheduled<%s AND c.expires>=h.ceiling
            AND h.observed BETWEEN %s AND %s AND h.ceiling>%s""",
            (now,now-FRESH,now+FRESH,now-HOST_FRESH,now,now))}


class Admissions(dict):
    """Eligible visits and seats reserved through a requested reconnect."""
    def __init__(self):
        super().__init__()
        self.returning = set()


def sync(db, events, now):
    """Apply an authorized admission or host-confirmed continuation, never a substituted link."""
    if not events and not installed(db):
        return {}
    _install(db)
    for invite in events.values():
        if not invite.scheduled:
            _register(db,invite,now)
    current=Admissions()
    for row in db.execute("SELECT * FROM org_attendance WHERE expires>%s ORDER BY actor",(now,)).fetchall():
        actor=row["actor"]
        invite=events.get(actor)
        ticket=row["ticket"]
        if (not invite or row["room"]!=invite.room or row["binding"]!=invite.binding
                or not invite.start<=now<invite.end):
            if row["checked"]:
                # A poll can require departure, but it isn't a later owner
                # instruction and cannot consume a pending stay-out request.
                leaving(db,ticket,now,through=row["after_event"])
                db.execute("UPDATE org_attendance SET checked=0 WHERE ticket=%s",(ticket,))
            continue
        if invite.scheduled:
            # A continuation can never register an applicant, attempt a
            # rejoin or silently cross a Calendar edit or a withdrawal.
            permit=following(db,now).get((actor,row["room"]))
            if (not permit or permit["ticket"]!=ticket or permit["scheduled"]!=invite.scheduled
                    or invite.end>min(permit["ceiling"],now+FRESH)):
                leaving(db,ticket,now,through=row["after_event"])
                continue
            invite=replace(invite,attempt=row["attempt"])
        else:
            invite=replace(invite,end=min(invite.end,row["expires"]),attempt=row["attempt"])
        db.execute("UPDATE org_attendance SET checked=%s,expires=%s WHERE ticket=%s",(now,invite.end,ticket))
        if invite.end<row["expires"]:
            # Losing a renewal changes attendance immediately. Only an
            # earlier appointment end also shortens the call's hard limit.
            host = _host(db,ticket)
            if not host or invite.end < host[0]:
                db.execute("""UPDATE org_calls SET expires=least(expires,%s)
                           WHERE ticket=%s AND channel='Meet' AND status IN ('opening','live')""",(invite.end,ticket))
        if row["state"]=="active":
            current[actor]=invite
            continue
        if row["state"]=="return" and row["bot"]:
            current.returning.add(ticket)
            continue
        if row["state"]=="waiting" and _pending(db,actor,row["after_event"],now):
            continue
        if (row["state"] not in ("ready","return","waiting") or row["bot"]
                or _another_visit(db,row) or _awaiting_instruction(db,row,now)):
            continue
        if db.execute("""SELECT 1 FROM org_calls WHERE actor=%s AND status IN ('opening','live')
                AND ((channel='Meet' AND expires>%s) OR
                    (channel='Studio call' AND expires>%s AND coalesce(last_ping,start)>=%s))""",
                (actor,now-RECEIPT_GRACE,now,now-120)).fetchone():
            continue
        if row["state"] in ("return","waiting"):
            invite=replace(invite,attempt=invite.attempt+1)
            db.execute("""UPDATE org_attendance SET ticket=%s,attempt=%s,state='ready',revision=revision+1
                          WHERE ticket=%s""",(invite.ticket,invite.attempt,ticket))
        current[actor]=invite
    return current


def claim(db, invite, now):
    """Runs inside the call reservation. A second connector cannot take the same turn."""
    _install(db)
    if invite.scheduled or not invite.start<=now<invite.end:
        raise store.Conflict("The invitation is not current.")
    _register(db,invite,now)
    row=_row(db,invite.ticket)
    if not row or _another_visit(db,row) or _awaiting_instruction(db,row,now):
        raise store.Conflict("The invitation is not current.")
    if not db.execute("""UPDATE org_attendance SET state='active',revision=revision+1
              WHERE ticket=%s AND state='ready' AND bot='' AND binding=%s
              AND checked>%s AND expires>=%s AND expires>%s""",
              (invite.ticket,invite.binding,now-FRESH,invite.end,now)).rowcount:
        raise store.Conflict("This Meet invitation changed.")


def window(db, ticket, now):
    """Return permission and the end of the authorized recording window, if set."""
    if not installed(db) or not (row:=_row(db,ticket)):
        return True,None
    until=min(row["expires"],row["checked"]+FRESH) if row["checked"] else row["expires"]
    host = _host(db,ticket)
    if host and host[0]<=now:
        scheduled,observed=host
        # Preserve words from the scheduled session, never a late fragment
        # sent against the participant service's longer cleanup deadline.
        last=observed+HOST_FRESH+1 if observed<=now else scheduled
        until=min(until,max(scheduled,last))
    return row["state"]=="active" and bool(row["checked"]) and until>now,until


def allowed(db,ticket,now):
    return window(db,ticket,now)[0]


def check(db, ticket, now):
    if not allowed(db,ticket,now):
        raise store.Conflict("Meet attendance changed.")


def leaving(db,ticket,now,*,returning=False,through=None):
    if installed(db) and _row(db,ticket):
        _change(db,ticket,"return" if returning else "held",through=through)
        # Keep the final usage drain, but exclude speech captured after the
        # privacy request even if the connector is still closing its socket.
        db.execute("""UPDATE org_calls SET expires=least(expires,%s) WHERE ticket=%s
                   AND status IN ('opening','live')""",(now,ticket))


def retired(db,actor,now):
    """Stop the old identity as part of the roster change, without waiting for Calendar."""
    if installed(db):
        for ticket, in db.execute("SELECT ticket FROM org_attendance WHERE actor=%s AND expires>%s",
                                  (actor,now)).fetchall():
            _change(db,ticket,"held")
    if org_spoken.installed(db):
        db.execute("""UPDATE org_calls SET expires=least(expires,%s) WHERE actor=%s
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
    db.execute("UPDATE org_attendance SET bot='' WHERE ticket=%s",(ticket,))
    db.execute("""UPDATE org_attendance SET state='decide',revision=revision+1
            WHERE ticket=%s AND state='dropped' AND expires>%s AND checked>%s""",
            (ticket,now+15,now-FRESH))


def _current(db,actor,now):
    if installed(db):
        rows=db.execute("""SELECT a.*,c.status,c.last_ping FROM
                (SELECT * FROM org_attendance WHERE actor=%s AND expires>%s AND checked>%s OFFSET 0) a
                LEFT JOIN org_calls c ON c.ticket=a.ticket""",(actor,now,now-FRESH)).fetchall()
        if len(rows)==1:
            return rows[0]


def _reference(row):
    return sha256(f"{row['ticket']}:{row['revision']}".encode()).hexdigest()[:20]


def _matching(db,actor,now,reference):
    # Loss of calendar freshness can revoke the right to enter, never the
    # right to leave this exact occurrence. Never look up another member.
    if installed(db):
        for row in db.execute("""SELECT a.*,c.status,c.last_ping FROM org_attendance a
                LEFT JOIN org_calls c ON c.ticket=a.ticket WHERE a.actor=%s AND a.expires>%s""",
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


def _intent(db,row,now,*,stay_out,through=None):
    """Share a hold, never a right of entry, with an overlapping replacement."""
    fence = _last(db) if through is None else through
    for peer in db.execute("""SELECT ticket,expires FROM org_attendance WHERE actor=%s AND
            (ticket=%s OR (physical=%s AND physical<>'' AND begins<%s AND expires>%s))""",
            (row["actor"],row["ticket"],row["physical"],row["expires"],row["begins"])).fetchall():
        db.execute("""UPDATE org_attendance SET stay_out=%s,after_event=greatest(after_event,%s),
                      leave_after=greatest(leave_after,%s) WHERE ticket=%s""",
                   (int(stay_out),fence,fence,peer["ticket"]))
        if stay_out and peer["expires"]>now:
            leaving(db,peer["ticket"],now,through=fence)


def decline(db,ticket,now):
    """Ending the current call voluntarily is also a stay-out decision."""
    if installed(db) and (row:=_row(db,ticket)):
        _intent(db,row,now,stay_out=True)


def request(db,actor,now,reference,action,*,owner,through=None):
    """The actor and authority always come from the authenticated channel."""
    row=_matching(db,actor,now,reference) if action=="leave" else _current(db,actor,now)
    reaffirm = row and owner and action=="leave" and row["state"]=="held"
    if (not row or reference!=_reference(row)
            or not reaffirm and action not in _view(db,row,now,owner)["actions"]
            or owner and through is not None and through<=(row["leave_after"] if action=="leave" else row["after_event"])):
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
            db.execute("UPDATE org_attendance SET recoveries=recoveries+1 WHERE ticket=%s",(row["ticket"],))
        leaving(db,row["ticket"],now,returning=True)
        text="I’ve requested to "+action+" this Meet. Admission is pending."
    return {"accepted":True,"status":text}
