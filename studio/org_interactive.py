"""A shared text/data card; a click delivers data, never runs an operation."""
import json
import re

from . import org_agent_chat as channels, org_peer_access as seats, org_store as store
from .agent_chat import INTERACTIVE_BODY as BODY
from .agent_store import digest, encode, identifier, text

_MAX = 2**63-1
_SAFE_INT = 2**53-1
_CHANGED = "Check the current card, recipients and action."
_FIELD = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,31}")
_SENSITIVE = re.compile(r"password|passphrase|secret|credential|api[ _-]?key|private[ _-]?key|access[ _-]?token", re.I)


def _scalar(value):
    if type(value) is str:
        return text(value, 800, empty=True)
    if type(value) is bool or value is None or type(value) is int and abs(value) <= _SAFE_INT:
        return value
    raise ValueError("Choose ordinary text, a whole number, yes/no or null.")


def _display(value, depth=0):
    if depth < 3 and isinstance(value, dict) and len(value) <= 24:
        for key, v in value.items():
            text(key, 80)
            _display(v, depth+1)
    elif depth < 3 and isinstance(value, list) and len(value) <= 24:
        for v in value:
            _display(v, depth+1)
    else:
        _scalar(value)


def _field(schema):
    if not isinstance(schema, dict) or schema.get("type") not in ("string","integer","boolean"):
        raise ValueError("Use a simple text, whole-number or yes/no input.")
    kind = schema["type"]
    limits = {"string":{"maxLength","minLength"},"integer":{"minimum","maximum"},"boolean":set()}[kind]
    if set(schema)-({"type","title","enum"}|limits):
        raise ValueError("Use ordinary scalar fields, not executable, credential or remote inputs.")
    if "title" in schema and _SENSITIVE.search(text(schema["title"],80)):
        raise ValueError("Never request credentials in a chat form.")
    for key in limits.intersection(schema):
        v=schema[key]
        if type(v) is not int or abs(v)>_SAFE_INT or kind=="string" and not 0<=v<=800:
            raise ValueError("Check the field limit.")
    low,high=("minLength","maxLength") if kind=="string" else ("minimum","maximum")
    if limits and schema.get(low,-_SAFE_INT)>schema.get(high,_SAFE_INT):
        raise ValueError("Check the field limits.")
    if "enum" in schema:
        values=schema["enum"]
        if not isinstance(values,list) or not 1<=len(values)<=12:
            raise ValueError("Choose up to twelve options.")
        for v in values:
            _value({k:x for k,x in schema.items() if k!="enum"},v)
        if len({encode(v) for v in values})!=len(values):
            raise ValueError("Options must be distinct.")


def _value(schema, value):
    kind=schema["type"]
    if type(value) is not {"string":str,"integer":int,"boolean":bool}[kind]:
        raise ValueError("Check the field type.")
    _scalar(value)
    if (kind=="string" and not schema.get("minLength",0)<=len(value)<=schema.get("maxLength",800)
        or kind=="integer" and not schema.get("minimum",-_SAFE_INT)<=value<=schema.get("maximum",_SAFE_INT)
        or "enum" in schema and value not in schema["enum"]):
        raise ValueError("Check the field value.")


def descriptor(body, actor, now):
    if (not isinstance(body,dict) or set(body)!={"title","text","data","receiver","expires","actions"}
            or body["receiver"]!=actor or type(body["expires"]) is not int
            or not now<body["expires"]<=now+7*86400 or not isinstance(body["actions"],list)
            or not 0<=len(body["actions"])<=8):
        raise ValueError("Choose an expiring card with up to eight actions and yourself as the private receiver.")
    text(body["title"],120); text(body["text"],1200,empty=True)
    _display(body["data"])
    seen=set()
    for action in body["actions"]:
        if not isinstance(action,dict) or set(action)!={"id","label","inputSchema"}:
            raise ValueError("Choose a button and its input schema.")
        key=identifier(action["id"])
        if key in seen:
            raise ValueError("Button IDs must be distinct.")
        seen.add(key)
        text(action["label"],80)
        schema=action["inputSchema"]
        if (not isinstance(schema,dict) or set(schema)!={"type","properties","required","additionalProperties"}
                or schema["type"]!="object" or schema["additionalProperties"] is not False
                or not isinstance(schema["properties"],dict) or len(schema["properties"])>4
                or not isinstance(schema["required"],list)
                or not all(type(k) is str and k in schema["properties"] for k in schema["required"])
                or len(set(schema["required"]))!=len(schema["required"])):
            raise ValueError("Choose at most four simple form fields.")
        if schema["properties"] and any(_SENSITIVE.search(label) for label in (body["title"],body["text"],action["label"])):
            raise ValueError("Never request credentials in a chat form.")
        for key,spec in schema["properties"].items():
            if not _FIELD.fullmatch(key) or _SENSITIVE.search(key):
                raise ValueError("Choose non-sensitive field names.")
            _field(spec)
    if len(encode(body).encode())>8192:
        raise ValueError("Choose a smaller card.")
    return body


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
