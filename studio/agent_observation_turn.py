"""Reference-local attention to existing observations, never a provider poll.

A private standing decision may see a bounded exact local source page and
choose which observations to retain/discard. An ordinary board decision sees
only the availability/count and can request a wholly separate private goal.
The event receipts, not generated text, authorize local dispositions.
"""
import json

from . import agent_store, client_expenses

SOURCES=("studio_chat",)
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


def _body(original):
    from .agent_recall import _safe
    body={k:original.get(k) for k in ("id","kind","thread","sender","name","title","text")}
    # Channel metadata belongs to this existing communication source. Other
    # typed event sources need their own explicit local context contract.
    if original.get("kind")=="coordination":
        from .agent_messages import coordination
        event=coordination(original)
        if event["type"].startswith("channel."):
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
    from . import agent_messages
    return agent_messages._scope(db)


def _pages(db,agent,config,*,byte_limit=_MAX_BYTES):
    """Deterministic bounded pages; deferred rows stay available locally."""
    if "studio_chat" not in sources(config):
        return
    from . import agent_messages as events
    if not (scope:=events._scope(db)) or not events._active(db,agent,scope):
        return
    if not events._has_observations(db):
        return
    items=[]
    def page():
        return dict(source="studio_chat",scope=list(scope),items=items)
    for row in db.execute("""SELECT event,payload FROM arrival_observations WHERE workspace=? AND reference=?
        AND member=? AND pending=1 AND payload IS NOT NULL ORDER BY event LIMIT 257""",scope):
        original=json.loads(row["payload"])
        body=_body(original)
        # Exact whole evidence or an explicit withheld marker; no truncation.
        item=dict(id=row["event"],stamp=agent_store.digest(original),body_stamp=agent_store.digest(body),body=body)
        limit=min(_MAX_BYTES,byte_limit)
        if len(agent_store.encode([*items,item]).encode())>limit:
            if items:
                yield page()
                items=[]
            if len(agent_store.encode([item]).encode())>limit:
                continue
        items.append(item)
        if len(items)==_MAX_ITEMS:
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
        row=_row(db,saved,item["id"])
        if not row or row["payload"] is None:
            raise ValueError("The original local observation was discarded.")
        original=json.loads(row["payload"])
        if agent_store.digest(original)!=item["stamp"]:
            raise ValueError("The original local observation changed.")
        body=_body(original)
        if agent_store.digest(body)!=item["body_stamp"]:
            raise ValueError("The original local observation projection changed.")
        items.append(dict(item,body=body))
    return dict(saved,items=items)

def current(db,agent,page,*,pending=False):
    from . import agent_messages as events
    if not page or page["source"]!="studio_chat" or not events._active(db,agent,tuple(page["scope"])):
        return False
    if not pending:
        # A settled decision can consume only still-current rows, not undo
        # another consideration or resurrect an explicitly discarded copy.
        return True
    for item in page["items"]:
        row=_row(db,page,item["id"])
        if not row or not _matches(row,item):
            return False
    return True


def _row(db,page,event):
    from . import agent_messages as events
    return db.execute("""SELECT payload,pending FROM arrival_observations WHERE workspace=? AND reference=?
        AND member=? AND event=?""",(*page["scope"],event)).fetchone() if events._has_observations(db) else None


def _matches(row,item):
    if not row["pending"] or row["payload"] is None:
        return False
    original=json.loads(row["payload"])
    return (agent_store.digest(original)==item["stamp"] and agent_store.digest(_body(original))==item["body_stamp"])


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
        row=_row(db,page,entry["id"])
        if row and _matches(row,offered[entry["id"]]):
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
    placement=events._scope(db)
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
    # Scan only the bounded local backlog, never the server history here.
    for page in _pages(db,agent,base):
        fingerprint=agent_store.digest(pin(page))
        if db.execute(prior+"json_extract(l.config,'$.attention_page')=?",(*keys,fingerprint)).fetchone():
            continue
        return dict(generation=saved["generation"],route=route,scope=page["scope"],page=fingerprint,
                    count=events._pending(db,tuple(page["scope"])))


def queue(db,agent,run,key):
    """Chosen local action in an existing decision's settlement transaction."""
    from . import agent_iterative as loop
    old=run.get("attention")
    fresh=plan(db,agent,run["route"],run["generation"]) if old else None
    if not fresh or any(old[k]!=fresh[k] for k in ("generation","scope","route","page")):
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
    config.update(local_attention=True,attention_scope=old["scope"],attention_page=old["page"])
    return loop.create_local_goal(db,agent,config,OBJECTIVE,"attention:"+agent_store.digest(key))
