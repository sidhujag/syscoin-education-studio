"""A shared text/data card; a click delivers data, never runs an operation."""
import json

from . import org_agent_chat as channels, org_peer_access as seats, org_store as store
from .agent_chat import INTERACTIVE_BODY as BODY
from .agent_store import digest, encode
from .client_cards import descriptor, read_only, display, _value

_MAX = 2**63-1
_CHANGED = "Check the current card, recipients and action."


def _pin(db, room, applicant, scope):
    actor=applicant["member"]
    current=channels._placed(db,actor,scope)
    stay=channels._stay(db,room,actor)
    return digest([current["id"],stay,scope.seat(actor).grant]) if current and current["id"]==applicant["id"] and stay else ""


def available(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_app_interactive' AND type='index'").fetchone() is not None


def pointers(db,now,actor,items):
    ids=[item["id"] for item in items if item.get("kind")=="group" and item.get("text")==BODY]
    if not ids or not available(db):
        return
    from . import org_app_chat
    rows=list(org_app_chat._rows(db,"c.mode='interactive' AND c.event IN (SELECT value FROM json_each(?))",
                                (store.compact(ids),)))
    view=org_app_chat._View(db,now,None,actor,rows)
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
    if not channels.native(db,room):
        raise store.Conflict("Choose an agent-created channel.")
    owner=applicant["member"]
    body=descriptor(body,owner,now)
    pin=_pin(db,room,applicant,scope)
    if not pin:
        raise store.Conflict(_CHANGED)
    thread="group:"+str(room)
    if not cards.signed_visible(db,now,owner,thread,[event]):
        raise store.Conflict("The receiver cannot read responses from this message.")
    parent=post.get("reply_to")
    root=0
    if parent:
        discussion=org_discussions.Discussions(db,thread)
        if parent not in discussion.resolve([parent]):
            raise store.Conflict(_CHANGED)
        root=discussion.roots[parent]
    source=dict(body=body,applicant=applicant["id"],pin=pin)
    checksum=digest(source)
    cards._install(db)
    db.execute("CREATE INDEX IF NOT EXISTS org_app_interactive ON org_app_cards(event) WHERE mode='interactive'")
    db.execute("""INSERT INTO org_app_cards(event,actor,thread,root,parent,app,revision,source,checksum,mode,updated)
        VALUES(?,?,?,?,?,'',?,?,?,'interactive',?)""",
        (event,owner,thread,root,parent,checksum,encode(source),checksum,now))


def project(view, row, audience):
    source=_source(row)
    body,db,now,actor=source["body"],view.db,view.now,view.actor
    scope=seats.Scope(db,now,None,owner=True)
    room=audience.room
    author=channels._placed(db,row["actor"],scope)
    from . import org_app_chat as cards
    if (not author or author["id"]!=source["applicant"] or _pin(db,room,author,scope)!=source["pin"]
            or not cards.signed_visible(db,now,row["actor"],row["thread"],[row["event"]])):
        return
    group=channels._room(db,now,room)
    current=channels._view(db,now,group,author,scope)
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
    stamp=digest([row["event"],row["checksum"],current["audience"],actor,sender])
    can_respond=bool(body["actions"] and sender and actor!=row["actor"] and not current["concluded"]
                     and body["expires"]>now)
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
            WHERE event=? AND actor=? LIMIT 1""",(row["event"],actor)).fetchone())
    return card


def current(db, now, actor, event):
    from . import org_app_chat as cards
    event=store.integer(event,1,_MAX,"card")
    row=next(cards._rows(db,"c.event=? AND c.mode='interactive'",(event,)),None)
    view=cards._View(db,now,None,actor)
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
    room=int(row["thread"][6:])
    revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=?",(room,)).fetchone()[0]
    org_coord_events.emit(db,now,actor,"card.response","card:"+str(row["event"]),
                          revision,dict(button=choice["id"],values=values),{source["applicant"]:pin})
    return dict(event=row["event"],submitted=True)


def portal(db,now,actor,data):
    if actor!="owner" and not actor.startswith("human-"):
        raise PermissionError("Use the signed channel response.")
    from . import org_app_chat as cards
    from .org_apps import fields,request_id
    fields(data,"event stamp button values request_id")
    request=request_id(data)
    cards._install(db)
    checksum=digest(data)
    prior=db.execute("SELECT checksum,event FROM org_app_posts WHERE actor=? AND request=?",(actor,request)).fetchone()
    if prior:
        if prior["checksum"]!=checksum:
            raise store.Conflict(_CHANGED)
        return dict(event=prior["event"],submitted=True)
    result=respond(db,now,actor,data)
    db.execute("INSERT INTO org_app_posts(actor,request,checksum,event) VALUES(?,?,?,?)",
               (actor,request,checksum,result["event"]))
    return result


def event_visible(db,now,applicant,payload,pin):
    # A submitted response is a historic fact to its original recipient.
    # Neither sender departure nor archive/expiry unsends it. The receiver
    # still needs its original placement/stay and current source history.
    from . import org_app_chat as cards
    try:
        key=int(payload["object"][5:])
        row=next(cards._rows(db,"c.event=? AND c.mode='interactive'",(key,)),None)
        if not row:
            return False
        source=_source(row)
        room=int(row["thread"][6:])
        actor=applicant["member"]
        scope=seats.Scope(db,now,None,owner=True)
        return (source["applicant"]==applicant["id"] and row["actor"]==actor
                and _pin(db,room,applicant,scope)==source["pin"]
                and pin==digest([source["pin"],row["checksum"]])
                and cards.signed_visible(db,now,actor,row["thread"],[key]))
    except (ValueError,PermissionError):
        return False
