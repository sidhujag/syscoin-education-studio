"""Reference-local attention to existing observations, never a provider poll.

A private standing decision may see a bounded exact local source page and
choose which observations to retain/discard. An ordinary board decision sees
only the availability/count and can request a wholly separate private goal.
The event receipts, not generated text, authorize local dispositions.
"""
import json

from . import agent_store, client_expenses

SOURCES=("studio_chat","studio_callbacks","studio_calls","meet_calls","personal_mail")
_CALL_CHANNELS={"studio_calls":"Studio call","meet_calls":"Meet"}
OBJECTIVE="Consider your own pending local observations and decide what to retain. Leave others pending."
_MAX_ITEMS=20
_MAX_BYTES=8000


def sources(spec):
    """An explicit standing approval. Other runtimes retain their own policies."""
    allowed=spec.get("observation_sources",[])
    if (type(allowed) is not list or any(type(s) is not str or s not in SOURCES for s in allowed)
            or len(set(allowed))!=len(allowed)):
        raise ValueError("Choose approved local observation sources.")
    return allowed


def wake_enabled(spec):
    enabled=spec.get("observation_wake",False)
    if type(enabled) is not bool or enabled and not sources(spec):
        raise ValueError("Choose observation sources before enabling their independent wake.")
    return enabled


def _safe_prose(values):
    from . import client_dialogue as context
    from .agent_recall import _safe
    return all(isinstance(v,str) and context._safe(v) and not context.REFERENCE.search(v)
               and not context.reference_confidential(v) and _safe("observation",v) for v in values)


def _body(original,source="studio_chat"):

    from .agent_recall import _safe
    body={k:original.get(k) for k in ("id","kind","thread","sender","name","title","text")}
    # Channel metadata belongs to this existing communication source. Other
    # typed event sources need their own explicit local context contract.
    if original.get("kind")=="coordination":
        from .agent_messages import coordination
        event=coordination(original)
        if (event["type"].startswith("channel.") or event["type"]=="work.lease") and source=="studio_chat":
            body["coordination"]=event
        elif event["type"]=="card.response" and source=="studio_callbacks":
            # The signed envelope already bound this to the original author
            # placement. The fields are untrusted data, never an invocation.
            if not _safe_prose(v for v in event["facts"]["values"].values() if type(v) is str):
                return dict(id=original["id"],withheld=True)
            body["coordination"]=event
        else:
            return dict(id=original["id"],withheld=True)
    else:
        # Raw authenticated communication replay is not a model-context grant.
        # Keep the existing reference-safe prose policy when a worker chooses
        # to see a local page. A withheld marker still supports disposition.
        from . import client_dialogue as context
        prose=(body[k] for k in ("name","title","text"))
        if any(not isinstance(v,str) or not context._safe(v)
                or context.REFERENCE.search(v) or context.reference_confidential(v) for v in prose if v):
            return dict(id=original["id"],withheld=True)
    if (type(body["id"]) is not int or any(type(v) is not str for k,v in body.items() if k not in ("id","coordination"))
            or not _safe("observation",*(v for v in body.values() if isinstance(v,str)))
            or len(agent_store.encode(body).encode())>_MAX_BYTES-512):
        # Do not let unsafe or indivisible text pin the intake queue forever.
        # This exact receipt-bound marker is not a view of the original text.
        return dict(id=original["id"],withheld=True)
    return body


def scope(db):
    from . import agent_messages, agent_mailbox
    if placement:=agent_messages._scope(db):
        return placement
    try:
        policy=agent_mailbox._policy(db)
        identity=db.execute("SELECT identity FROM person").fetchone()[0]
        return ("local-mail",identity,policy["permission"])
    except ValueError:
        return None


def _active(db,agent,scope_key,source):
    from . import agent_messages, agent_mailbox
    if source=="personal_mail" and scope_key and scope_key[0]=="local-mail":
        try:
            agent_mailbox._current(db,agent)
            return tuple(scope_key)==scope(db)
        except ValueError:
            return False
    return agent_messages._active(db,agent,tuple(scope_key))


def _call_body(original):
    # A caption is local, source-scoped and attributed, not a verified fact.
    # Never turn timing metadata or unconfirmed output into authority.
    body={k:original[k] for k in ("id","channel","role","start","end","text")}
    if not _safe_prose([body["text"]]) or len(agent_store.encode(body).encode())>_MAX_BYTES-512:
        return dict(id=original["id"],withheld=True)
    return body


def _projection(original,source):
    if source=="personal_mail":
        # Private review of screened mail: do not show an email address, raw
        # links, provider IDs, hidden routing metadata or credential-like text.
        body=dict(id=original["id"],source="untrusted_mail",title=original["title"],text=original["text"])
        if original["redacted"] or not _safe_prose([body["title"],body["text"]]):
            return dict(id=original["id"],withheld=True)
        if original.get("origin") and _safe_prose([original["reply_purpose"]]):
            body["reply_allowed"]=True
            body["reply_purpose"]=original["reply_purpose"]
        return body
    return _call_body(original) if source in _CALL_CHANNELS else _body(original,source)


def _source_rows(db,agent,config,scope,source):
    from . import agent_messages as events
    if source=="personal_mail":
        from . import agent_mailbox
        yield from agent_mailbox.pending(db,agent)
    elif source in _CALL_CHANNELS:
        from . import agent_call_memory as calls
        yield from calls.pending(db,agent,_CALL_CHANNELS[source])
    elif events._has_observations(db):
        for row in db.execute("""SELECT event,payload FROM arrival_observations WHERE workspace=? AND reference=?
            AND member=? AND pending=1 AND payload IS NOT NULL ORDER BY event LIMIT 257""",scope):
            original=json.loads(row["payload"])
            card=original.get("coordination",{}).get("type")=="card.response"
            # A separate grant permits typed callback values. With the old
            # chat-only allowance card replies retain their withheld marker.
            if source=="studio_callbacks" and not card or (
                    source=="studio_chat" and card and "studio_callbacks" in sources(config)):
                continue
            yield row["event"],original


def _pages(db,agent,config,*,byte_limit=_MAX_BYTES):
    """Deterministic bounded pages; deferred rows stay available locally."""
    from . import agent_messages as events
    if not (scope_key:=scope(db)):
        return
    for source in sources(config):
        if not _active(db,agent,scope_key,source):
            continue
        items=[]
        def page():
            return dict(source=source,scope=list(scope_key),items=items)
        for key,original in _source_rows(db,agent,config,scope_key,source):
            body=_projection(original,source)
            item=dict(id=key,stamp=agent_store.digest(original),body_stamp=agent_store.digest(body),body=body)
            limit=min(_MAX_BYTES,byte_limit)
            if len(agent_store.encode([*items,item]).encode())>limit:
                if items:
                    yield page()
                    items=[]
                if len(agent_store.encode([item]).encode())>limit:
                    continue
            # An externally addressed reply can only see its own screened
            # source, never a page of different correspondents' messages.
            if source=="personal_mail" and body.get("reply_allowed") and items:
                yield page()
                items=[]
            items.append(item)
            if len(items)==_MAX_ITEMS or source=="personal_mail" and body.get("reply_allowed"):
                yield page()
                items=[]
        if items:
            yield page()

def offer(db,agent,config,*,byte_limit=_MAX_BYTES):
    """Resolve only the exact page chosen for this private attention goal."""
    wanted=config.get("attention_page")
    return next((page for page in _pages(db,agent,config,byte_limit=byte_limit)
                 if wanted==agent_store.digest(pin(page))),None)


def pin(page):
    """Keep the exact offered IDs/digests, not another local transcript."""
    return dict(page,items=[{k:item[k] for k in ("id","stamp","body_stamp")} for item in page["items"]])


def restore(db,agent,saved):
    if not current(db,agent,saved):
        raise ValueError("The original local observation scope changed.")
    items=[]
    for item in saved["items"]:
        row=_row(db,agent,saved,item["id"])
        if not row or row["payload"] is None:
            raise ValueError("The original local observation was discarded.")
        original=json.loads(row["payload"])
        if agent_store.digest(original)!=item["stamp"]:
            raise ValueError("The original local observation changed.")
        body=_projection(original,saved["source"])
        if agent_store.digest(body)!=item["body_stamp"]:
            raise ValueError("The original local observation projection changed.")
        items.append(dict(item,body=body))
    return dict(saved,items=items)

def current(db,agent,page,*,pending=False):
    from . import agent_messages as events
    if not page or page["source"] not in SOURCES or not _active(db,agent,page["scope"],page["source"]):
        return False
    if not pending:
        # A settled decision can consume only still-current rows, not undo
        # another consideration or resurrect an explicitly discarded copy.
        return True
    for item in page["items"]:
        row=_row(db,agent,page,item["id"])
        if not row or not _matches(row,item,page["source"]):
            return False
    return True


def _row(db,agent,page,event):
    if page["source"]=="personal_mail":
        from . import agent_mailbox
        return agent_mailbox.observation(db,agent,event)
    if page["source"] in _CALL_CHANNELS:
        from . import agent_call_memory as calls
        return calls.observation(db,agent,_CALL_CHANNELS[page["source"]],event)
    from . import agent_messages as events
    return db.execute("""SELECT payload,pending FROM arrival_observations WHERE workspace=? AND reference=?
        AND member=? AND event=?""",(*page["scope"],event)).fetchone() if events._has_observations(db) else None


def _matches(row,item,source):
    if not row["pending"] or row["payload"] is None:
        return False
    original=json.loads(row["payload"])
    return (agent_store.digest(original)==item["stamp"] and agent_store.digest(_projection(original,source))==item["body_stamp"])


def dispositions(ids,value):
    if (type(value) is not list or len(value)>len(ids) or any(
            type(v) is not dict or set(v)!={"id","retain"} or type(v["id"]) is not int
            or v["id"] not in ids or type(v["retain"]) is not bool for v in value)
            or len({v["id"] for v in value})!=len(value)):
        raise ValueError("Consider only distinct offered local observations.")
    return value


def apply(db,agent,page,value):
    """Commit disposition with the confirmed decision checkpoint; no wire call."""
    if not current(db,agent,page):
        raise ValueError("The original local observation scope changed.")
    offered={item["id"]:item for item in page["items"]}
    for entry in dispositions(offered,value):
        row=_row(db,agent,page,entry["id"])
        if row and _matches(row,offered[entry["id"]],page["source"]):
            if page["source"]=="personal_mail":
                from . import agent_mailbox
                agent_mailbox.consider(db,agent,entry["id"],entry["retain"])
                continue
            if page["source"] in _CALL_CHANNELS:
                from . import agent_call_memory as calls
                calls.consider(db,agent,_CALL_CHANNELS[page["source"]],entry["id"],entry["retain"])
                continue
            db.execute("UPDATE arrival_observations SET pending=0"+
                ("" if entry["retain"] else ",payload=NULL")+
                " WHERE workspace=? AND reference=? AND member=? AND event=?",
                (*page["scope"],entry["id"]))


def plan(db,agent,route,generation):
    """Only count/standing pin may enter the existing board choice."""
    from . import agent_iterative as loop, agent_messages as events
    saved=loop._standing(db)
    if not saved or saved["config"]=="null":
        return None
    base=json.loads(saved["config"])
    if not sources(base) or base["routes"].get(route)!=generation:
        return None
    active=loop._routes(db,agent.actor,base)
    if route not in active or base["route"] not in active:
        return None
    placement=scope(db)
    if not placement:
        return None
    # An unresolved allocation for this exact current standing placement
    # must settle first. Old retired seats do not block.
    scope_key=agent_store.encode(list(placement))
    prior="""SELECT 1 FROM agent_goal_loops l JOIN goals g ON g.id=l.goal
       WHERE json_extract(l.config,'$.local_attention')=1 AND json_extract(l.config,'$.standing')=?
       AND json_extract(l.config,'$.attention_scope')=? AND """
    keys=(saved["generation"],scope_key)
    if db.execute(prior+"g.state NOT IN ('completed','help','failed')",keys).fetchone():
        return None
    # A model may leave an entire page pending. Later observations still
    # deserve an optional decision, without repeatedly paying for that page.
    # Rotate the approved sources, so noisy chat cannot starve completed call
    # observations or callback facts. No new authority follows from the cursor.
    last=db.execute("""SELECT json_extract(l.config,'$.attention_source') FROM agent_goal_loops l
        JOIN goals g ON g.id=l.goal WHERE json_extract(l.config,'$.local_attention')=1
        AND json_extract(l.config,'$.standing')=? AND json_extract(l.config,'$.attention_scope')=?
        ORDER BY g.rowid DESC LIMIT 1""",keys).fetchone()
    ordered=sources(base)
    if last and last[0] in ordered:
        index=ordered.index(last[0])+1
        ordered=ordered[index:]+ordered[:index]
    # Scan only the bounded local backlog, never the server history here.
    for page in _pages(db,agent,dict(base,observation_sources=ordered)):
        fingerprint=agent_store.digest(pin(page))
        if db.execute(prior+"json_extract(l.config,'$.attention_page')=?",(*keys,fingerprint)).fetchone():
            continue
        return dict(generation=saved["generation"],route=route,scope=page["scope"],page=fingerprint,
                    source=page["source"],count=(len(page["items"]) if page["source"]=="personal_mail" else
                         max(len(page["items"]),events._pending(db,tuple(page["scope"])))))


def queue(db,agent,run,key):
    """Chosen local action in an existing decision's settlement transaction."""
    from . import agent_iterative as loop
    old=run.get("attention")
    fresh=plan(db,agent,run["route"],run["generation"]) if old else None
    if not fresh or any(old[k]!=fresh[k] for k in ("generation","scope","route","page")):
        return None
    if old.get("source",fresh["source"])!=fresh["source"]:
        return None
    base=json.loads(loop._standing(db)["config"])
    # Reuse the exact current route in the standing payer; attention needs one
    # model decision only, no other tools/public scope or new spending grant.
    spec=dict(route=run["route"],effort=run["effort"],steps=1,budget_micros=base["budget_micros"],
              observation_sources=base["observation_sources"])
    try:
        config=loop.resolve(db,agent.actor,client_expenses.objective_id(OBJECTIVE),spec)
    except ValueError:
        return None
    if not config or config.get("standing")!=old["generation"]:
        return None
    config.update(local_attention=True,attention_scope=old["scope"],attention_page=old["page"],
                  attention_source=fresh["source"])
    return loop.create_local_goal(db,agent,config,OBJECTIVE,"attention:"+agent_store.digest(key))



def enabled(db,*,shared=False):
    """Read-only check: a generic new-event wake is separately opted in."""
    from . import agent_iterative as loop
    saved=loop._standing(db)
    if not saved or saved["config"]=="null":
        return False
    config=json.loads(saved["config"])
    return wake_enabled(config) and (not shared or any(s in sources(config) for s in ("studio_chat","studio_callbacks")))


def wake(agent):
    """Schedule one local consideration, not an inference or Studio action.

    Only an explicitly approved standing event wake can allocate this goal.
    Exact source/page deduplication survives a worker restart. No board need
    change; a busy worker keeps its existing work before an idle allocation.
    """
    from . import agent_iterative as loop, agent_inference as ai, agent_local
    with agent.store(write=True) as db:
        saved=loop._standing(db)
        if not saved or saved["config"]=="null":
            return "idle"
        base=json.loads(saved["config"])
        if not wake_enabled(base):
            return "idle"
        route=base["route"]
        generation=base["routes"].get(route)
        # Do not permanently pin an allocation that already has no call or
        # money available. The exact final input and reservation are checked
        # again at dispatch; no speculative provider call is made here.
        option=ai.choose(db,agent.actor,route=route,effort=base["effort"],context="private",
                         now=agent_local.now(),for_decision=True,input_bound=1,output_limit=1)
        if not option["available"] or option["reserve_micros"]>base["budget_micros"]:
            return "idle"
        if not (pending:=plan(db,agent,route,generation)):
            return "idle"
        key="event-wake:"+agent_store.digest([agent.identity,pending["generation"],pending["scope"],pending["page"]])
        goal=queue(db,agent,dict(attention=pending,route=route,effort=base["effort"],generation=generation),key)
        return "ready" if goal else "idle"


def reflection_pin(db,goal,prompt):
    """The visible subset of the already selected private page, never withheld text."""
    from . import agent_iterative as loop
    row=loop.policy(db,goal)
    if not row or not json.loads(row["config"]).get("local_attention") or not row["offer"]:
        return None
    page=json.loads(row["offer"]).get("local_observations")
    visible={item["id"] for item in json.loads(prompt).get("local_observations",[]) if not item.get("withheld")}
    if not page or not visible or not visible<={i["id"] for i in page["items"]}:
        return None
    return dict(page,items=[i for i in page["items"] if i["id"] in visible])


def origins_current(db,pages,*,retained=False):
    """Validate source lineage using only the current encrypted local store."""
    from types import SimpleNamespace
    from . import agent_messages as events
    if not isinstance(pages,dict) or not 1<=len(pages)<=4:
        return False
    agent=SimpleNamespace(identity=db.execute("SELECT identity FROM person").fetchone()[0],path=None)
    try:
        for key,page in pages.items():
            if key!=agent_store.digest(page) or not page["items"] or not current(db,agent,page):
                return False
            for item in page["items"]:
                row=_row(db,agent,page,item["id"])
                if not row or row["payload"] is None or retained and row["pending"]:
                    return False
                original=json.loads(row["payload"])
                body=_projection(original,page["source"])
                if (body.get("withheld") or agent_store.digest(original)!=item["stamp"]
                        or agent_store.digest(body)!=item["body_stamp"]):
                    return False
        return True
    except (KeyError,TypeError,ValueError):
        return False
