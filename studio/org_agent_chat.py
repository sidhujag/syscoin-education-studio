"""Explicit signed channel operations. Existing shared chat is the content store.

An agent-created Studio channel is owner-visible. The original creator's
current membership, not organization rank, conveys invitation authority.
"""

from . import (org_chat, org_coord_events, org_groups, org_peer_access,
               org_people, org_replies, org_store as store)
from .agent_store import digest, identifier, encode
from .client_invites import TTL

_MAX = 2**63-1
_CHANGED = "Check the current channel, invitation and audience."
_READS = {"list", "get", "contacts", "invitations", "card"}
_ROOM_PENDING_INVITES = """FROM org_channel_invites WHERE room=%s AND state='pending'
    AND expires>%s ORDER BY event DESC LIMIT 64"""


def native(db, room):
    return (org_peer_access.installed(db,"org_agent_channels") and
            db.execute("SELECT * FROM org_agent_channels WHERE room=%s",(room,)).fetchone())


def _joined_markers(db, room, actors):
    # The membership writer serializes a canonical array of string IDs.
    # Exact containment uses the indexed original marker, not a new stay.
    return {row["actor"]:row for row in db.execute("""SELECT a.actor,j.revision,j.action
        FROM unnest(%s::text[]) a(actor)
        CROSS JOIN LATERAL (WITH matches AS MATERIALIZED (
            SELECT c.revision,c.action FROM org_chat_changes c
            WHERE c.room=%s AND c.action IN ('created','added')
                AND c.members::jsonb @> jsonb_build_array(a.actor))
            SELECT revision,action FROM matches ORDER BY revision DESC LIMIT 1) j""",(list(actors),room))}


def _membership(db, room, actor, *, joined=False):
    if org_peer_access.installed(db,"org_chat_changes"):
        if joined:
            return _joined_markers(db,room,[actor]).get(actor)
        return db.execute("""SELECT c.revision,c.action FROM org_chat_changes c
            WHERE c.room=%s AND
            EXISTS(SELECT 1 FROM jsonb_array_elements_text(c.members::jsonb) WHERE value=%s)
            ORDER BY c.revision DESC LIMIT 1""",(room,actor)).fetchone()


def _member_after(db, room, actor):
    row = db.execute("""SELECT c.joined_after FROM org_chat_members c
        JOIN org_members m ON m.id=c.member_id AND m.active=1
        WHERE c.group_id=%s AND c.member_id=%s""",(room,actor)).fetchone()
    return row[0] if row else None


def _stay_stamp(room,actor,after,revision):
    return digest([room,actor,after,revision])


def _stay(db, room, actor):
    after = _member_after(db,room,actor)
    if after is None:
        return ""
    # A remove/add with no intervening chat message can reuse joined_after.
    # The existing membership markers preserve its separate generation.
    joined = _membership(db,room,actor,joined=True)
    return _stay_stamp(room,actor,after,joined["revision"] if joined else 0)


_placed = org_coord_events.placement

def _admin(db, room, applicant, scope, *, stay=None):
    row = native(db,room)
    return bool(row and row["admin"]==applicant["id"]
                and scope.eligible_seat(applicant["member"])
                and row["stay"]==(stay if stay is not None else _stay(db,room,applicant["member"])))


def _list_admins(db, rooms, applicant, scope):
    """Check the original creator stays of only this authorized list page."""
    if not rooms or not org_peer_access.installed(db,"org_agent_channels"):
        return set()
    native=dict(db.execute("""SELECT room,stay FROM org_agent_channels
        WHERE room=ANY(%s::bigint[]) AND admin=%s""",(list(rooms),applicant["id"])))
    actor=applicant["member"]
    if not native or not scope.eligible_seat(actor):
        return set()
    stays=dict(db.execute("""SELECT c.group_id,c.joined_after FROM org_chat_members c
        JOIN org_members m ON m.id=c.member_id AND m.active=1
        WHERE c.group_id=ANY(%s::bigint[]) AND c.member_id=%s""",(sorted(native),actor)))
    markers={}
    if stays and org_peer_access.installed(db,"org_chat_changes"):
        # The latest exact created/added marker, even when a new stay reused
        # the same joined_after event number. Bound to the owned page rooms.
        markers=dict(db.execute("""SELECT r.room,j.revision
            FROM unnest(%s::bigint[]) r(room)
            CROSS JOIN LATERAL (WITH matches AS MATERIALIZED (
                SELECT c.revision FROM org_chat_changes c
                WHERE c.room=r.room AND c.action IN ('created','added')
                    AND c.members::jsonb @> jsonb_build_array(%s::text))
                SELECT revision FROM matches ORDER BY revision DESC LIMIT 1) j""",(sorted(stays),actor)))
    return {room for room,expected in native.items() if expected==(
        _stay_stamp(room,actor,stays[room],markers.get(room,0)) if room in stays else "")}


def _room(db, now, room):
    org_chat._group(db,room)
    group = org_groups.groups(db,now,[room]).get(room)
    if not group:
        raise store.Conflict(_CHANGED)
    return group


def _member_stays(db, room, rows):
    """Read the latest exact join marker per current member."""
    pending = {row["id"]:row["joined_after"] for row in rows}
    joined = (_joined_markers(db,room,pending) if pending and
              org_peer_access.installed(db,"org_chat_changes") else {})
    return {actor:_stay_stamp(room,actor,after,joined[actor]["revision"] if actor in joined else 0)
            for actor,after in pending.items()}


def _members(db, room, scope, *, capture=False):
    members = []
    rows=list(db.execute("""SELECT c.member_id id,c.joined_after,m.name,m.role
        FROM org_chat_members c JOIN org_members m ON m.id=c.member_id AND m.active=1
        WHERE c.group_id=%s ORDER BY c.member_id""",(room,)))
    placements=org_coord_events.placements(db,(r["id"] for r in rows),scope,capture=capture or not scope.enabled)
    stays = _member_stays(db,room,rows)
    for r in rows:
        a = placements.get(r["id"])
        seat = scope.seat(r["id"])
        members.append(dict(id=r["id"],name=r["name"],role=r["role"],
                            stay=stays[r["id"]], after=r["joined_after"],
                            placement=a["id"] if a else 0, seat=seat.key if seat else ""))
    return members


def _people(db, room):
    return org_people.people(db,room,joined=True)


def _view(db, now, group, applicant, scope, *, participants=None):
    room = group["id"]
    members, people = participants if participants is not None else (_members(db,room,scope), _people(db,room))
    stay = next((m["stay"] for m in members if m["id"]==applicant["member"]), "")
    status = group["status"]
    # Include the current shared-work generation, occupied seats and humans;
    # a change of role, audience or access never silently rebases a draft.
    audience = digest([room,group["revision"],group["archive_serial"],scope.epoch,members,people])
    return dict(group_id=room,title=group["title"],revision=group["revision"],audience=audience,
                admin=_admin(db,room,applicant,scope,stay=stay), owner_visible=True,
                members=[{k:m[k] for k in ("id","name","role")} for m in members],
                people=[{k:p[k] for k in ("id","name")} for p in people],
                checkpoint=status["checkpoint"],concluded=status["concluded"],archived=status["archived"])


def _current(db, now, applicant, scope, data, *, allow_invited=False):
    group = _room(db,now,data["group_id"])
    if not allow_invited and _member_after(db,group["id"],applicant["member"]) is None:
        raise store.Conflict(_CHANGED)
    # Capture the exact checked audience before any mutation.
    participants = _members(db,group["id"],scope), _people(db,group["id"])
    view = _view(db,now,group,applicant,scope,participants=participants)
    if (type(data["revision"]) is not int or data["revision"]!=view["revision"]
            or data["audience"]!=view["audience"]):
        raise store.Conflict(_CHANGED)
    return group,view,participants


def _open(view):
    if view["archived"] or view["concluded"]:
        raise store.Conflict("Reopen the channel before making this change.")


def _contact(db, scope, issuer, actor):
    from . import org_arrival_mail
    contacts=org_arrival_mail._contacts(db,store.member(db,issuer),ids=[actor])
    # A direct colleague can be messaged without a reporting relationship.
    # Room invitations retain their original reporting/team eligibility and
    # still require the target's own explicit acceptance.
    if actor not in contacts or contacts[actor]["relation"]=="colleague":
        return None
    a = _placed(db,actor,scope)
    if a:
        return a,scope.seat(actor).grant


def _invitations(db):
    return org_peer_access.installed(db,"org_channel_invites")


def _valid_invite(db, now, scope, row, *, current_room=None):
    if not row or row["state"]!="pending" or row["expires"]<=now:
        return None
    issuer = db.execute("SELECT * FROM org_arrivals WHERE id=%s",(row["issuer"],)).fetchone()
    target = db.execute("SELECT * FROM org_arrivals WHERE id=%s",(row["target"],)).fetchone()
    if not issuer or not target or not _admin(db,row["room"],issuer,scope):
        return None
    current = _placed(db,issuer["member"],scope)
    contact = _contact(db,scope,issuer["member"],target["member"])
    if (not current or current["id"]!=issuer["id"] or not contact or contact[0]["id"]!=target["id"]
            or scope.seat(issuer["member"]).grant!=row["issuer_seat"]
            or contact[1]!=row["target_seat"] or _stay(db,row["room"],target["member"])):
        return None
    try:
        if current_room is None:
            group, participants = _room(db,now,row["room"]), None
        else:
            group, participants = current_room
            if group["id"] != row["room"]:
                raise ValueError(_CHANGED)
        view = _view(db,now,group,target,scope,participants=participants)
        _open(view)
    except ValueError:
        return None
    return view,issuer,target


def _audience(db, now, room, *, exited=()):
    scope = org_peer_access.Scope(db,now,None,owner=True)
    result = {}
    for member in _members(db,room,scope,capture=True):
        if member["placement"]:
            result[member["placement"]] = member["stay"]
    for actor in exited:
        if a:=_placed(db,actor,scope,capture=True):
            result[a["id"]] = "exited"
    return result


def membership(db, now, room, actor, action, people):
    """Hook once on the existing committed membership marker, including owner removals."""
    if not native(db,room):
        return
    revision = db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
    audience = _audience(db,now,room,exited=people if action in ("left","removed") else ())
    return org_coord_events.emit(db,now,actor,"channel.membership","group:"+str(room),revision,
                                 dict(action=action,members=sorted(people)),audience)


def event_visible(db, now, applicant, key, payload, pin, *, scope=None, committed=False, _memo=None):
    scope = scope or org_peer_access.Scope(db,now,applicant["member"],read_only=True)
    actor = applicant["member"]
    if payload["type"] not in ("channel.membership","channel.agreement"):
        _memo=None
    def current(key, read):
        if _memo is None:
            return read()
        if key not in _memo:
            _memo[key]=read()
        return _memo[key]
    # Existing channel membership facts are communication history, even if
    # work is paused. Invitations and mention actions remain grant-bound.
    placed = current("placement",lambda:_placed(db,actor,scope,capture=True))
    if not placed or placed["id"]!=applicant["id"]:
        return False
    room = int(payload["object"].removeprefix("group:"))
    if payload["type"]=="channel.invited":
        if not scope.enabled:
            return False
        row = db.execute("SELECT * FROM org_channel_invites WHERE event=%s",(key,)).fetchone() if _invitations(db) else None
        return bool(row and row["target"]==applicant["id"] and pin=="invited"
                    and _valid_invite(db,now,scope,row))
    if payload["type"]=="channel.invitation_state":
        facts=payload["facts"]
        row=db.execute("SELECT * FROM org_channel_invites WHERE event=%s",(facts["invitation"],)).fetchone() if _invitations(db) else None
        # The terminal fact belongs to the two original placements, even
        # if a later role or room revision changed. No content is included.
        return bool(row and row["room"]==room and row["state"]==facts["state"]
                    and applicant["id"] in (row["issuer"],row["target"]) and pin=="invite-result")
    if payload["type"]=="channel.mention":
        from . import org_chat_cleanup
        stay=_stay(db,room,actor)
        if (not stay or org_chat_cleanup.closed(db,room)
                or pin!=digest([stay,scope.seat(actor).grant])):
            return False
        source=payload["facts"]["message"]
        member=db.execute("SELECT joined_after FROM org_chat_members WHERE group_id=%s AND member_id=%s",(room,actor)).fetchone()
        return bool(member and member[0]<source<key and org_replies.visible_parent(db,now,room,source,member[0],committed=committed))
    if payload["type"] not in ("channel.membership","channel.agreement"):
        return False
    if pin=="exited":
        latest=current(("membership",room),lambda:_membership(db,room,actor))
        return bool(payload["type"]=="channel.membership" and payload["facts"]["action"] in ("left","removed")
                    and actor in payload["facts"]["members"] and not current(("stay",room),lambda:_stay(db,room,actor))
                    and latest and latest["revision"]==payload["revision"]
                    and latest["action"]==payload["facts"]["action"])
    from . import org_chat_cleanup
    return (not current(("closed",room),lambda:org_chat_cleanup.closed(db,room))
            and current(("stay",room),lambda:_stay(db,room,actor))==pin)


def _read(db, now, applicant, scope, data):
    action, actor = data["action"], applicant["member"]
    if action=="card" and set(data)=={"action","event"}:
        from . import org_interactive
        if not (current:=_placed(db,actor,scope)) or current["id"]!=applicant["id"]:
            raise store.Conflict(_CHANGED)
        return org_interactive.current(db,now,actor,data["event"])[1]
    if action=="get" and set(data)=={"action","group_id"}:
        group_id=store.integer(data["group_id"],1,_MAX,"group")
        if _member_after(db,group_id,actor) is None:
            raise store.Conflict(_CHANGED)
        group = _room(db,now,group_id)
        participants = _members(db,group_id,scope), _people(db,group_id)
        view = _view(db,now,group,applicant,scope,participants=participants)
        if view["admin"] and _invitations(db):
            # All candidates belong to the already checked room. Reuse its
            # current audience, not the caller-specific administration flag.
            view["invitations"] = [dict(id=r["event"],member=target["member"],expires=r["expires"])
                for r in db.execute("SELECT * "+_ROOM_PENDING_INVITES,(group_id,now))
                if (valid:=_valid_invite(db,now,scope,r,current_room=(group,participants))) for target in [valid[2]]]
        return view
    if action=="list" and set(data)=={"action","before"}:
        from . import org_chat_cleanup, org_group_sources
        before=store.integer(data["before"],0,_MAX,"before")
        rows=db.execute("""SELECT g.id,g.title,g.revision
            FROM org_chat_groups g JOIN org_chat_members c ON c.group_id=g.id
            WHERE c.member_id=%s AND g.id<%s""" + org_chat_cleanup.exclude_closed(db,"g.id") +
            " ORDER BY g.id DESC LIMIT 21",(actor,before or _MAX))
        groups={r["id"]:dict(r) for r in rows}
        org_group_sources.mask(db,groups)
        admins=_list_admins(db,groups,applicant,scope)
        items = [dict(group_id=r["id"],title=r["title"],revision=r["revision"],owner_visible=True,
                      admin=r["id"] in admins) for r in groups.values()]
        return dict(items=items[:20],before=items[19]["group_id"] if len(items)>20 else 0)
    if action=="contacts" and (set(data)=={"action","ids"} or set(data)-{"query"} in
            ({"action"},{"action","after"},{"action","after","grant"})):
        from . import org_arrival_mail
        if "ids" in data:
            from .agent_chat import contact_ids
            ids=contact_ids(data["ids"])
            contacts=org_arrival_mail._contact_view(org_arrival_mail._contact_roster(db,actor=actor,ids=ids),actor)
        else:
            ids=None
            contacts=org_arrival_mail._contacts(db,store.member(db,actor))
        items,placed = org_arrival_mail._contact_items(db,contacts,scope)
        if ids is not None:
            items=[item for item in items if item["id"] in ids]
            placed={key:placed[key] for key in ids if key in placed}
        preferences=org_arrival_mail._preference_states(db,applicant["identity"],placed)
        for item in items:
            if (state:=preferences.get(item["id"])) and state[0]!="normal":
                item["preference"]=state[0]
        if ids is None:
            from . import org_peer_resources, org_roster
            query=org_roster._name_key(store.clean(data.get("query",""),200,"contact search",optional=True))
            if query:
                terms=query.split()
                def matches(item):
                    labels=(org_roster._name_key(item[field]) for field in
                            ("id","name","role","sector","rank","relation"))
                    return any(all(term in label for term in terms) for label in labels)
                items=[item for item in items if matches(item)]
            namespace=["contacts",query] if query else "contacts"
            answer=org_peer_resources.inventory_page(items,scope.seat(actor).grant,namespace,data,"items")
        else:
            answer=dict(items=items)
        # Auxiliary signed recipient-only cutoff, independent of the contact
        # page identity and only for contacts actually returned.
        answer["current_preferences"]={item["id"]:preferences[item["id"]][1]
                for item in answer["items"] if item["id"] in preferences}
        return answer
    if action=="invitations" and set(data)=={"action","before"}:
        before=store.integer(data["before"],0,_MAX,"before")
        items,size=[],2  # Compact JSON list brackets.
        page_size=20
        if _invitations(db):
            source="org_channel_invites"
            rooms_only=""
            args=(applicant["id"],now,before or _MAX)
            # Every valid invitation belongs to an existing chat group. For a
            # small complete group set, seek live room invitations instead of
            # scanning the recipient's expired and settled event history.
            # Large or older stores retain the original event-ordered stream.
            rooms=[r[0] for r in db.execute("SELECT id FROM org_chat_groups LIMIT %s",(page_size+1,))]
            if len(rooms)<=page_size:
                if not rooms:
                    return dict(items=[],before=0)
                rooms_only=" AND room IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))"
                args+=(store.compact(rooms),)
            for row in db.execute(f"""SELECT * FROM {source} WHERE target=%s AND state='pending'
                AND expires>%s AND event<%s{rooms_only} ORDER BY event DESC""",args):
                if valid:=_valid_invite(db,now,scope,row):
                    view,issuer,_=valid
                    # Preview current audience, not a checkpoint or prior
                    # messages in a room the target has not yet joined.
                    preview={k:view[k] for k in ("group_id","title","revision","audience","owner_visible","members","people")}
                    item=dict(id=row["event"],from_member=issuer["member"],expires=row["expires"],channel=preview)
                    if len(items)==page_size:
                        return dict(items=items,before=items[-1]["id"])
                    cost=len(encode(item).encode())+int(bool(items))  # Include the separating comma.
                    if size+cost>54000:
                        if not items:
                            raise store.Conflict("Choose a smaller channel audience.")
                        return dict(items=items,before=items[-1]["id"])
                    size+=cost
                    items.append(item)
        return dict(items=items,before=0)
    raise ValueError("Choose a channel read.")


def install(db):
    """Install the native group membership/invitation and receipt index after arrivals and coordination."""
    db.execute("""CREATE TABLE IF NOT EXISTS org_agent_channels(
        room BIGINT PRIMARY KEY REFERENCES org_chat_groups(id),
        admin BIGINT NOT NULL REFERENCES org_arrivals(id), stay TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_channel_invites(
        event BIGINT PRIMARY KEY REFERENCES org_coord_events(event),room BIGINT REFERENCES org_chat_groups(id),
        issuer BIGINT REFERENCES org_arrivals(id),target BIGINT REFERENCES org_arrivals(id),
        issuer_seat TEXT NOT NULL,target_seat TEXT NOT NULL,expires BIGINT NOT NULL,state TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS org_channel_invitee ON org_channel_invites(target,event)")
    db.execute("CREATE INDEX IF NOT EXISTS org_channel_invite_room ON org_channel_invites(room,state,expires)")
    db.execute("""CREATE INDEX IF NOT EXISTS org_arrival_chat_receipt_event
        ON org_arrival_receipts((result::jsonb->>'event_id'))
        WHERE action='chat' AND jsonb_typeof(result::jsonb->'event_id')='number'""")


def _mutation(db, now, applicant, scope, data):
    actor, action = applicant["member"], data["action"]
    fields = {"action","operation"}
    room_fields=fields|{"group_id","revision","audience"}
    if action=="preference" and set(data)==fields|{"member","seat","mode"}:
        from . import org_arrival_mail
        own,target=org_arrival_mail._pair_placements(db,now,actor,identifier(data["member"]))
        if own["id"]!=applicant["id"] or scope.seat(target["member"]).grant!=data["seat"]:
            raise store.Conflict(_CHANGED)
        return org_arrival_mail.preference(db,applicant,target,data["mode"])
    if action=="respond" and set(data)==fields|{"event","stamp","button","values"}:
        from . import org_interactive
        if not (current:=_placed(db,actor,scope)) or current["id"]!=applicant["id"]:
            raise store.Conflict(_CHANGED)
        return org_interactive.respond(db,now,actor,data)
    if action=="create" and set(data)==fields|{"title"}:
        title=store.clean(data["title"],72,"group name")
        if db.execute("SELECT 1 FROM org_chat_groups WHERE creator=%s AND lower(title COLLATE \"C\")=lower(%s COLLATE \"C\")",(actor,title)).fetchone():
            raise store.Conflict("You already have a group by that name.")
        room=db.execute("INSERT INTO org_chat_groups(title,creator,created_at) VALUES(%s,%s,%s) RETURNING id",(title,actor,now)).fetchone()[0]
        _join(db,room,actor)
        # The existing membership marker pins the original creator stay.
        db.execute("INSERT INTO org_agent_channels VALUES(%s,%s,%s)",(room,applicant["id"],""))
        org_chat.membership(db,now,room,actor,"created",[actor])
        db.execute("UPDATE org_agent_channels SET stay=%s WHERE room=%s",(_stay(db,room,actor),room))
        return dict(group_id=room,revision=1)
    if action in ("accept","decline","withdraw"):
        wanted = fields|{"invitation"} if action!="accept" else room_fields|{"invitation"}
        if set(data)!=wanted or not _invitations(db):
            raise ValueError("Choose a current invitation.")
        key=store.integer(data["invitation"],1,_MAX,"invitation")
        row=db.execute("SELECT * FROM org_channel_invites WHERE event=%s",(key,)).fetchone()
        valid=_valid_invite(db,now,scope,row)
        if not valid or row["issuer" if action=="withdraw" else "target"]!=applicant["id"]:
            raise store.Conflict(_CHANGED)
        room=row["room"]
        if action=="accept":
            if data["group_id"]!=room:
                raise store.Conflict(_CHANGED)
            group,view,_=_current(db,now,applicant,scope,data,allow_invited=True)
            if len(view["members"])>=64:
                raise ValueError("This channel has reached its member limit.")
            _join(db,room,actor)
            db.execute("UPDATE org_chat_groups SET revision=revision+1 WHERE id=%s",(room,))
            db.execute("UPDATE org_channel_invites SET state='accepted' WHERE event=%s",(key,))
            org_chat.membership(db,now,room,actor,"added",[actor])
            return dict(group_id=room,revision=view["revision"]+1,invitation=key,state="accepted")
        state="withdrawn" if action=="withdraw" else "declined"
        db.execute("UPDATE org_channel_invites SET state=%s WHERE event=%s",(state,key))
        org_coord_events.emit(db,now,actor,"channel.invitation_state","group:"+str(room),valid[0]["revision"],
                              dict(invitation=key,state=state),{row["issuer"]:"invite-result",row["target"]:"invite-result"})
        return dict(group_id=room,invitation=key,state=state)
    if action=="invite" and set(data)==room_fields|{"member","seat"}:
        group,view,_=_current(db,now,applicant,scope,data)
        _open(view)
        target=_contact(db,scope,actor,identifier(data["member"]))
        room=group["id"]
        if not view["admin"] or not target or target[1]!=data["seat"] or _stay(db,room,data["member"]):
            raise store.Conflict(_CHANGED)
        # A deliberate missing index does not change current invitation
        # authority. Repair on an actual admitted writer only.
        if not db.execute("SELECT to_regclass('org_channel_invite_room')").fetchone()[0]:
            db.execute("CREATE INDEX org_channel_invite_room ON org_channel_invites(room,state,expires)")
        pending = list(db.execute("""SELECT * FROM org_channel_invites WHERE room=%s AND state='pending'
            AND expires>%s""",(room,now)))
        for old in pending:
            if not _valid_invite(db,now,scope,old):
                db.execute("UPDATE org_channel_invites SET state='superseded' WHERE event=%s",(old["event"],))
            elif old["target"]==target[0]["id"]:
                raise store.Conflict("This member already has a current invitation.")
        if db.execute("""SELECT count(*) FROM org_channel_invites WHERE room=%s AND state='pending'
            AND expires>%s""",(room,now)).fetchone()[0]>=20:
            raise ValueError("Finish existing invitations first.")
        expires=now+TTL
        event=org_coord_events.emit(db,now,actor,"channel.invited","group:"+str(room),group["revision"],
                                    dict(member=data["member"]),{target[0]["id"]:"invited"},expires=expires)
        db.execute("INSERT INTO org_channel_invites VALUES(%s,%s,%s,%s,%s,%s,%s,'pending')",
                   (event,room,applicant["id"],target[0]["id"],scope.seat(actor).grant,target[1],expires))
        return dict(invitation=event,group_id=room,expires=expires,state="pending")
    if action in ("remove","leave") and set(data)==room_fields|({"member"} if action=="remove" else set()):
        group,view,_=_current(db,now,applicant,scope,data)
        room=group["id"]
        member=identifier(data["member"]) if action=="remove" else actor
        if action=="remove" and (not view["admin"] or member==actor or not _stay(db,room,member)):
            raise store.Conflict(_CHANGED)
        if not db.execute("DELETE FROM org_chat_members WHERE group_id=%s AND member_id=%s",(room,member)).rowcount:
            raise store.Conflict(_CHANGED)
        db.execute("UPDATE org_chat_groups SET revision=revision+1 WHERE id=%s",(room,))
        org_chat.membership(db,now,room,actor,"removed" if action=="remove" else "left",[member])
        return dict(group_id=room,revision=view["revision"]+1)
    if action=="post" and room_fields|{"body"}<=data.keys()<=room_fields|{"body","reply_to","attachment","mentions","supersedes"}:
        group,view,(members,people)=_current(db,now,applicant,scope,data)
        _open(view)
        room=group["id"]
        if len(view["members"])<2 and not view["people"]:
            raise store.Conflict("Invite someone before posting to this channel.")
        from .client_dialogue import mail_text
        body=mail_text(data["body"],1200)
        if "attachment" in data:
            from . import org_interactive
            if body!=org_interactive.BODY:
                raise ValueError("Use the card text for an interactive message.")
        send=dict(group_id=room,revision=view["revision"],body=body)
        if "reply_to" in data:
            target=store.integer(data["reply_to"],1,_MAX,"message")
            all_members=members+people
            if not org_replies.visible_parent(db,now,room,target,max(m["after"] for m in all_members)):
                raise store.Conflict("Choose a message visible to the whole current audience.")
            send["reply_to"]=target
        if "supersedes" in data:
            if "attachment" in data:
                raise ValueError("Use a plain message to amend conversation.")
            send["supersedes"]=data["supersedes"]
        mentions={}
        if "mentions" in data:
            requested=data["mentions"]
            if (type(requested) is not list or not 1<=len(requested)<=16
                    or any(type(m) is not str for m in requested) or len(set(requested))!=len(requested)
                    or actor in requested or "attachment" in data):
                raise ValueError("Choose distinct current channel members for attention.")
            audience={m["id"]:m for m in members}
            send["mentions"]=requested
            for member in requested:
                if not (target:=audience.get(identifier(member))) or not target["placement"]:
                    raise store.Conflict(_CHANGED)
                mentions[target["placement"]]=digest([target["stay"],scope.seat(member).grant])
        # A post is speech, not an instruction to a centrally hosted model.
        result=org_chat.post(db,now,send,actor=actor,passive=True)
        if "attachment" in data:
            org_interactive.add(db,now,applicant,scope,room,send,result["event_id"],data["attachment"])
        if mentions:
            org_coord_events.emit(db,now,actor,"channel.mention","group:"+str(room),view["revision"],
                                  dict(message=result["event_id"]),mentions)
        return result
    if action=="conclude" and set(data)==room_fields|{"checkpoint"}:
        group,view,_=_current(db,now,applicant,scope,data)
        _open(view)
        if (data["checkpoint"]!=view["checkpoint"] or not group["last"]
                or not org_replies.visible_parent(db,now,group["id"],group["last"],
                    db.execute("SELECT joined_after FROM org_chat_members WHERE group_id=%s AND member_id=%s",
                               (group["id"],actor)).fetchone()[0])):
            raise store.Conflict(_CHANGED)
        result=org_groups._change(db,now,group,actor,"conclude_group")
        org_coord_events.emit(db,now,actor,"channel.agreement","group:"+str(group["id"]),group["revision"],
                              dict(concluded=result["concluded"]),_audience(db,now,group["id"]))
        return result
    raise ValueError("Choose a supported signed channel action.")


def _join(db,room,actor):
    boundary=db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
    db.execute("INSERT INTO org_chat_members(group_id,member_id,joined_after,seen) VALUES(%s,%s,%s,%s)",(room,actor,boundary,boundary))


def _receipt_view(db,now,applicant,result,*,action):
    # Durable receipts retain just the original result. These two exact,
    # disjoint views are freshly derived for the current signed placement.
    answer=dict(receipt=result) if action=="receipt" else result
    # Mentioned posts also carry their original responders on both paths.
    if (action in ("post","receipt") and isinstance(result,dict)
            and set(result) in ({"event_id"},{"event_id","responders"})):
        from . import org_agent_history
        if observation:=org_agent_history.own_post(db,now,applicant,result["event_id"],"group"):
            return dict(answer,observation=observation)
    if action in ("preference","receipt"):
        from . import org_arrival_mail
        if current:=org_arrival_mail.current_preference(db,now,applicant,result):
            return dict(answer,current_preference=current)
    return answer


def _room_scope(db, now, applicant, room, *, read_only):
    """Project only the current room and its existing bounded invite candidates."""
    actor=applicant["member"]
    targets=[]
    if _member_after(db,room,actor) is not None:
        targets=[row[0] for row in db.execute("SELECT member_id FROM org_chat_members WHERE group_id=%s",(room,))]
        if _invitations(db) and (admin:=native(db,room)) and admin["admin"]==applicant["id"]:
            targets.extend(row[0] for row in db.execute(f"""WITH candidates AS (SELECT issuer,target {_ROOM_PENDING_INVITES})
                SELECT a.member FROM candidates c JOIN org_arrivals a ON a.id IN (c.issuer,c.target)""",(room,now)))
    return org_peer_access.Scope.current_actors(db,now,actor,targets,read_only=read_only)


def exchange(db, now, applicant, data):
    if applicant["sponsor"] or store.member(db,applicant["member"])["reading_project"] is not None:
        raise store.Conflict(_CHANGED)
    action=data.get("action")
    if not isinstance(action,str):
        raise ValueError("Choose a signed channel action.")
    # Exact committed outcomes remain reconcilable by the original signed
    # placement even when its shared-work permission is subsequently closed.
    if action=="receipt":
        if set(data)!={"action","operation"}:
            raise ValueError("Choose an operation receipt.")
        saved=db.execute("""SELECT result FROM org_arrival_receipts WHERE applicant=%s
            AND action='chat' AND operation=%s""",(applicant["id"],identifier(data["operation"]))).fetchone()
        import json
        return _receipt_view(db,now,applicant,json.loads(saved[0]) if saved else None,action=action)
    key=None
    if action not in _READS:
        key=(applicant["id"],"chat",identifier(data.get("operation")))
        checksum=digest(data)
        old=db.execute("""SELECT checksum,result FROM org_arrival_receipts
            WHERE applicant=%s AND action=%s AND operation=%s""",key).fetchone()
        if old:
            if old[0]!=checksum:
                raise store.Conflict("This channel operation has different contents.")
            import json
            return _receipt_view(db,now,applicant,json.loads(old[1]),action=action)
    from . import org_shared_work
    communication=org_shared_work.access(db)["explicit"] and action in ("get","list","post","contacts","preference")
    if action=="contacts" and set(data)=={"action","ids"}:
        from .agent_chat import contact_ids
        scope=org_peer_access.Scope.current_actors(db,now,applicant["member"],
            contact_ids(data["ids"]),read_only=communication)
    elif action=="list":
        # The page and exact creator stays need only the current caller.
        scope=org_peer_access.Scope.current_actors(db,now,applicant["member"],read_only=communication)
    elif action=="get" and set(data)=={"action","group_id"} and type(data["group_id"]) is int and 0<data["group_id"]<=_MAX:
        scope=_room_scope(db,now,applicant,data["group_id"],read_only=communication)
    else:
        scope=org_peer_access.Scope(db,now,applicant["member"],read_only=communication)
    if action in _READS:
        return _read(db,now,applicant,scope,data)
    result=_mutation(db,now,applicant,scope,data)
    if action=="post" and not db.execute("SELECT to_regclass('org_arrival_chat_receipt_event')").fetchone()[0]:
        db.execute("""CREATE INDEX org_arrival_chat_receipt_event
            ON org_arrival_receipts((result::jsonb->>'event_id'))
            WHERE action='chat' AND jsonb_typeof(result::jsonb->'event_id')='number'""")
    db.execute("INSERT INTO org_arrival_receipts VALUES(%s,%s,%s,%s,%s)",(*key,checksum,encode(result)))
    return _receipt_view(db,now,applicant,result,action=action)
