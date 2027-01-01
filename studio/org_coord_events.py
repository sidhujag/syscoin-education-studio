"""Immutable non-message events on the existing signed event position.

A producer supplies exact recipient placements and source pins. A replay
rechecks that source's current authority; neither a position nor a past
audience grants access. No delivery queue, inference or second cursor.
"""
import json

from . import org_arrivals, org_peer_access, org_store as store


_PLACED = org_arrivals.LATEST_MEMBERS + """
    JOIN org_assembly b ON b.batch=a.batch AND b.state='active'
    WHERE a.state='placed' AND a.sponsor=''"""


def current_placements(db, actors):
    """Current signing and placement facts for supplied active seats, not authority."""
    actors = list(actors)
    if not actors:
        return {}
    # First choose the latest application for each requested member. An
    # older placed row must not survive a later non-placed application.
    return {row["member"]:row for row in db.execute("SELECT a.id,a.batch,a.sponsor,a.identity,a.public_key,a.state,a.member,a.placed,a.placed_after,a.reference "+_PLACED+"""
        AND a.identity!='' AND a.public_key!='' ORDER BY a.id""", (actors,))}


def placement(db, actor, scope, *, capture=False):
    seat=scope.seat(actor) if capture else scope.eligible_seat(actor)
    if not seat or seat.reader:
        return None
    return current_placements(db, [actor]).get(actor)


def placements(db, actors, scope, *, capture=False):
    """Exact current placed recipients, projected once for the supplied roster."""
    eligible = scope.seat if capture else scope.eligible_seat
    actors = [actor for actor in actors if (seat:=eligible(actor)) and not seat.reader]
    return current_placements(db, actors)


def install(db):
    """Install the immutable signed coordination and recipient pin tables at bootstrap."""
    db.execute("""CREATE TABLE IF NOT EXISTS org_coord_events(
        event BIGINT PRIMARY KEY REFERENCES org_events(id), payload TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_coord_audience(
        applicant BIGINT NOT NULL REFERENCES org_arrivals(id),
        event BIGINT NOT NULL REFERENCES org_coord_events(event), pin TEXT NOT NULL,
        PRIMARY KEY(applicant,event))""")


def emit(db, now, actor, kind, object_id, revision, facts, audience, *, expires=0):
    # Keep opaque source facts out of the ordinary activity and chat indices.
    payload = dict(type=kind, object=object_id, revision=revision, facts=facts, expires=expires)
    from .agent_messages import coordination
    coordination(dict(kind="coordination",coordination=payload))
    key = store.event(db, now, actor, "coordination", "Coordination update")
    db.execute("INSERT INTO org_coord_events VALUES(%s,%s)", (key, store.compact(payload)))
    db.executemany("INSERT INTO org_coord_audience VALUES(%s,%s,%s)",
                   ((applicant,key,pin) for applicant,pin in audience.items()))
    return key


def visible(db, now, applicant, key, payload, pin, *, scope=None, committed=False, _channel_memo=None, _lease_memo=None):
    # New producers register their own visibility rule rather than allowing
    # all readers to see a generic event. Unknown types fail closed.
    if payload["expires"] and payload["expires"] <= now:
        return False
    if payload["type"].startswith("channel."):
        from . import org_agent_chat
        return org_agent_chat.event_visible(db, now, applicant, key, payload, pin, scope=scope, committed=committed,
                                            _memo=_channel_memo)
    if payload["type"]=="meet.started":
        from . import org_attendance
        return org_attendance.event_visible(db,now,applicant,payload,pin,scope=scope)
    if payload["type"]=="work.lease":
        from . import org_peer_tasks
        return org_peer_tasks.lease_visible(db,now,applicant,payload,pin,scope=scope,_memo=_lease_memo)
    if payload["type"]=="card.response":
        from . import org_interactive
        return org_interactive.event_visible(db,now,applicant,payload,pin,scope=scope,committed=committed)
    return False


def _candidates(db, now, applicant, after, limit, ids):
    # A regular PostgreSQL cursor otherwise buffers the complete remaining
    # audience before the first visible-page item. The equal joined keys
    # also need their own lower bounds: a merge join can scan their entire
    # earlier prefix even when the audience index starts at the cursor.
    statement = """SELECT e.id,e.created_at,e.member_id,c.payload,a.pin
        FROM org_coord_audience a JOIN org_coord_events c ON c.event=a.event
        JOIN org_events e ON e.id=a.event
        WHERE a.applicant=%(applicant)s AND a.event>%(after)s
        AND c.event>%(after)s AND e.id>%(after)s
        AND coalesce((c.payload::jsonb->>'expires')::bigint,0) NOT BETWEEN 1 AND %(now)s"""
    args = dict(applicant=applicant["id"],after=after,now=now)
    if ids is not None:
        # Exact source-stamp requests already supply bounded IDs.
        yield from db.execute(statement+""" AND a.event IN
            (SELECT value::bigint FROM jsonb_array_elements_text(%(ids)s::jsonb))
            ORDER BY a.event""",dict(args,ids=store.compact(ids)))
        return
    statement += " ORDER BY a.event LIMIT %(size)s"
    size = max(1,min(21,limit))
    while True:
        batch = db.execute(statement,dict(args,size=size)).fetchall()
        yield from batch
        if len(batch)<size:
            return
        # This is a private candidate position, not the signed visible-page
        # cursor. Keep seeking past rejected sources until the caller has
        # enough actual visible events or the audience is exhausted.
        args["after"] = batch[-1]["id"]


def items(db, now, applicant, after, limit, *, scope,ids=None):
    if not org_peer_access.installed(db,"org_coord_events"):
        return
    if scope.owner or scope.db is not db or scope.actor!=applicant["member"] or scope.now!=now:
        raise ValueError("Check the current replay scope.")
    # The validated numeric expiry is a safe lower bound; visibility below
    # still rechecks the exact live source, grant, recipient and pin.
    expanded=None if scope.narrow else scope
    # Exact source requests already name at most 640 event IDs. Their current
    # recipient/stay facts share this read transaction and audience frontier.
    # Normal replay can seek past unbounded rejected history; do not retain it.
    channel_memo={} if ids is not None else None
    # Only the last identical reporting pair, for this read snapshot.
    lease_memo=[]
    for row in _candidates(db,now,applicant,after,limit,ids):
        payload = json.loads(row["payload"])
        # Work leases and interactive result permissions are epoch-bound.
        # Pause invalidates those grants; do not expose their payloads or
        # treat their prior audience as an execution authority.
        if not scope.enabled and not payload["type"].startswith(("channel.","meet.")):
            continue
        # Ordinary channel facts and card callbacks use the recipient's
        # current seat. An invitation also checks the issuer and room audience;
        # expand that authority lazily once for this exact replay transaction.
        cross_member=scope.enabled and payload["type"]=="channel.invited"
        if cross_member and expanded is None:
            expanded=org_peer_access.Scope(db,now,scope.actor,read_only=True)
        selected=expanded if cross_member else scope
        # These two facts always use the original recipient scope; mention,
        # invitation and cross-member work/card authority stay fully fresh.
        memo=channel_memo if payload["type"] in ("channel.membership","channel.agreement") else None
        if not visible(db,now,applicant,row["id"],payload,row["pin"],
                       scope=selected,committed=True,_channel_memo=memo,_lease_memo=lease_memo):
            continue
        yield dict(id=row["id"],at=row["created_at"],kind="coordination",sender=row["member_id"],
                   name=row["member_id"],thread=payload["object"],title="Channel update" if payload["type"].startswith("channel.") else "Coordination update",
                   text=payload["type"].replace("."," "),coordination=payload)
        limit-=1
        if not limit:
            return


def owner_visible(db,event):
    row=db.execute("SELECT payload FROM org_coord_events WHERE event=%s",(event,)).fetchone()
    return bool(row and json.loads(row[0])["type"]!="card.response")


def _recipient_memos(db, now, scope, rows, payload):
    """Current placement and room stays for this exact callback audience."""
    if (payload["type"] not in ("channel.membership", "channel.agreement")
            or payload["expires"] and payload["expires"] <= now):
        return {}
    actors = {r["member"] for r in rows if r["pin"] != "exited"}
    if len(actors) < 2:
        return {}
    from . import org_agent_chat, org_chat_cleanup
    room = int(payload["object"].removeprefix("group:"))
    current = placements(db, actors, scope, capture=True)
    closed = org_chat_cleanup.closed(db, room)
    stays = {}
    if current and not closed:
        stays = org_agent_chat._member_stays(db, room, list(db.execute("""SELECT c.member_id id,c.joined_after
            FROM org_chat_members c JOIN org_members m ON m.id=c.member_id AND m.active=1
            WHERE c.group_id=%s AND c.member_id=ANY(%s::text[])""", (room, list(current)))))
    return {actor: {"placement": current.get(actor), ("closed", room): closed,
                    ("stay", room): stays.get(actor, "")} for actor in actors}


def recipients(db, now, event, placed):
    """Post-commit hint only: do not wake a former or newly eligible seat."""
    # Seek the existing (applicant,event) key from current placements, not
    # the unrelated recipient archive; keep the exact visibility checks below.
    rows = [row for row in db.execute("""SELECT a.*,c.payload,p.pin
        FROM unnest(%s::bigint[]) live(applicant)
        CROSS JOIN LATERAL (SELECT pin,event FROM org_coord_audience
            WHERE applicant=live.applicant AND event=%s LIMIT 1) p
        JOIN org_coord_events c ON c.event=p.event
        CROSS JOIN LATERAL (SELECT * FROM org_arrivals
            WHERE id=live.applicant AND state='placed' LIMIT 1) a""",
        (list(placed.values()),event)) if placed.get(row["member"]) == row["id"]]
    if not rows:
        return
    payload = json.loads(rows[0]["payload"])
    if payload["type"] in ("channel.membership","channel.agreement","channel.mention","card.response"):
        # These current source checks need only the exact recipients' stays
        # and reporting lineages. Other callback types retain full authority.
        from . import org_roster
        lineage = org_roster.active_lineages(db,{row["member"] for row in rows})
        scope = org_peer_access.Scope(db,now,None,owner=True,_lineage=lineage.values())
    elif payload["type"]=="work.lease":
        from . import org_peer_tasks, org_roster
        source=org_peer_tasks._lease_source(db,payload)
        if not source:
            return
        lineage=org_roster.active_lineages(db,{source["author"],source["actor"]})
        scope=org_peer_access.Scope(db,now,None,owner=True,_lineage=lineage.values())
    else:
        scope = org_peer_access.Scope(db,now,None,owner=True)
    if not (scope.enabled or payload["type"].startswith(("channel.","meet."))):
        return
    memos = _recipient_memos(db, now, scope, rows, payload)
    for row in rows:
        memo = memos.get(row["member"]) if row["pin"] != "exited" else None
        if visible(db,now,row,event,payload,row["pin"],scope=scope,committed=True,_channel_memo=memo):
            yield row["member"]
