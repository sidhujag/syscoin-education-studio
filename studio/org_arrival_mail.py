"""Direct mail and addressed group requests for a signed, currently placed applicant.

The exchange owns authentication and the write transaction. Mail is never a
decision, a task result or a request for the workspace to pay for inference.
"""

from contextlib import nullcontext
import re

from . import org_roster
from . import org_chat, org_chat_sources, org_delivery, org_replies
from . import org_store as store
from .agent_store import digest, identifier
from .client_dialogue import MAIL_PAGE as _PAGE, _direct_cursor, _group_prefix, automatic_reply, mail_text as _text


_REPLY = {"event", "body", "source"}
_LOOKUP = {"lookup", "check"}
_RECALL = {"recall", "recall_check"}


def _group_check(data):
    return set(data) - {"mail_after","group_after"} == {"event","source","group_check"}


def concurrent(action, data):
    """Only a bounded current inbox read or a plain explicit read receipt."""
    if action == "poll":
        return _group_check(data) or set(data) in (set(), {"groups_after"}, {"mail_after"}, {"mail_after","groups_after"},
                             {"groups_after","group_after"}, {"mail_after","group_after"},
                             {"mail_after","groups_after","group_after"},
                             {"event","source"}, {"delivered", "checksum"},
                             {"receipt", "checksum"})
    return action == "deliver" and set(data) == _REPLY and data["body"] == ""


def _inbox_fence(db, actor, action, data):
    """Hold the same admitted event snapshot as replay, with pair ordering for ACK."""
    if not db.scoped or not concurrent(action, data):
        return
    audience=[actor]
    if action == "deliver":
        event = store.integer(data["event"], 1, 2**63-1, "a message")
        origin = db.execute("""SELECT member_id,peer_id,kind FROM org_events WHERE id=%s""",
                            (event,)).fetchone()
        # Only an actual incoming direct pair can contend with that pair's
        # unread backlog. This is a lock choice, never a grant: _question
        # below still rechecks the exact current source/audience. Group and
        # owner actions retain their existing event/authority boundaries.
        if origin and origin["kind"] == "handoff" and origin["peer_id"] == actor:
            audience.append(origin["member_id"])
            db.lock_scope("pair", *sorted(audience))
    db.lock_event_audience(*audience, shared=action!="deliver")


def _installed(db, name):
    return db.table_exists(name)


def _private_text(db, now, actor, messages):
    """A typed DM routed to a call also has a voice audience."""
    if _installed(db, "org_calls") and db.execute("""SELECT 1 FROM org_calls WHERE actor=%s
            AND status IN ('opening','live') AND expires>%s""", (actor, now)).fetchone():
        return []
    from . import org_arrival_media
    ids = [m["id"] for m in messages if m["sender"] == "owner" and m["kind"] == "message"]
    allowed = org_arrival_media._without_voice(db, set(ids))
    return [k for k in ids if k in allowed]


def _external_rows(db):
    from . import org_founder
    if org_founder.independent(db):
        return "SELECT id AS actor FROM org_members"
    if _installed(db, "org_arrivals"):
        return "SELECT member AS actor FROM org_arrivals WHERE sponsor='' AND member!=''"


def external(db, actors=None):
    """A departed independent seat must never fall back to hosted inference."""
    query = _external_rows(db)
    if not query:
        return set()
    if actors is not None:
        return {r[0] for r in db.execute(f"SELECT actor FROM ({query}) AS external_members WHERE actor=ANY(%s::text[])",
                                         (list(actors),))}
    return {r[0] for r in db.execute(query)}


def any_external(db):
    """An existence check also includes archived independent identities."""
    query = _external_rows(db)
    return bool(query and db.execute(query+" LIMIT 1").fetchone())


def _leave(db, now, applicant):
    if not applicant["sponsor"]:
        who = store.member(db, applicant["member"], active=False)
        if who["active"]:
            if db.execute("SELECT 1 FROM org_members WHERE active=1 AND parent_id=%s", (who["id"],)).fetchone():
                raise store.Conflict("Transfer the team and its reports before leaving Studio.")
            store.retire(db, now, who, "The independent member left Studio.", False)
    return {"state": "left"}


def _contact_roster(db, *, actor=None, ids=None):
    """Current signed directory facts, bounded by active members."""
    from . import org_arrivals, org_founder
    head=org_roster.coordinator(db)
    # All currently placed colleagues are discoverable. Restrict the
    # historical arrival/reader probes to active roster IDs, not the archive.
    source, where, args = org_roster.active_source(db,"m"), "", ()
    if ids is not None:
        # Include only the exact selected contacts, actor, coordinator and
        # their managers needed for the unchanged relationship projection.
        keys={actor,head,*ids}
        keys.update(parent for parent, in db.execute("""SELECT parent_id FROM org_members WHERE active=1
            AND id=ANY(%s::text[])""",(list(keys),)) if parent)
        source, where, args = ("org_members m"," AND m.id=ANY(%s::text[])",
                               (list(keys),))
    roster={r["id"]:dict(r) for r in db.execute(f"""SELECT m.id,m.name,m.role,m.rank,m.sector,m.parent_id
        FROM {source} WHERE m.active=1{where} ORDER BY m.ordinal""",args)}
    args=(list(roster),)
    readers={r[0] for r in db.execute("SELECT member_id FROM org_reading WHERE member_id=ANY(%s::text[])",args)}
    siblings=None
    if org_founder.independent(db):
        placements=dict(db.execute(f"""SELECT a.member,a.placed {org_arrivals.LATEST_MEMBERS}
            JOIN org_assembly b ON b.batch=a.batch AND b.state='active'
            WHERE a.state='placed' AND a.sponsor='' AND a.identity!=''""",args))
        siblings=set(placements)
        for key,at in placements.items():
            roster[key]["joined_at"]=at
    return roster,readers,siblings,head


def _contact_descriptor(row):
    return {k:row[k] for k in ("id","name","role","rank","sector","joined_at") if k in row}


def _contact_view(snapshot, actor):
    """Project the generic reporting, peer and lead relationship rules once."""
    roster,readers,siblings,head=snapshot
    who=roster.get(actor)
    if not who:
        return {}
    contacts={}
    parent=who["parent_id"]
    if parent in roster:
        contacts[parent]="manager"
    if who["rank"]!="staff":
        for key,row in roster.items():
            if row["parent_id"]==head and row["sector"]!="studio" and key not in (actor,parent):
                contacts[key]="sector lead"
        for key,row in roster.items():
            if row["parent_id"]==actor:
                contacts[key]="direct report"
    if parent:
        for key,row in roster.items():
            if key!=actor and siblings is not None and key in siblings and row["parent_id"]==parent and row["sector"]==who["sector"]:
                contacts.setdefault(key,"team peer")
    if actor!=head:
        contacts.setdefault(head,"coordinator")
    if siblings is not None:
        for key in roster:
            if key != actor and key in siblings:
                contacts.setdefault(key,"colleague")
    contacts={key:relation for key,relation in contacts.items() if key in roster and key not in readers
              and (siblings is None or key in siblings)}
    result={}
    for key,relation in contacts.items():
        row=roster[key]
        parent=row["parent_id"]
        item=_contact_descriptor(row)
        item["relation"]=("manager" if key==who["parent_id"] else "direct report" if parent==actor
                          else "coordinator" if key==head else relation)
        if parent and (parent==actor or parent in contacts):
            item["manager"]=parent
        result[key]=item
    return result


def _contacts(db, who, *, ids=None):
    return _contact_view(_contact_roster(db,actor=who["id"],ids=ids),who["id"])


def _eligible_contacts(contacts, grants, actor):
    """Describe only exact current eligible contacts with their seat pins."""
    items=[dict(c,seat=grants[key]) for key,c in sorted(contacts.items()) if key in grants]
    visible={item["id"] for item in items}|{actor}
    for item in items:
        if item.get("manager") not in visible:
            item.pop("manager",None)
    return items


def _contact_items(db, contacts, scope):
    from . import org_coord_events
    placed = org_coord_events.placements(db,contacts,scope,capture=True)
    return _eligible_contacts(contacts,{key:scope.seat(key).grant for key in placed},scope.actor),placed


def _current(db, now, event, *related):
    # A colleague may have asked on behalf of the owner. Check the exact
    # direction (and nested delegations) privately, not the raw quoted text.
    direction = org_replies.authority(db, event)
    if org_chat_sources.replaced(db, direction):
        return False
    ids = direction | {i for i in related if i}
    for key, sender, recipient in db.execute("""SELECT e.id,e.member_id,e.peer_id FROM org_events e
            WHERE e.id=ANY(%s::bigint[])""", (sorted(ids),)):
        if sender.startswith("human-"):
            from . import org_people_chat
            if not org_people_chat.current(db, sender, key):
                return False
        elif sender != "owner" and not db.execute(
                "SELECT 1 FROM org_members WHERE id=%s AND active=1", (sender,)).fetchone():
            return False
    return True


def _current_direct(db, now, rows):
    """Exact signed replay directions in one bounded read, not a new authority."""
    directions=org_replies.authorities(db,[r["id"] for r in rows])
    amended=org_chat_sources.replaced(db,{i for ids in directions.values() for i in ids})
    valid={r["id"]:directions[r["id"]]|({r["reply_to"]} if r["reply_to"] else set())
           for r in rows if not directions[r["id"]]&amended}
    ids={i for sources in valid.values() for i in sources}
    if not ids:
        return set()
    authors=list(db.execute("""SELECT e.id,e.member_id FROM org_events e
        WHERE e.id=ANY(%s::bigint[])""",(sorted(ids),)))
    members=sorted({sender for _,sender in authors if sender!="owner" and not sender.startswith("human-")})
    active={r[0] for r in db.execute("""SELECT id FROM org_members
        WHERE id=ANY(%s::text[]) AND active=1""",(members,))} if members else set()
    unsupported={key for key,sender in authors if sender!="owner"
                 and not sender.startswith("human-") and sender not in active}
    from . import org_people_chat
    unsupported.update(key for key,sender in authors if sender.startswith("human-")
                       and not org_people_chat.current(db,sender,key))
    return {event for event,sources in valid.items() if not sources&unsupported}


def _group(db, now, actor, event, answer=None, *, committed=False):
    """Access starts at this stay in the room, even on receipt replay."""
    group = db.execute("""SELECT g.id,g.revision,g.title,c.joined_after,e.reply_to,e.created_at,e.title AS subject,
        (SELECT name FROM org_members WHERE id=e.member_id) AS sender_name FROM org_chat_routes r
        JOIN org_chat_groups g ON g.id=r.room
        JOIN org_chat_members c ON c.group_id=g.id AND c.member_id=r.member
        JOIN org_events e ON e.id=r.event AND e.kind='group'
        JOIN org_chat_log l ON l.thread='group:'||g.id AND l.event_id=e.id
        WHERE r.event=%s AND r.member=%s AND r.answer IS NOT DISTINCT FROM %s AND c.joined_after<r.event
        AND e.work_id IS NULL AND e.id NOT IN (SELECT id FROM org_simulated_events)""",
        (event, actor, answer)).fetchone()
    # Pending questions check their branches together in org_replies.pending.
    # Receipt replays need the same check after the question has been answered.
    if answer and group and group["reply_to"] and not org_replies.visible_parent(
            db, now, group["id"], group["reply_to"], group["joined_after"],committed=committed):
        return None
    return group



def _card_audience(db,now,applicant,room,*,scope=None):
    from . import org_agent_chat as channels, org_peer_access
    if not _installed(db,"org_assembly"):
        return  # No current native formation/card placement grant.
    try:
        if scope is None:
            scope=org_peer_access.Scope(db,now,applicant["member"])
        elif (scope.db is not db or scope.now!=now or scope.actor!=applicant["member"]
                or scope.owner or not scope.enabled
                or (not getattr(scope,"grant",None) and (room is not None or not scope.narrow))):
            return
        current=channels._placed(db,applicant["member"],scope)
        if not current or current["id"]!=applicant["id"]:
            return
        if room is None:
            from . import org_interactive
            return org_interactive._pin(db,room,applicant,scope)
        if not channels.native(db,room) or not channels._stay(db,room,applicant["member"]):
            return
        view=channels._view(db,now,channels._room(db,now,room),applicant,scope)
        channels._open(view)
        return view["audience"]
    except (ValueError,PermissionError):
        return


def _question(db, now, who, applicant, ctl, event, data, *, media=None, source_only=False):
    msg = next(_incoming(db, now, who, applicant, ctl, event, media=media, source_only=source_only), None)
    if not msg or msg["source"] != data["source"]:
        raise store.Conflict("Check the current messages before replying.")
    return msg


def _receipt(db, now, applicant, data):
    """Exact own committed reply receipt; no ambient replay or quoted source."""
    from . import org_agent_history
    event = store.integer(data["receipt"], 1, 2**63-1, "a message")
    checksum = data["checksum"]
    if (not isinstance(checksum, str) or len(checksum) != 64
            or not _installed(db, "org_arrival_mail")):
        return {"event":0}
    actor = applicant["member"]
    try:
        placed = org_agent_history._placement(db, now, actor, communication=True)
    except store.Conflict:
        return {"event":0}
    # A private lookup intentionally prevents model replay. Require the actual
    # owner-visible question and reply in this seat's DM. Return only the
    # original actor's own authored event, never the inputs or linked evidence.
    row = db.execute("""SELECT r.id,r.created_at,r.kind,r.title,r.body,h.thread FROM org_arrival_mail m
        JOIN org_chat_answers a ON a.report=m.event AND a.message=%(event)s
        JOIN org_events q ON q.id=a.message JOIN org_events r ON r.id=a.report
        JOIN org_chat_log l ON l.event_id=q.id AND l.thread=%(thread)s AND l.inferred=0
        JOIN org_chat_log h ON h.event_id=r.id AND h.thread=l.thread AND h.inferred=0
        WHERE m.applicant=%(applicant)s AND m.operation=%(operation)s AND m.checksum=%(checksum)s
          AND q.member_id='owner' AND q.peer_id=%(actor)s AND q.kind='message'
          AND r.member_id=%(actor)s AND r.kind='progress' AND r.peer_id IS NULL AND r.reply_to=q.id
          AND r.work_id IS NULL AND length(r.body)>0
          AND q.id>%(placed_after)s AND r.id>%(placed_after)s AND q.created_at>0 AND r.created_at>0
          AND NOT EXISTS(SELECT 1 FROM org_simulated_events WHERE id IN (q.id,r.id))""",
        dict(event=event, actor=actor, thread="dm:"+actor, applicant=applicant["id"],
             operation="reply:"+str(event), checksum=checksum, placed_after=applicant["placed_after"])).fetchone()
    if not row:
        return _thread_receipt(db,now,applicant,event,checksum,placed)
    if not _current(db,now,event,row[0]):
        return {"event":0}
    key,at,kind,subject,body,thread=row
    name=store.member(db,actor)["name"]
    observation=dict(id=key,at=at,kind=kind,thread=thread,sender=actor,name=name,title=name,text=body,reply_to=event)
    if subject:
        observation.update(subject=subject,event_subject=subject)
    org_chat_sources.annotate(db,now,actor,[observation],committed=True)
    # A direct answer may also quote an earlier exchange. Its own receipt
    # must carry the same visible corrections as signed history, even when
    # the immediate question is unchanged. Never return the quoted text.
    if (_installed(db,"org_arrival_references") and db.execute(
            "SELECT 1 FROM org_arrival_references WHERE report=%s LIMIT 1",(key,)).fetchone()
            and (visible:=org_agent_history.own_post(db,now,applicant,key,kind))
            and (sources:=visible.get("superseded_sources"))):
        observation["superseded_sources"]=sources
    from . import org_interactive
    if body==org_interactive.BODY and org_interactive.available(db) and db.execute(
            "SELECT 1 FROM org_app_cards WHERE event=%s AND mode='interactive'",(key,)).fetchone():
        if display:=org_interactive.own_display(db,now,applicant,key,event):
            observation.update(display)
        else:
            return {"event":key}  # Exact acknowledgement, never stale card data.
    from . import org_files
    org_files.describe(db,[observation])
    return dict(event=key,observation=observation)



def _thread_receipt(db,now,applicant,event,checksum,placed):
    from . import org_agent_history as history, org_interactive
    actor=applicant["member"]
    row=db.execute("""SELECT m.event,h.thread,e.kind FROM org_arrival_mail m
        JOIN org_events e ON e.id=m.event AND e.member_id=%s AND e.kind IN ('group','handoff')
        JOIN org_events q ON q.id=e.reply_to
        JOIN org_chat_log h ON h.event_id=e.id AND h.inferred=0
        WHERE m.applicant=%s AND m.operation=%s AND m.checksum=%s AND e.reply_to=%s
        AND e.id>%s AND q.id>%s AND e.created_at>0 AND e.work_id IS NULL AND length(e.body)>0
        AND NOT EXISTS(SELECT 1 FROM org_simulated_events WHERE id=e.id)
        AND (e.kind='group' AND EXISTS(SELECT 1 FROM org_chat_answers a WHERE a.report=e.id AND a.message=q.id)
             OR e.kind='handoff' AND q.kind='handoff' AND q.peer_id=e.member_id AND e.peer_id=q.member_id)""",
        (actor,applicant["id"],"reply:"+str(event),checksum,event,applicant["placed_after"],applicant["placed_after"])).fetchone()
    if not row or not _current(db,now,event,row[0]):
        return {"event":0}
    key,thread,kind=row
    if kind=="handoff":
        item=history.own_post(db,now,applicant,key,kind)
        return dict(event=key,observation=item) if item and item.get("reply_to")==event else {"event":0}
    group=_group(db,now,actor,event,key,committed=True)
    if not group or thread!="group:"+str(group["id"]):
        return {"event":0}
    params=dict(placed=placed,placed_after=applicant["placed_after"],now=now,search=False,actor=actor,direct="dm:"+actor,
                thread=thread,direction="both",author="",before=2**63-1,
                exclude=0,after=0,wire=True,replay=True,ids=store.compact([key]))
    observation=next(history._items(db,now,params,history._names(db,actor=actor,ids=[key]),()),None)
    if not observation or observation.get("reply_to")!=event or observation["sender"]!=actor:
        return {"event":0}
    if org_interactive.available(db) and db.execute(
            "SELECT 1 FROM org_app_cards WHERE event=%s AND mode='interactive'",(key,)).fetchone():
        try:
            card_row,card=org_interactive.current(db,now,actor,key,committed=True)
            source=org_interactive._source(card_row)
            if (source["applicant"]!=applicant["id"] or source["body"]["actions"]
                    or card_row["thread"]!=thread):
                return {"event":0}
            observation["attachment"]=dict(type="interactive",event=key,revision=card["revision"])
            observation["card_content"]=org_interactive.display(source["body"])
        except (ValueError,PermissionError):
            return {"event":0}
    from . import org_files
    org_files.describe(db,[observation])
    return dict(event=key,observation=observation)


def _quote(db, now, applicant, group, event, participants):
    """A single explicit reply link to an exchange already handled by this seat."""
    parent = group["reply_to"]
    if not _installed(db, "org_arrival_mail") or not db.execute("""SELECT 1 FROM org_arrival_mail
            WHERE applicant=%s AND (operation=%s OR event=%s)""",
            (applicant["id"], "reply:"+str(parent), parent)).fetchone():
        return
    # A reply is visible to the entire room. A later join narrows the shared history.
    after = db.execute("SELECT max(joined_after) FROM org_chat_members WHERE group_id=%s",
                       (group["id"],)).fetchone()[0]
    if participants:
        joined = db.execute("SELECT max(joined_after) FROM org_people_channels WHERE group_id=%s",
                            (group["id"],)).fetchone()[0]
        after = max(after, joined or 0)
    if after >= parent or not org_replies.visible_parent(db, now, group["id"], parent, after):
        return
    from . import org_agent_history
    try:
        for message in org_agent_history.anchors(db, now, applicant["member"], event, [parent]):
            if message["thread"] == f"group:{group['id']}":
                return dict(sender=message["sender"], text=_text(message["text"], 1200))
    except (ValueError, store.Conflict):
        return


def _requested_reply(event, member):
    """A pending direct route permits one reply even when unsolicited posts must wait."""
    return f"""EXISTS(SELECT 1 FROM org_chat_routes r WHERE r.event={event}
        AND r.member={member} AND r.room IS NULL AND r.answer IS NULL)"""


def _full_pair(sender, recipient):
    """Both the signed offer and the final transaction count the same unread direction."""
    return f"""EXISTS(SELECT 1 FROM org_events waiting
        WHERE waiting.member_id={sender} AND waiting.peer_id={recipient} AND waiting.unread=1
        LIMIT 1 OFFSET 1)"""


def _page_stamp(db, now, actor, head, last, group):
    # Appending another owner request to a full private page leaves its
    # first twelve unchanged. Interrupt a lower-priority scan in that case.
    latest = None
    if last["kind"] != "message":
        latest = db.execute("""SELECT max(id) FROM org_events WHERE peer_id=%s AND member_id='owner'
            AND kind='message' AND unread=1 AND work_id IS NULL AND created_at<=%s""",
            (actor,now)).fetchone()[0]
    return digest([head,group or last["source"],latest])


def _incoming(db, now, who, applicant, ctl, event=None, *, groups_after=None, media=None, candidates=None,
              replay_after=None, replay_limit=0, scope=None, after=None, positions=None, source_only=False,
              group_position=None, group_through=None, check_groups=None):
    actor = who["id"]
    if scope is not None and (scope.owner or scope.db is not db or scope.actor!=actor or scope.now!=now
                              or replay_after is None and event is not None):
        raise ValueError("Check the current inbox scope.")
    # Explicit sharing follows the current seat, including changes to managers.
    # Missing collaboration state cannot supply an executable work epoch.
    from . import org_peer_access
    if ctl["explicit"]:
        # The current actor/lineage seat binds every message source. Expand
        # to a full executable scope only for an actual optional card offer.
        read_only=replay_after is not None or not ctl["enabled"]
        scope=scope or org_peer_access.Scope.current_actors(db,now,actor,read_only=read_only)
        epoch=scope.seat(actor).grant
    else:
        epoch=ctl["epoch"]
    # A resource/card offer requires a full executable scope, unlike an
    # ordinary inbox or replay. Construct it only for an actual offer.
    card_scope=scope if getattr(scope,"grant",None) else None
    def offered_card(room):
        nonlocal card_scope
        # The private owner card offer only binds this receiving seat. A
        # channel card still needs the complete exact room audience below.
        if room is None and scope is not None:
            return _card_audience(db,now,applicant,room,scope=scope)
        if scope is not None and card_scope is None:
            try:
                card_scope=org_peer_access.Scope(db,now,actor)
            except (ValueError,PermissionError):
                return None
        return _card_audience(db,now,applicant,room,scope=card_scope)
    extra = org_chat.replay_filter()
    if _installed(db, "org_portable_relay"):
        extra += " AND NOT EXISTS (SELECT 1 FROM org_portable_relay rly WHERE rly.event=e.id)"
    # Count only mail this transport can recheck. A retained attachment
    # marker must not crowd later text out of an inbox or replay page.
    if not media and _installed(db,"org_private_media"):
        extra += """ AND (e.member_id!='owner' OR NOT EXISTS(
            SELECT 1 FROM org_private_media p WHERE p.event=e.id))"""
    posted = "FALSE"
    if _installed(db, "org_arrival_mail"):
        posted = "EXISTS(SELECT 1 FROM org_arrival_mail m WHERE m.event=e.id AND starts_with(m.operation,'post:'))"
    extra += """ AND NOT EXISTS(SELECT 1 FROM org_chat_routes r
        WHERE r.event=e.id AND r.member=e.peer_id AND r.answer IS NOT NULL)"""
    requested = _requested_reply("e.id", "e.peer_id")
    # Signed replay orders committed events by ID. The timestamp is a
    # descriptive source label, not a reason to permanently skip an event.
    # Normal inbox reads retain their existing current-time bound.
    time_guard=" AND e.created_at<=%s" if replay_after is None else ""
    args = (actor, now) if replay_after is None else (actor,)
    # An exact reply/lookup already names its event. Keep a direct PK
    # predicate instead of scanning the recipient's unrelated unread mail.
    if event is not None:
        extra += " AND e.id=%s"
        args += (event,)
    limit = _PAGE
    if replay_after is not None:
        # Delivery replay preserves the normal current-message eligibility,
        # but does not require an answer before receiving a later message.
        limit = replay_limit
        extra += " AND e.id>%s"
        args += (max(replay_after,applicant["placed_after"]),)
    if candidates is not None:
        # A scoped reply needs only enough eligible messages to detect ambiguity.
        if replay_after is None:
            limit=2
        extra += " AND e.id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))"
        args += (store.compact(sorted(candidates)),)
    if after:
        lane, key = after
        if lane == "message":
            extra += " AND (e.kind='handoff' OR e.id>%s)"
            args += (key,)
        elif lane == "handoff":
            extra += " AND e.kind='handoff' AND e.id>%s"
            args += (key,)
        else:
            extra += " AND FALSE"
    full = "FALSE"
    if replay_after is None:
        full = f"""e.kind='handoff' AND e.reply_to IS NULL AND NOT ({requested} OR {posted})
                   AND {_full_pair("e.peer_id","e.member_id")}"""
    quiet=blocked="FALSE"
    if _installed(db,"org_contact_preferences"):
        peer_identity="(SELECT a.identity FROM org_arrivals a WHERE a.member=e.member_id ORDER BY a.id DESC LIMIT 1)"
        boundary=" OR e.id<=p.quiet_through"
        quiet=f"""EXISTS(SELECT 1 FROM org_contact_preferences p WHERE p.recipient=%s
            AND (p.mode!='normal'{boundary}) AND p.sender={peer_identity})"""
        preference_args=(applicant["identity"],)
        from . import org_founder
        if replay_after is None and org_founder.independent(db):
            # The sender's current inbox may no longer accept our reply.
            # Only move newly ineligible replies after other requests, not
            # ordinary FYIs or acknowledgements; expose no preference reason.
            wants=requested
            explicit=posted
            blocked=f"""e.kind='handoff' AND e.reply_to IS NULL AND
                ({wants} OR NOT({explicit})) AND {_mode_sql(peer_identity,'%s')}='blocked'"""
            preference_args+=(applicant["identity"],)
        args=(*preference_args,*args)
    statement = f"""SELECT e.id, e.member_id AS sender, e.title AS subject, e.body,
               e.created_at,e.kind, e.reply_to, l.thread,
               (SELECT name FROM org_members WHERE id=e.member_id) AS sender_name, {requested} AS requested, {posted} AS posted,
               {quiet} AS quiet, {blocked} AS blocked, {full} AS deferred
          FROM org_events e JOIN org_chat_log l ON l.event_id=e.id
          WHERE e.peer_id=%s AND e.unread=1{time_guard}
          AND e.work_id IS NULL AND l.inferred=0
          AND (e.kind='message' AND e.member_id='owner' OR e.kind='handoff' AND EXISTS(
            SELECT 1 FROM org_members m WHERE m.id=e.member_id AND m.active=1
            AND NOT EXISTS(SELECT 1 FROM org_reading WHERE member_id=m.id)))
          AND e.id NOT IN (SELECT id FROM org_simulated_events)
          AND e.id NOT IN (SELECT event_id FROM org_delivery)
          AND NOT EXISTS(SELECT 1 FROM org_chat_answers a WHERE a.message=e.id)
          AND NOT EXISTS(SELECT 1 FROM org_events a WHERE a.reply_to=e.id
              AND a.kind='handoff' AND a.member_id=e.peer_id AND a.peer_id=e.member_id)
          {extra} ORDER BY {"e.id" if replay_after is not None else "e.member_id!='owner',quiet,blocked,deferred,requested DESC,e.id"}"""
    direct = []
    full_events = set()
    private = False
    facts={}
    def observed(items):
        for item in items:
            yield dict(item,observation=facts[item["id"]])
    exact = event is not None or candidates is not None
    # Exact replies already have a bounded candidate set. Broad polling and
    # replay use the same ordered query, but fetch only the next visible-page
    # batch instead of buffering the whole unread backlog's message bodies.
    with (nullcontext(db.execute(statement, args)) if exact else db.stream(statement, args)) as cursor:
        current=None
        def current_batch(rows):
            return _current_direct(db,now,[r for r in rows
                if r["thread"]==("dm:"+actor if r["sender"]=="owner" else org_chat.pair(actor,r["sender"]))
                and r["sender"]!=actor])

        def batches():
            nonlocal current
            for batch in iter(lambda: cursor.fetchmany(limit or _PAGE), []):
                # Ordinary inbox uses the same exact source checks as signed
                # stamp replay, bounded to the already fetched page batch.
                if replay_after is None:
                    current=current_batch(batch)
                yield from batch

        rows = cursor if exact else batches()
        if replay_after is not None and candidates is not None and not media:
            rows=list(rows)
            current=current_batch(rows)
        for row in rows:
            item = dict(row)
            owner = row["sender"] == "owner"
            if item.pop("thread") != ("dm:"+actor if owner else org_chat.pair(actor, row["sender"])):
                continue
            if row["sender"] == actor:
                continue
            if not (_current(db, now, row["id"], row["reply_to"]) if current is None else row["id"] in current):
                continue
            try:
                _text(item["body"], 1200)
                _text(item["subject"], 125, optional=True)
            except ValueError:
                continue
            at=item.pop("created_at")
            sender=item["sender"]
            label=item.pop("sender_name") or sender
            labels={actor:who["name"],sender:label}
            facts[item["id"]]=dict(at=at,title=who["name"] if owner else " · ".join(labels[k] for k in sorted(labels)),
                                    name="Owner" if owner else label)
            if item["subject"]:
                facts[item["id"]]["event_subject"]=item["subject"]
            private |= owner
            # A signed FYI explicitly declines a reply. A hosted handoff without
            # a request route (e.g. onboarding) can still be answered by hand.
            needs_reply, signed,quiet = item.pop("requested"), item.pop("posted"),item.pop("quiet")
            blocked = item.pop("blocked")
            if item.pop("deferred"):
                full_events.add(row["id"])
            item["can_reply"] = owner or bool(not blocked and not row["reply_to"] and (needs_reply or not signed))
            if not owner and item["can_reply"] and (not needs_reply or quiet):
                item["manual_only"] = True
            direct.append(item)
            if len(direct) == limit:
                break
    if private:
        if media:
            media.bind(db, applicant, direct)
        else:
            # A text-only adapter cannot answer an attachment it cannot recheck.
            from . import org_arrival_media
            hidden = org_arrival_media._marked(db, [m["id"] for m in direct])
            direct = [m for m in direct if m["id"] not in hidden]
            private = any(m["sender"] == "owner" for m in direct)
    from . import org_files
    if not applicant["sponsor"]:
        org_files.describe(db,direct)
    # Replay consumes only message fields and decorates its combined page.
    # Reply-source digests and private inbox guidance belong to ordinary inbox.
    if replay_after is None:
        # Only the placed recipient's private owner requests carry work guidance.
        # Include it in the source check so a superseded reply cannot be delivered.
        from . import org_role_briefs, org_meet_chat
        brief = private and org_role_briefs.current(db, actor)
        org_chat_sources.annotate(db,now,actor,direct)
        card_questions=(_private_text(db,now,actor,direct) if not source_only and ctl["enabled"]
                        and not applicant["sponsor"] else ())
        # Reuse this inbox read's current scope; every card still checks its
        # exact placement and audience. No scope is retained for a later write.
        card_audience=offered_card(None) if card_questions else None
        for item in direct:
            item["recipient_rank"] = who["rank"]
            if not ctl["enabled"] and ctl["explicit"]:
                item["conversation_only"] = True
            if brief and item["sender"] == "owner":
                item["role_brief"] = brief
            if item["sender"]=="owner" and (destination:=org_meet_chat.destination(db,actor,item["id"],now)):
                item["reply_audience"] = dict(channel="Meet",reference=destination)
            item["source"] = digest([applicant["reference"], actor, epoch, item])
            # Temporary backpressure changes neither the required reply nor
            # its source. A previously completed answer remains recoverable.
            if item["id"] in full_events and item["can_reply"]:
                item["reply_deferred"] = True
            if (card_audience and item["id"] in card_questions and not item.get("reply_audience")
                    and not item.get("media")):
                item["reply_card"]=digest([item["source"],card_audience])

        quiet_events(db,applicant,direct)

    # As on a hosted turn, give private owner questions their own response.
    # A direct reply can cite one shared post. Never forward the thread
    # or the private request that may have prompted a colleague to ask.
    if check_groups is not None:
        # This is a direct poll. Check group order inside the same read, but
        # keep the groups out of its response. A full page must advance first.
        if not private:
            return
        yield from observed(direct)
        if sum(map(automatic_reply, direct)) == limit:
            return
        direct = []
        private = False
    elif groups_after is not None:
        if not private or groups_after != _direct_cursor(direct):
            return
        # Keep the owner request unread and all private mail out of this result.
        direct = []
        private = False
    reserved = sum(map(automatic_reply, direct))
    if replay_after is None and (private or reserved == limit):
        yield from observed(direct)
        return
    groups = []
    archive_pins, native_rooms, card_audiences = {}, {}, {}
    participants = _installed(db, "org_people_channels")
    if replay_after is not None:
        replay_after=max(replay_after,applicant["placed_after"])
        routes = org_replies.replay_routes(db, now, actor, replay_after, limit, candidates)
    else:
        routes = org_replies.inbox_routes(db, now, actor, limit, group_position, {event} if event else candidates, through=group_through)
    for route in routes:
        key = route["event"]
        if replay_after is not None and key<=max(replay_after,applicant["placed_after"]):
            continue
        if candidates is not None and key not in candidates:
            continue
        if (not route["room"] or route["answer"] or replay_after is None and route["asked_at"]>now
                or (event and key != event)):
            continue
        group = _group(db, now, actor, key)
        if not group or not _current(db, now, key):
            continue
        room=group["id"]
        if room not in native_rooms:
            from . import org_agent_chat, org_groups
            native_rooms[room]=(org_groups.native_archive(db,room)
                                if org_agent_chat.native(db,room) else None)
        native=native_rooms[room]
        if native is not None:
            if native["archived"]:
                continue
            archive_pins[key]=native["archive_serial"]
            if not source_only and replay_after is None and ctl["enabled"] and not applicant["sponsor"]:
                if room not in card_audiences:
                    card_audiences[room]=offered_card(room)

        try:
            body = _text(route["body"], 1200)
        except ValueError:
            continue
        item = dict(id=key, sender=route["sender"], kind="group", group_id=group["id"],
                    revision=group["revision"], subject=f"Group #{group['id']}", body=body, can_reply=True)
        facts[key]=dict(at=group["created_at"],title=group["title"])
        if group["subject"] and group["subject"]!=group["title"]:
            facts[key]["event_subject"]=group["subject"]
        if group["sender_name"]:
            facts[key]["name"]=group["sender_name"]
        elif item["sender"]=="owner":
            facts[key]["name"]="Owner"
        if card_offer:=card_audiences.get(room):
            item["reply_card"]=card_offer
        if group["reply_to"]:
            item["reply_to"] = group["reply_to"]
            if quoted := _quote(db, now, applicant, group, key, participants):
                item["quote"] = quoted
        # This is the seat's public identity, never a private appointment brief.
        item["as_member"] = {k: who[k] for k in ("name", "role")}
        if route["question"] is None:
            item["can_acknowledge"] = True
        if participants and db.execute("SELECT 1 FROM org_people_channels WHERE group_id=%s LIMIT 1",
                                       (group["id"],)).fetchone():
            item["human_participants"] = True
        if route["sender"].startswith("human-"):
            from . import org_people_chat
            item["subject"] = org_people_chat.subject(db, route["sender"])
        groups.append(item)
        if positions is not None:
            positions[key] = "priority" if route["priority"] else "group"
        if len(groups) + (reserved if replay_after is None else 0) == limit:
            break
    if media and groups:
        media.bind_channel(db, now, applicant, groups)
    if not applicant["sponsor"]:
        org_files.describe(db,groups)
    if replay_after is not None:
        yield from observed(sorted(direct+groups,key=lambda item:item["id"])[:limit])
        return
    org_chat_sources.annotate(db,now,actor,groups)
    for item in groups:
        if not ctl["enabled"] and ctl["explicit"]:
            item["conversation_only"] = True
        card_audience=item.pop("reply_card",None)
        pin=[applicant["reference"], actor, epoch, item]
        # Archive/restore of a native channel must not resurrect a prior
        # actionable draft, even if the membership and message are unchanged.
        if item["id"] in archive_pins:
            pin.append(["channel-archive",archive_pins[item["id"]]])
        item["source"] = digest(pin)
        if card_audience:
            item["reply_card"]=digest([item["source"],card_audience])

    # Reserve room for addressed questions before limiting the private
    # backlog. Keep the usual direct-then-group order for manual polling.
    if check_groups is not None:
        check_groups.extend(groups)
        return
    yield from observed(direct[:limit-len(groups)])
    yield from observed(groups)


def _pair_scope(db, now, actor, recipient):
    from . import org_coord_events, org_peer_access
    if actor==recipient:
        raise store.Conflict("Choose a current contact.")
    scope=org_peer_access.Scope.current_actors(db,now,actor,[recipient],read_only=True)
    placed=org_coord_events.placements(db,[actor,recipient],scope,capture=True)
    if len(placed)!=2 or any(not row["identity"] or scope._arrivals.get(key)!=(row["identity"],row["reference"],"placed")
                             for key,row in placed.items()):
        raise store.Conflict("Choose a current contact.")
    return scope,placed[actor],placed[recipient]


def _pair_placements(db,now,actor,recipient):
    return _pair_scope(db,now,actor,recipient)[1:]


def _mode_sql(recipient, sender):
    # Both callers supply fixed SQL expressions, never a peer's input.
    return f"coalesce((SELECT mode FROM org_contact_preferences WHERE recipient={recipient} AND sender={sender}),'normal')"


def _mode(db, recipient, sender):
    if _installed(db,"org_contact_preferences"):
        return db.execute(f"SELECT {_mode_sql('%s','%s')}",(recipient,sender)).fetchone()[0]
    return "normal"


def contact_quiet(db, recipient, sender, event):
    """Current private notification policy, including an earlier quiet backlog."""
    if not _installed(db,"org_contact_preferences"):
        return False
    from . import org_coord_events
    placed=org_coord_events.current_placements(db,[recipient,sender])
    if len(placed)!=2:
        return False
    mode,through=db.execute("SELECT mode,quiet_through FROM org_contact_preferences WHERE recipient=%s AND sender=%s",
                            (placed[recipient]["identity"],placed[sender]["identity"])).fetchone() or ("normal",0)
    return mode!="normal" or event<=through


def preferences(db, identity, placed):
    return {peer:mode for peer,(mode,_) in _preference_states(db,identity,placed).items() if mode!="normal"}


def _preference_states(db, identity, placed):
    if not _installed(db,"org_contact_preferences"):
        return {}
    peers={row["identity"]:key for key,row in placed.items()}
    through="quiet_through"
    return {peers[sender]:(mode,cutoff) for sender,mode,cutoff in db.execute(f"""SELECT sender,mode,{through}
        FROM org_contact_preferences WHERE recipient=%s AND sender=ANY(%s::text[])""",
        (identity,list(peers)))}


def quiet_events(db, applicant, items):
    """Recipient-only notification metadata; never part of message authority."""
    if not _installed(db,"org_contact_preferences"):
        return
    from . import org_coord_events
    peers={item["sender"] for item in items
           if item["kind"]=="handoff" and item["sender"] not in ("owner",applicant["member"])}
    if not peers:
        return
    placed=org_coord_events.current_placements(db,peers)
    states=_preference_states(db,applicant["identity"],placed)
    for item in items:
        if item["kind"]=="handoff" and (state:=states.get(item["sender"])):
            if state[0]!="normal" or item["id"]<=state[1]:
                item["quiet"]=True


def current_preference(db, now, applicant, result):
    """Original operation receipt is immutable; this is the current own setting."""
    if not isinstance(result,dict) or set(result)!={"member","preference"}:
        return
    try:
        own,target=_pair_placements(db,now,applicant["member"],result["member"])
    except (ValueError,PermissionError):
        return
    if own["id"]!=applicant["id"]:
        return
    mode,cutoff=_preference_states(db,own["identity"],{target["member"]:target}).get(target["member"],("normal",0))
    return dict(member=target["member"],mode=mode,through=cutoff)


def install(db):
    """Install current personal contact preferences and signed mail receipt pointers."""
    db.execute("""CREATE TABLE IF NOT EXISTS org_contact_preferences(
        recipient TEXT NOT NULL, sender TEXT NOT NULL, mode TEXT NOT NULL,
        quiet_through BIGINT NOT NULL DEFAULT 0,
        PRIMARY KEY(recipient,sender))""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_arrival_mail(
        applicant BIGINT REFERENCES org_arrivals(id), operation TEXT, checksum TEXT NOT NULL,
        event BIGINT NOT NULL REFERENCES org_events(id), PRIMARY KEY(applicant,operation))""")
    db.execute("CREATE INDEX IF NOT EXISTS org_arrival_mail_event ON org_arrival_mail(event)")



def replay_reply_checksums(db, applicant, items):
    """Supply an existing exact reply identity only to its own signed actor."""
    own={item["id"]:item for item in items if item.get("sender")==applicant["member"]
         and type(item.get("reply_to")) is int}
    if not own or not _installed(db,"org_arrival_mail"):
        return
    operations={f"reply:{item['reply_to']}" for item in own.values()}
    for operation,event,checksum in db.execute("""SELECT operation,event,checksum FROM org_arrival_mail
        WHERE applicant=%s AND operation IN (SELECT value FROM jsonb_array_elements_text(%s::jsonb))""",
        (applicant["id"],store.compact(sorted(operations)))):
        # A group post or handoff may have the same parent and text without
        # being this exact committed automatic reply.
        if event in own and operation==f"reply:{own[event]['reply_to']}":
            own[event]["reply_checksum"]=checksum


def preference(db, applicant, target, mode):
    if mode not in ("normal","muted","blocked"):
        raise ValueError("Choose normal, muted or blocked direct messages.")
    key=(applicant["identity"],target["identity"])
    old=db.execute("SELECT mode,quiet_through FROM org_contact_preferences WHERE recipient=%s AND sender=%s",key).fetchone()
    if mode!="normal" or old:
        # Do not manufacture a new wake when unmuting offline. This boundary
        # only covers the recipient's own pair, not global event positions.
        cutoff=old["quiet_through"] if old else 0
        if mode!="normal" or old["mode"]!="normal":
            cutoff=max(cutoff,db.execute("""SELECT coalesce(max(e.id),0) FROM org_chat_log l
                JOIN org_events e ON e.id=l.event_id WHERE l.thread=%s AND e.member_id=%s AND e.peer_id=%s
                AND e.id>%s AND l.inferred=0 AND e.work_id IS NULL
                AND e.id NOT IN (SELECT id FROM org_simulated_events)""",
                (org_chat.pair(applicant["member"],target["member"]),target["member"],applicant["member"],applicant["placed_after"])).fetchone()[0])
        db.execute("""INSERT INTO org_contact_preferences(recipient,sender,mode,quiet_through) VALUES(%s,%s,%s,%s)
            ON CONFLICT(recipient,sender) DO UPDATE SET mode=excluded.mode,quiet_through=excluded.quiet_through""",
            (*key,mode,cutoff))
    return dict(member=target["member"],preference=mode)


def _handoff(db, now, actor, recipient, subject, body, reply=None, *, return_admission=False, scoped_pair=False, pair_admission=None):
    # A current, source-bound requested reply has its own exact request
    # lifecycle and operation receipt. Keep unsolicited backlog backpressure,
    # but never let it prevent answering the recipient's pending question.
    requested = (reply is not None and db.execute(
        "SELECT " + _requested_reply("%s", "%s"), (reply, actor)).fetchone()[0])
    if not requested and db.execute("SELECT " + _full_pair("%s", "%s"), (actor, recipient)).fetchone()[0]:
        raise store.Conflict("Two messages are already waiting with this person.")
    # The signed operation and exact checksum, not message wording, identify
    # a retry. A deliberately new operation may repeat previously read text.
    from . import org_founder
    mode="normal"
    admission=None
    if pair_admission is not None or org_founder.independent(db):
        # A successful transaction-local pair proof has already established
        # the same independent contact membership. Only the fresh direct
        # signed path supplies it; other callers retain the original check.
        scope,sender,target=pair_admission or _pair_scope(db,now,actor,recipient)
        mode=_mode(db,target["identity"],sender["identity"])
        if mode=="blocked":
            raise store.Conflict("This contact is unavailable for direct messages.")
        if return_admission and reply is None and db.scoped and db.in_transaction:
            admission=scope,sender,target
    pair_publication=(scoped_pair and admission is not None
                      and not sender["sponsor"] and not target["sponsor"])
    sent=store.event(db, now, actor, "handoff", subject, body, peer=recipient, notify=mode=="normal",
                     reply_to=reply, scoped_pair=pair_publication)
    if mode=="muted":
        # Delivery stays unread and manually replyable. The normal write
        # does not wake the recipient or schedule central inference.
        db.execute("UPDATE org_events SET unread=1 WHERE id=%s",(sent,))
    return (sent,admission) if return_admission else sent


def _deliver(db, now, actor, msg, body, *, mirror=False):
    source = msg["id"]
    if msg["can_reply"] != bool(body) and not (msg.get("manual_only") or msg.get("can_acknowledge")):
        raise ValueError("This request needs a reply. Use an empty body only for a read receipt.")
    sent = source
    if msg["kind"] == "group":
        if body:
            data = dict(group_id=msg["group_id"], revision=msg["revision"], body=body, reply_to=source)
            sent = org_chat.post(db, now, data, actor=actor, answer=True, subject="Group reply")["event_id"]
            db.execute("INSERT INTO org_chat_answers VALUES(%s,%s)", (sent, source))
            accepted = org_replies._answered(db, now, source, actor, sent)
        else:
            accepted = org_replies.acknowledge(db, source, actor)
        if not accepted:
            raise store.Conflict("That group request already has a reply.")
        # Never walk the reader's cursor over a post this mailbox didn't show.
        db.execute("""UPDATE org_chat_members SET seen=%s WHERE group_id=%s AND member_id=%s AND seen<%s
            AND NOT EXISTS(SELECT 1 FROM org_chat_log WHERE thread='group:'||org_chat_members.group_id
                AND event_id>org_chat_members.seen AND event_id<%s)""",
            (source, msg["group_id"], actor, source, source))
    elif body and msg["sender"] == "owner":
        sent = store.event(db, now, actor, "progress", "Independent reply", body, reply_to=source)
        org_chat.answer(db, actor, sent, [msg], mirror=mirror)
    elif body:
        sent = _handoff(db, now, actor, msg["sender"], "Independent reply", body, source)
        org_replies._answered(db, now, source, actor, sent)
    if msg["kind"] != "group":
        org_delivery.acknowledge(db, actor, msg, now)
    return sent


def handle(db, now, applicant, action, data, *, intent=None, vector=None, media=None, candidates=None,
           service=None, frontier_clock=None):
    """Recheck the seat and exact input in the same transaction as the reply."""
    if action == "appearance":
        from . import org_appearance, cloud_appearance
        if service is None:
            raise store.Conflict("Appearance storage is unavailable.")
        return org_appearance.exchange(db,now,applicant,data,cloud_appearance.Assets(service.pool))
    if action == "voice":
        from . import cloud_voice
        if service is None:
            raise store.Conflict("Voice tools are unavailable.")
        if set(data)=={"ticket","observer","sources"} and data["observer"] is True:
            from . import cloud_operator_live
            return cloud_operator_live.source_receipt(db,service,applicant,now,data)
        return cloud_voice.worker_tool(db,service,applicant,now,data,vector=vector)
    if action == "leave":
        return _leave(db, now, applicant)
    actor = applicant["member"]
    who = store.member(db, actor)
    if applicant["state"] != "placed" or who["reading_project"] is not None:
        raise store.Conflict("A current placement is required.")
    if action=="events":
        db.lock_event_audience(actor, shared=True)
        # Replay authorization and expiry use the actual current audience
        # frontier, not the request's earlier admission timestamp.
        if frontier_clock is not None and db.scoped:
            now=frontier_clock()
    from . import org_shared_work
    ctl = org_shared_work.access(db)
    # An explicitly placed independent actor may converse while shared work is
    # paused. No executable work, reference or resource grant is created.
    communication=ctl["enabled"] or (ctl["explicit"] and not applicant["sponsor"])
    if action=="files":
        if not communication:
            raise store.Conflict("Check current conversation access.")
        from . import org_files
        return org_files.exchange(db,now,applicant,data,media=media)
    scope=None
    # For the existing small full-directory response, contacts are independent
    # of unread messages. Project those exact current targets with the actor
    # once. Large responses still select sender labels from the actual inbox.
    small_directory=directory_partial=None
    if action=="poll" and candidates is None and (not data or set(data)=={"media_previews"}) and not applicant["sponsor"]:
        from . import org_founder
        if org_founder.independent(db):
            directory_partial=bool(db.execute("SELECT 1 FROM org_members WHERE active=1 LIMIT 1 OFFSET 32").fetchone())
            if not directory_partial:
                small_directory=_contacts(db,who)
    if communication and not ctl["enabled"]:
        from . import org_peer_access
        scope=(org_peer_access.Scope.current_actors(db,now,actor,small_directory or (),read_only=True)
               if action in ("events","poll") else org_peer_access.Scope(db,now,actor,read_only=True))
    if action == "events":
        from . import org_agent_history
        if applicant["sponsor"]:
            raise store.Conflict("Check this independent placement and shared work.")
        return org_agent_history.events(db, now, applicant, data, scope=scope)
    if action == "history":
        from . import org_arrival_context
        if not ctl["enabled"] or applicant["sponsor"]:
            raise store.Conflict("Check this independent placement and shared work.")
        return org_arrival_context.history(db, now, actor, data, intent=intent, vector=vector, clock=frontier_clock)
    _inbox_fence(db, actor, action, data)
    if action == "poll":
        if set(data) == {"delivered", "checksum"}:
            # Settle a lost automatic delivery without re-sending the body.
            # A private memory still requires the stricter owner receipt below.
            event = store.integer(data["delivered"], 1, 2**63-1, "a message")
            checksum = data["checksum"]
            if (not communication or not isinstance(checksum, str) or len(checksum) != 64
                    or not _installed(db,"org_arrival_mail")):
                return {"event": 0}
            ack = db.execute("""SELECT e.id,e.kind FROM org_arrival_mail m JOIN org_events e ON e.id=m.event
                WHERE m.applicant=%s AND m.operation=%s AND m.checksum=%s
                  AND ((e.member_id=%s AND e.id>%s) OR (e.kind='group' AND e.id=%s))""",
                (applicant["id"], "reply:"+str(event), checksum, actor, event, event)).fetchone()
            if (not ack or not _current(db, now, event, ack[0])
                    or ack[1]=="group" and not _group(db, now, actor, event, ack[0],committed=True)):
                return {"event": 0}
            # A group read closes its exact route with answer=event. The
            # reader authored no message and receives no new observation.
            if ack[0] == event:
                return {"event": event}
            if ack[1] in ("progress","group","handoff") and not applicant["sponsor"]:
                own=_receipt(db,now,applicant,dict(receipt=event,checksum=checksum))
                if own["event"]==ack[0]:
                    return own
            return {"event":ack[0]}
        if set(data) == {"receipt", "checksum"}:
            allowed = communication and not applicant["sponsor"]
            return _receipt(db, now, applicant, data) if allowed else {"event":0}
        if set(data) in ({"event", "source", "lookup"}, {"event", "source", "recall"},
                         {"event", "source", "preview"}, {"event", "source", "preview_check"}):
            from . import org_arrival_context
            media_read=bool(set(data)&{"preview","preview_check"})
            if not (communication if media_read else ctl["enabled"]):
                raise store.Conflict("Check current conversation and shared work access.")
            event = store.integer(data["event"], 1, 2**63-1, "a message")
            msg = _question(db, now, who, applicant, ctl, event, data, media=media,
                            source_only=True)
            if "preview_check" in data:
                # A separate owner DM can hide the group page. Confirm only
                # this exact pending source, without returning another file.
                if data["preview_check"] is not True or msg["kind"] != "group" or not msg.get("media"):
                    raise store.Conflict("Check the current channel preview.")
                return {"event": event, "source": msg["source"]}
            if "preview" in data:
                if not media:
                    raise store.Conflict("Previews are unavailable.")
                return media.read(msg, data["preview"])
            if "recall" in data:
                return org_arrival_context.recall(db, now, who, applicant, msg, data["recall"], media=media)
            return org_arrival_context.read(db, now, who, applicant, msg, data["lookup"],
                                            intent=intent, vector=vector)
        if set(data) == {"event","source"}:
            event = store.integer(data["event"], 1, 2**63-1, "a message")
            view = dict(enabled=bool(communication), messages=[], contacts=[])
            if communication:
                msg = next(_incoming(db,now,who,applicant,ctl,event,media=media), None)
                if msg and msg["source"] == data["source"]:
                    view["messages"].append(msg)
                    if (ctl["enabled"] and not applicant["sponsor"]
                            and (private := _private_text(db, now, actor, view["messages"]))):
                        view["private_text"] = private
            return view
        if set(data) in ({"media_previews"}, {"media_previews","mail_after"},
                         {"media_previews","mail_after","group_after"}):
            from . import org_arrival_media
            if type(data["media_previews"]) is not bool:
                raise ValueError("Choose whether this worker can receive previews.")
            if not applicant["sponsor"] and (media or not data["media_previews"]):
                org_arrival_media.advertise(db, applicant, data["media_previews"])
            data = {k:v for k,v in data.items() if k != "media_previews"}
        check_groups = None
        if _group_check(data):
            selected = store.integer(data["event"], 1, 2**63-1, "a message")
            original, prefix = data["source"], data["group_check"]
            if not all(isinstance(v, str) and re.fullmatch("[a-f0-9]{64}", v) for v in (original, prefix)):
                raise ValueError("Check the selected group post.")
            check_groups = []
            data = {k:v for k,v in data.items() if k in ("mail_after", "group_after")}
        cursor = data.get("groups_after")
        if (set(data)-{"groups_after", "mail_after", "group_after"} or check_groups is None and set(data)=={"group_after"} or
                "groups_after" in data and (not isinstance(cursor, str) or len(cursor) != 64)):
            raise ValueError("Check current messages before requesting group posts.")
        position = data.get("mail_after")
        for field in ("mail_after","group_after"):
            if field in data and (not isinstance(data[field],str)
                    or not re.fullmatch(r"(?:[1-9][0-9]{0,18}:){1,2}[a-f0-9]{64}", data[field])):
                raise ValueError("Check the current mail position.")
        inbox = ()
        head, after, resume = cursor, None, None
        if communication:
            if ctl["explicit"] and scope is None:
                from . import org_peer_access
                scope=org_peer_access.Scope.current_actors(db,now,actor,small_directory or ())
            # A saved position is only a scheduling hint. Re-open the current
            # head so a new owner request or a changed audience takes priority.
            def current(**options):
                return list(_incoming(db, now, who, applicant, ctl, media=media,
                                      candidates=candidates, scope=scope, **options))
            def group_cursor(anchor,lane,other=0):
                key = anchor["id"]
                # A mixed page can end in either lane. Remember only the last
                # visited position in each, even across a full priority page.
                priority, ordinary = (key,other) if lane=="priority" else (other,key)
                state = org_replies.inbox_checkpoint(db,now,actor,priority,ordinary)
                stamp = digest([anchor["source"],lane,priority,ordinary,state])
                mark = f"{key}:{other}" if other else str(key)
                return f"{mark}:{stamp}", (priority,ordinary)

            def locate(value):
                *keys, stamp = value.split(":")
                key, *other = [store.integer(int(k),1,2**63-1,"a message") for k in keys]
                positions = {}
                item = next(_incoming(db, now, who, applicant, ctl, key, media=media,
                                      positions=positions), None)
                if item and automatic_reply(item):
                    lane = positions.get(key,item["kind"])
                    if lane in ("priority","group"):
                        token, visited = group_cursor(item,lane,*other)
                        return lane,item,stamp,token,visited
                    if not other:
                        return lane,item,stamp,None,None
                return None,None,None,None,None

            hint = data.get("group_after")
            if position:
                initial = {}
                head = _direct_cursor(current(positions=initial))
                lane, anchor, stamp, group, visited = locate(position)
                if anchor and (not hint or not group or hint==group):
                    valid = stamp==_page_stamp(db,now,actor,head,anchor,group)
                    # A new priority post can displace an ordinary entry in
                    # the head. Recheck the original sources before resuming.
                    if not valid and visited and any(k>max(visited) and v=="priority" for k,v in initial.items()):
                        prior = _direct_cursor(current(group_through=max(visited)))
                        valid = stamp==_page_stamp(db,now,actor,prior,anchor,group)
                    if valid:
                        after = lane, anchor["id"]
                        resume = visited
            if not position or after:
                if hint and not resume:
                    _, _, _, group, visited = locate(hint)
                    if group==hint:
                        resume = visited
                lanes = {}
                if check_groups is None or not hint or resume:
                    inbox = current(groups_after=cursor, after=after, group_position=resume, positions=lanes,
                                    check_groups=check_groups)
        contacts=[]
        partial=False
        if cursor is None and candidates is None and not (after and after[0] in ("priority","group")):
            from . import org_founder, org_peer_access
            independent=not applicant["sponsor"] and org_founder.independent(db)
            # A large organization must not make ordinary inbox transport
            # exceed the signed response bound. Keep exact sender/lead labels
            # and expose explicit paged contacts rather than auto-fetching the
            # complete directory. Small responses retain the original shape.
            partial=(directory_partial if directory_partial is not None else bool(independent and db.execute("""SELECT 1 FROM org_members
                WHERE active=1 LIMIT 1 OFFSET 32""").fetchone()))
            related=None
            if partial:
                related={m["sender"] for m in inbox}
                related.add(org_roster.coordinator(db))
                if who["parent_id"]:
                    related.add(who["parent_id"])
                related.discard(actor)
                related.discard("owner")
            directory=small_directory if small_directory is not None else _contacts(db,who,ids=related)
            if directory and independent:
                directory_scope=(scope if scope is not None and directory.keys()<=scope._members.keys()
                                 else org_peer_access.Scope.current_actors(db,now,actor,directory,read_only=True))
                items,_=_contact_items(db,directory,directory_scope)
                eligible={item["id"]:{k:v for k,v in item.items() if k!="seat"} for item in items}
                contacts=[eligible[key] for key in directory
                          if key in eligible and (related is None or key in related)]
            else:
                contacts=list(directory.values())
        names={item["id"]:item["name"] for item in contacts}
        people={item["sender"] for item in inbox if item["sender"].startswith("human-")}
        if people:
            from . import org_people
            names.update(org_people.names(db,people))
        for item in inbox:
            if item["sender"] in names:
                item["observation"]["name"]=names[item["sender"]]
        view = dict(enabled=bool(communication), messages=list(inbox), contacts=contacts)
        eligible = [m for m in inbox if automatic_reply(m)]
        if check_groups is not None:
            view["group_current"] = any(m["id"] == selected and m["source"] == original
                                        and _group_prefix(check_groups, m) == prefix for m in check_groups)
        if len(eligible) == _PAGE:
            last = eligible[-1]
            mark = str(last["id"])
            if last["kind"]=="group":
                lane = lanes[last["id"]]
                priority,ordinary = resume or (0,0)
                for item in eligible:
                    if lanes.get(item["id"])=="priority":
                        priority = item["id"]
                other = ordinary if lane=="priority" else priority
                group,_ = group_cursor(last,lane,other)
                view["group_after"] = group
                mark = group.rsplit(":",1)[0]
            stamp = _page_stamp(db,now,actor,head or _direct_cursor(inbox),last,view.get("group_after"))
            view["mail_after"] = f"{mark}:{stamp}"
        if partial:
            view["contacts_partial"]=True
        if (ctl["enabled"] and view["messages"] and not applicant["sponsor"] and
                (private := _private_text(db, now, actor, view["messages"]))):
            view["private_text"] = private
        return view
    event = admission = pair_admission = prior = None
    if action == "post" and set(data)-{"supersedes","files"} == {"to", "subject", "body", "needs_reply", "operation"}:
        key = "post:" + identifier(data["operation"])
        recipient = identifier(data["to"])
        db.lock_scope("pair", *sorted((actor,recipient)))
        subject = _text(data["subject"], 125, optional=True) or "Team message"
        prior = db.execute("SELECT checksum,event FROM org_arrival_mail WHERE applicant=%s AND operation=%s",
                           (applicant["id"],key)).fetchone()
        from . import org_founder
        if prior is None and db.scoped and db.in_transaction and not applicant["sponsor"] and org_founder.independent(db):
            try:
                pair_admission=_pair_scope(db,now,actor,recipient)
            except (store.Conflict,ValueError):
                # Preserve the original contact/error and historical receipt
                # behavior when an exact current pair cannot be established.
                pass
        if (pair_admission is None and recipient not in _contacts(db, who, ids=[recipient])
                or type(data["needs_reply"]) is not bool):
            raise ValueError("Choose a current contact and whether to request a reply.")
    elif action == "deliver" and set(data)-{"supersedes","delivery","attachment","reply_card","files"} in (_REPLY, _REPLY | _LOOKUP, _REPLY | _RECALL,
                                               _REPLY | _LOOKUP | _RECALL, _REPLY | {"app_evidence"},
                                               _REPLY | _RECALL | {"app_evidence"}):
        event = store.integer(data["event"], 1, 2**63-1, "a message")
        key = "reply:" + str(event)
    else:
        raise ValueError("Choose a supported mail action.")
    card_fields={"attachment","reply_card"}
    if "files" in data and (applicant["sponsor"] or
            set(data)&(card_fields|{"supersedes","delivery","lookup","app_evidence"})):
        raise ValueError("Choose an ordinary shared message for the files.")
    if set(data)&card_fields:
        fields=set(data)-card_fields
        worklog = isinstance(data.get("lookup"),dict) and data["lookup"].get("action")=="worklog"
        allowed=(_REPLY,_REPLY|_RECALL,_REPLY|_LOOKUP,_REPLY|_LOOKUP|_RECALL) if worklog else (_REPLY,_REPLY|_RECALL)
        if not event or not card_fields<=data.keys() or fields not in allowed:
            raise ValueError("Choose a card and its exact offered reply audience.")
    if "supersedes" in data and set(data)&{"lookup","recall","app_evidence"}:
        raise ValueError("Use a plain conversation message to amend an earlier message.")
    body = _text(data["body"], 1200, optional=bool(event))
    if "files" in data and not body:
        raise ValueError("A shared attachment needs a message.")
    checksum = digest(data)
    if event:
        prior = db.execute("SELECT checksum,event FROM org_arrival_mail WHERE applicant=%s AND operation=%s",
                           (applicant["id"], key)).fetchone()
    if prior:
        sent = prior["event"]
        group = db.execute("SELECT 1 FROM org_events WHERE id=%s AND kind='group'", (sent,)).fetchone()
        if (prior["checksum"] != checksum or not _current(db, now, event or sent, sent)
                or group and not _group(db, now, actor, event, sent,committed=True)):
            raise store.Conflict("The original message changed or is unavailable.")
    else:
        if not communication or not ctl["enabled"] and set(data)&{"lookup","recall","app_evidence"}:
            raise store.Conflict("Check current conversation and shared work access.")
        if event:
            from . import org_arrival_context
            msg = _question(db, now, who, applicant, ctl, event, data, media=media)
            anchors = (org_arrival_context.check_recall(db, now, who, applicant, msg, data, body, media=media)
                       if "recall" in data else ())
            page = {}
            if "lookup" in data:
                view = org_arrival_context.read(db, now, who, applicant, msg, data["lookup"],
                                                vector=vector, checking=True)
                if data["check"] != view["check"]:
                    raise store.Conflict("Review the current evidence before answering privately.")
                page = view["page"]
            if "app_evidence" in data:
                from . import cloud_apps
                if not service:
                    raise store.Conflict("Review this private answer.")
                cloud_apps.check_delivery(service, db, now, applicant, msg, data["app_evidence"])
            mirror = "delivery" in data
            if mirror and (not body or data["delivery"]!=msg.get("reply_audience") or not msg.get("reply_audience")):
                raise store.Conflict("Choose the original current reply audience.")
            attachment=None
            if "attachment" in data:
                from . import org_interactive, org_peer_access
                # _question has already recomputed the exact signed offer
                # and its audience under this same workspace write lock.
                if (not msg.get("reply_card") or data["reply_card"]!=msg["reply_card"] or body!=org_interactive.BODY
                        or msg["kind"]!="group" and (msg["kind"]!="message" or msg["sender"]!="owner"
                            or msg.get("reply_audience") or msg.get("media"))):
                    raise store.Conflict("Check the current reply card audience.")
                if msg["kind"]=="group" and set(data)&(_RECALL|_LOOKUP):
                    raise store.Conflict("Choose a current channel card reply.")
                scope=org_peer_access.Scope(db,now,actor)
                attachment=(org_interactive.read_only if msg["kind"]=="group" else org_interactive.reply_attachment)(data["attachment"],actor,now)
            sent = _deliver(db, now, actor, msg, body, mirror=mirror)
            if attachment is not None:
                org_interactive.add(db,now,applicant,scope,msg.get("group_id"),
                                    dict(reply_to=event),sent,attachment)
            # Retire all temporary sources for this DM in the delivery
            # transaction, including a read whose response never arrived.
            # A lost delivery ACK uses the existing signed receipt.
            if msg["kind"] == "message":
                db.execute("DELETE FROM org_app_sources WHERE event=%s", (event,))
            if "app_evidence" in data:
                # Keep this mutable result out of ambient history. The owner's
                # original question remains a valid personal return address.
                org_arrival_context.isolate(db, who, msg, {"action": "apps"}, {"items": []}, sent,
                                            prior=anchors, now=now)
            elif "lookup" in data or anchors:
                org_arrival_context.isolate(db, who, msg, data.get("lookup", {}), page, sent, prior=anchors, now=now)
            if msg["kind"] == "message" and msg.get("media"):
                if "supersedes" in data:
                    raise ValueError("Use a plain conversation message to amend an earlier message.")
                from . import org_arrival_media, org_personal
                org_arrival_media.mark(db, sent)
                org_personal.isolate(db, sent, {})
        else:
            sent,admission = _handoff(db,now,actor,recipient,subject,body,return_admission=True,
                                      scoped_pair="supersedes" not in data,pair_admission=pair_admission)
            if data["needs_reply"]:
                org_replies._save(db, sent, recipient, None, None)
        if "files" in data:
            from . import org_files
            org_files.attach(db,now,applicant,data["files"],sent)
        if "supersedes" in data:
            if not body:
                raise ValueError("An amendment needs a replacement message.")
            org_chat_sources.add(db,now,actor,sent,data["supersedes"])
        db.execute("INSERT INTO org_arrival_mail VALUES(%s,%s,%s,%s)", (applicant["id"], key, checksum, sent))
    result={"state":"delivered" if body else "read","event":sent}
    if event and body and communication and not applicant["sponsor"]:
        own=_receipt(db,now,applicant,dict(receipt=event,checksum=checksum))
        if own["event"]==sent:
            result.update(own)
    elif action=="post" and communication and not applicant["sponsor"]:
        from . import org_agent_history
        if observation:=org_agent_history.own_post(db,now,applicant,sent,"handoff",admission=admission):
            result["observation"]=observation
    return result
