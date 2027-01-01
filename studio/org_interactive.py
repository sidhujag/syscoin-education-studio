"""A shared text/data card; a click delivers data, never runs an operation."""
import json

from . import org_agent_chat as channels, org_peer_access as seats, org_store as store
from .agent_chat import INTERACTIVE_BODY as BODY
from .agent_store import digest, encode
from .client_cards import descriptor, read_only, reply_attachment, display, _value

_MAX = 2**63-1
_CHANGED = "Check the current card, recipients and action."


def _pin(db, room, applicant, scope):
    actor=applicant["member"]
    current=channels._placed(db,actor,scope)
    # Private owner conversation has no group membership stay; its exact
    # current independent placement and grant bind the two-person audience.
    stay="owner:"+actor if room is None else channels._stay(db,room,actor)
    return digest([current["id"],stay,scope.seat(actor).grant]) if current and current["id"]==applicant["id"] and stay else ""


def available(db):
    return bool(db.execute("SELECT 1 FROM org_app_cards WHERE mode='interactive' LIMIT 1").fetchone())


def pointers(db,now,actor,items,*,committed=False):
    ids=[item["id"] for item in items if item.get("kind") in ("group","progress") and item.get("text")==BODY]
    if not ids or not available(db):
        return
    from . import org_app_chat
    rows=list(org_app_chat._rows(db,"c.mode='interactive' AND c.event = ANY(%s)",
                                (ids,)))
    view=org_app_chat._View(db,now,None,actor,rows,committed=committed)
    cards={row["event"]:card["revision"] for row in rows if (card:=view.card(row))}
    for item in items:
        if item["id"] in cards:
            item["attachment"]=dict(type="interactive",event=item["id"],revision=cards[item["id"]])


def _source(row):
    source=json.loads(row["source"])
    if digest(source)!=row["checksum"]:
        raise store.Conflict(_CHANGED)
    return source


def add(db, now, applicant, scope, room, post, event, body):
    """Write the attachment in the native chat post's existing transaction."""
    from . import org_app_chat as cards, org_discussions
    owner=applicant["member"]
    body=descriptor(body,owner,now)
    parent=post.get("reply_to")
    root=0
    if room is None:
        # Only an already committed independent reply to its own owner DM.
        # The owner alone may explicitly submit a bounded private response.
        if (not parent or not db.execute("""SELECT 1 FROM org_chat_answers a
                JOIN org_events q ON q.id=a.message AND q.member_id='owner' AND q.peer_id=%s AND q.kind='message'
                JOIN org_events r ON r.id=a.report AND r.member_id=%s AND r.kind='progress'
                WHERE a.message=%s AND a.report=%s AND r.reply_to=q.id""",(owner,owner,parent,event)).fetchone()):
            raise store.Conflict(_CHANGED)
        thread="owner:"+owner
        native="dm:"+owner
    else:
        if not channels.native(db,room):
            raise store.Conflict("Choose an agent-created channel.")
        thread=native="group:"+str(room)
        if parent:
            discussion=org_discussions.Discussions(db,thread)
            if parent not in discussion.resolve([parent]):
                raise store.Conflict(_CHANGED)
            root=discussion.roots[parent]
    pin=_pin(db,room,applicant,scope)
    if not pin or not cards.signed_visible(db,now,owner,native,[event]):
        raise store.Conflict("The receiver cannot read this message.")
    source=dict(body=body,applicant=applicant["id"],pin=pin)
    checksum=digest(source)
    db.execute("""INSERT INTO org_app_cards(event,actor,thread,root,parent,app,revision,source,checksum,mode,updated)
        VALUES(%s,%s,%s,%s,%s,'',%s,%s,%s,'interactive',%s)""",
        (event,owner,thread,root,parent,checksum,encode(source),checksum,now))



def _author_source(db,now,row,*,scope=None):
    source=_source(row)
    # Earlier releases could save an invitation in an attachment. Keep the
    # original record intact, but withhold its display and response authority
    # on every current or replayed read, not only when creating a new card.
    if "join1_" in encode(source["body"]):
        return
    actor=row["actor"]
    if scope is None:
        scope=seats.Scope(db,now,None,owner=True)
    elif scope.db is not db or scope.now!=now or not scope.owner and scope.actor!=actor:
        raise ValueError("Check the current card authority scope.")
    room=None if row["thread"]=="owner:"+actor else int(row["thread"][6:])
    author=channels._placed(db,actor,scope)
    if (not author or author["id"]!=source["applicant"] or _pin(db,room,author,scope)!=source["pin"]
            or room is None and (row["root"] or not row["parent"])):
        return
    return source,author,scope


def own_display(db,now,applicant,event,parent):
    """Existing exact authored DM receipt may survive isolated ambient history."""
    from . import org_app_chat as cards
    row=next(cards._rows(db,"c.event=%s AND c.mode='interactive' AND c.parent=%s",
                         (event,parent)),None)
    if not row or row["thread"]!="owner:"+applicant["member"] or row["actor"]!=applicant["member"]:
        return
    current=_author_source(db,now,row)
    if not current or current[1]["id"]!=applicant["id"]:
        return
    return dict(attachment=dict(type="interactive",event=event,revision=row["revision"]),
                card_content=display(current[0]["body"]))


def project(view, row, audience, *, scope=None):
    db,now,actor=view.db,view.now,view.actor
    current=_author_source(db,now,row,scope=scope)
    if not current:
        return
    source,author,scope=current
    body=source["body"]
    room=audience.room
    if audience.dm:
        # The portal already checked both exact owner-visible DM messages.
        # An isolated private answer is not ambient actor history; the author
        # can recover its own display through the exact signed reply receipt.
        if row["thread"]!="owner:"+row["actor"] or actor not in ("owner",row["actor"]):
            return
        sender="owner" if actor=="owner" else source["pin"]
        audience_pin=source["pin"]
        if body["actions"]:
            from . import org_arrival_mail
            if not org_arrival_mail._current(db,now,row["parent"],row["event"]):
                return
        can_respond=bool(body["actions"] and actor=="owner" and body["expires"]>now)
    else:
        from . import org_app_chat as cards
        # _author_source already proved this exact latest independent
        # placement against the current scope; reuse its original cutoff.
        if not cards.signed_visible(db,now,row["actor"],row["thread"],[row["event"]],author["placed"],committed=view.committed):
            return
        group=channels._room(db,now,room)
        view=channels._view(db,now,group,author,scope)
        if actor=="owner":
            sender="owner"
        elif actor.startswith("human-"):
            joined=channels._membership(db,room,actor,joined=True)
            sender=digest([actor,audience.after[actor],joined["revision"] if joined else 0])
        else:
            submitter=channels._placed(db,actor,scope)
            sender=_pin(db,room,submitter,scope) if submitter else ""
            if not sender:
                return
        audience_pin=view["audience"]
        can_respond=bool(body["actions"] and sender and actor!=row["actor"] and not view["concluded"]
                         and body["expires"]>now)
    stamp=digest([row["event"],row["checksum"],audience_pin,actor,sender])
    card=dict(event=row["event"],app="",revision=row["revision"],mode="interactive",
                name=body["title"],summary=body["text"],data=body["data"],author=audience.names[row["actor"]],
                receiver=body["receiver"],destination=dict(thread=audience.thread,root=audience.root),
                audience=audience.label,updated=row["updated"],stamp=stamp,expires=body["expires"],
                actions=body["actions"] if can_respond else [],can_respond=can_respond)
    # The browser may have lost its receipt or reloaded. Only the actual
    # portal submitter sees that they already sent something; no values,
    # identities of other submitters, count or room-level aggregate.
    if actor=="owner" or actor.startswith("human-"):
        card["sent"]=bool(db.execute("""SELECT 1 FROM org_app_posts
            WHERE event=%s AND actor=%s LIMIT 1""",(row["event"],actor)).fetchone())
    return card


def current(db, now, actor, event, *, committed=False):
    from . import org_app_chat as cards
    event=store.integer(event,1,_MAX,"card")
    row=next(cards._rows(db,"c.event=%s AND c.mode='interactive'",(event,)),None)
    view=cards._View(db,now,None,actor,committed=committed)
    card=row and view.card(row)
    if not card:
        raise store.Conflict(_CHANGED)
    return row,card


def respond(db, now, actor, data):
    from . import org_coord_events
    row,card=current(db,now,actor,data["event"])
    if not card["can_respond"] or card["stamp"]!=data["stamp"]:
        raise store.Conflict(_CHANGED)
    choice=next((a for a in card["actions"] if a["id"]==data["button"]),None)
    values=data["values"]
    if not choice or not isinstance(values,dict):
        raise ValueError("Choose an available button and its inputs.")
    schema=choice["inputSchema"]; fields=schema["properties"]
    if not set(schema["required"])<=values.keys()<=fields.keys():
        raise ValueError("Check the form inputs.")
    for key,value in values.items():
        _value(fields[key],value)
    if len(encode(values).encode())>2000:
        raise ValueError("Choose a smaller answer.")
    source=_source(row)
    # The event contains only a deliberately submitted answer for one exact
    # recipient placement, never a room message or an actionable inbox row.
    pin=digest([source["pin"],row["checksum"]])
    if row["thread"].startswith("owner:"):
        # The immutable DM card event is its revision. No group is created.
        revision=row["event"]
    else:
        room=int(row["thread"][6:])
        revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
    org_coord_events.emit(db,now,actor,"card.response","card:"+str(row["event"]),
                          revision,dict(button=choice["id"],values=values),{source["applicant"]:pin})
    return dict(event=row["event"],submitted=True)


def portal(db,now,actor,data, *, on_change=None):
    if actor!="owner" and not actor.startswith("human-"):
        raise PermissionError("Use the signed channel response.")
    from . import org_app_chat as cards
    from .org_apps import fields,request_id
    fields(data,"event stamp button values request_id")
    request=request_id(data)
    checksum=digest(data)
    prior=db.execute("SELECT checksum,event FROM org_app_posts WHERE actor=%s AND request=%s",(actor,request)).fetchone()
    if prior:
        if prior["checksum"]!=checksum:
            raise store.Conflict(_CHANGED)
        return dict(event=prior["event"],submitted=True)
    result=respond(db,now,actor,data)
    db.execute("INSERT INTO org_app_posts(actor,request,checksum,event) VALUES(%s,%s,%s,%s)",
               (actor,request,checksum,result["event"]))
    if on_change is not None:
        on_change()
    return result


def event_visible(db,now,applicant,payload,pin,*,scope=None,committed=False):
    # A submitted response is a historic fact to its original recipient.
    # Neither sender departure nor archive/expiry unsends it. The receiver
    # still needs its original placement/stay and current source history.
    from . import org_app_chat as cards
    try:
        key=int(payload["object"][5:])
        row=next(cards._rows(db,"c.event=%s AND c.mode='interactive'",(key,)),None)
        if not row:
            return False
        source=_source(row)
        # A response submitted before validation was tightened may contain
        # an invitation. Do not return that historic fact or a callback from
        # an unsafe source. Later ordinary responses remain independently
        # visible; no cursor, grant or receipt is rewritten.
        if "join1_" in encode(source["body"]) or "join1_" in encode(payload["facts"]):
            return False
        actor=applicant["member"]
        dm=row["thread"]=="owner:"+actor
        room=None if dm else int(row["thread"][6:])
        # Both callbacks belong to this exact receiving author. Reuse the
        # enclosing current placement/grant; the group still checks exact
        # signed history below. Standalone callers keep the owner fallback.
        if scope is None:
            scope=seats.Scope(db,now,None,owner=True)
        elif scope.db is not db or scope.now!=now or not scope.owner and scope.actor!=actor:
            return False
        if not (source["applicant"]==applicant["id"] and row["actor"]==actor
                and _pin(db,room,applicant,scope)==source["pin"]
                and pin==digest([source["pin"],row["checksum"]])):
            return False
        if dm:
            # The owner-visible exact original reply is also the source of
            # a checked/isolated card; do not open any ambient DM history.
            return (payload["revision"]==key and bool(source["body"]["actions"])
                    and bool(cards._View(db,now,None,"owner",[row],committed=committed).card(row,interactive_scope=scope)))
        return cards.signed_visible(db,now,actor,row["thread"],[key],committed=committed)
    except (ValueError,PermissionError):
        return False
