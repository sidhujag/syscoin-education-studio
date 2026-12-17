"""Read a member's task receipts locally and a managed parent's own activity.

The caller supplies an authorized Sessions SDK resource. Never interpret a path
as a URL or pass caller-provided options, headers or content to a transport.
"""
from hashlib import sha256
import json
import re
from typing import NamedTuple

from . import org_store as store


NAME="openai_request"
LIMIT=8
_ID=r"[a-zA-Z0-9_-]{1,180}"
_BASE="/v1/agents/sessions/$SESSION_ID"
_HELPER="/subagents/$SUBAGENT_ID"
_READS={
    "":"Current parent turn and available reads",
    "/subagents":"Direct helper IDs and status",
    _HELPER:"One direct helper",
}
for _prefix,_name in (("","Parent"),(_HELPER,"Helper")):
    _READS.update({
        _prefix+"/turns":_name+" turn IDs and status",
        _prefix+"/turns/<turn_id>":_name+" turn detail",
        _prefix+"/items":_name+" recent final and tool metadata",
        _prefix+"/turns/<turn_id>/items":_name+" final and tool metadata for one turn",
    })
_PATHS={route:re.compile(rf"/?(?:v1/)?agents/sessions/(?P<session>\$SESSION_ID|{_ID})"
        +route.replace("$SUBAGENT_ID",rf"(?P<helper>\$SUBAGENT_ID|{_ID})")
              .replace("<turn_id>",rf"(?P<turn>{_ID})")) for route in _READS}
_TURN_STATES=("queued","in_progress","waiting","completed","failed","cancelled")
_UNAVAILABLE={"error":"Helper read unconfirmed. No status or result can be inferred."}


def tasks(db,who,query,inputs,now):
    """Only Studio task IDs. No project-wide SDK list, text or provider identifiers."""
    from . import org_sessions
    if not (match:=re.fullmatch(r"@tasks(?::([1-9][0-9]{0,17}))?",query)):
        return {"error":"Use @tasks or @tasks:<task number>."}
    member=store.member(db,who["id"],active=False)
    if (not member["active"] or member["sector"]!=who["sector"] or not org_sessions.eligible(member)
            or not org_sessions.policy(db)):
        return {"tasks":[]}
    ident=int(match[1]) if match[1] else None
    rows=list(db.execute(f"""SELECT id,kind,state,created,cents,spent,helpers,helper_count,note,event_id,
        (state IN {org_sessions.OPEN} OR state='unresolved') AS pending
        FROM org_sessions WHERE actor=? AND sector=? AND (? IS NULL OR id=?) AND {org_sessions.visible_sql(db)}
        ORDER BY state IN {org_sessions.OPEN} DESC,updated DESC,id DESC LIMIT ?""",
        (member["id"],member["sector"],ident,ident,LIMIT)))
    held=inputs.filter(db,now,"event",[r["event_id"] for r in rows])
    hidden=inputs.filter(db,now,"note",[r["note"] for r in rows if r["event_id"] not in held])
    visible=[r for r in rows if r["event_id"] not in held and r["note"] not in hidden]
    inputs.sessions.extend((r["id"],r["state"]) for r in visible)
    # Managed lookups persist note references for subsequent worker and notebook checks.
    inputs.note_ids=tuple(sorted(set(inputs.note_ids)|{r["note"] for r in visible if r["note"]}))
    # A live poll can change provisional usage or timestamps during delivery.
    # Keep the same lookup stable and count only confirmed receipts.
    return {"tasks":[dict(id=r["id"],kind=r["kind"],status=r["state"],created_at=r["created"],
                          requested_cents=r["cents"],reported_cents=None if r["pending"] else r["spent"],
                          helper_limit=r["helpers"],helpers_used=None if r["pending"] else r["helper_count"])
                     for r in visible]}


def operations():
    """The same registered GET templates drive discovery and parsing."""
    return tuple(dict(method="GET",path=_BASE+route,summary=summary) for route,summary in _READS.items())


def _route(path):
    for route,pattern in _PATHS.items():
        if match:=pattern.fullmatch(path):
            return route,match.groupdict()
    raise ValueError("Choose a supported read within this session.")


def schema():
    return dict(type="function",name=NAME,
        description="GET /v1/agents/sessions/$SESSION_ID to discover reads for this task. "
                    "Append /subagents for helper IDs, /turns or /items for turn or tool metadata. "
                    "One page, eight reads per task. Use search_studio @tasks for your Studio task IDs.",
        parameters=dict(type="object",properties=dict(method=dict(type="string",enum=["GET"]),
                        path=dict(type="string")),required=["method","path"],additionalProperties=False))


class Request(NamedTuple):
    session: str
    parent: str
    path: str


def _id(value):
    if not isinstance(value,str) or not re.fullmatch(_ID,value):
        raise ValueError("Invalid helper identifier.")
    return store.clean(value,180)


def arguments(remote,helpers,args):
    agent=remote.agent
    group=getattr(agent,"multi_agent",None)
    cap=getattr(group,"max_concurrent_subagents",None)
    if (type(helpers) is not int or helpers<=0 or getattr(group,"enabled",False) is not True
            or type(cap) is not int or cap!=helpers
            or not any(t.type=="function" and getattr(t,"name",None)==NAME for t in agent.tools)
            or set(args)!={"method","path"} or args["method"]!="GET"
            or not isinstance(args["path"],str) or store.clean(args["path"],640)!=args["path"]
            or _route(args["path"])[1]["session"] not in ("$SESSION_ID",remote.id)):
        raise ValueError("Choose a supported helper read within this session.")
    return Request(_id(remote.id),_id(getattr(agent,"id",None)),args["path"])


def reserve(db,job,calls):
    """Charge the read quota once, before leaving the lock. A lost GET is never replayed."""
    db.execute("""CREATE TABLE IF NOT EXISTS org_session_reads(
        job INTEGER REFERENCES org_sessions(id),call_id TEXT,request TEXT NOT NULL,output TEXT NOT NULL,
        PRIMARY KEY(job,call_id)) WITHOUT ROWID""")
    old={r["call_id"]:r for r in db.execute("SELECT * FROM org_session_reads WHERE job=?",(job["id"],))}
    cached={}
    new=[]
    # Replaying an event requires the same whole, sorted call set, including mixed local tools.
    signature=sha256(store.compact([job["nonce"],job["actor"],calls]).encode()).hexdigest()
    for turn,call,query in calls:
        if not isinstance(query,Request):
            if call in old:
                return None
            continue
        if query.session!=job["session"]:
            return None
        if call in old:
            if old[call]["request"]!=signature:
                return None
            cached[call]=json.loads(old[call]["output"])
        elif db.execute("SELECT 1 FROM org_session_lookups WHERE job=? AND call_id=?",(job["id"],call)).fetchone():
            return None
        else:
            new.append((job["id"],call,signature,store.compact(_UNAVAILABLE)))
    if len(old)+len(new)>LIMIT:
        return None
    db.executemany("INSERT INTO org_session_reads VALUES(?,?,?,?)",new)
    return cached


def conflicts(db,job,calls):
    """A lost helper read cannot be retried as a local tool with the same call ID."""
    if not job["helpers"] or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='org_session_reads'").fetchone():
        return False
    used={r[0] for r in db.execute("SELECT call_id FROM org_session_reads WHERE job=?",(job["id"],))}
    return any(call in used for _,call,_ in calls)


def _state(item,states,*times):
    if item.status not in states:
        raise ValueError("Unexpected helper status.")
    result=dict(id=_id(item.id),status=item.status)
    for key in times:
        stamp=getattr(item,key,None)
        if stamp is not None:
            result[key]=store.integer(stamp,0,2**53-1,"timestamp")
    return result


def _page(page):
    if type(page.has_more) is not bool or not isinstance(page.data,list) or len(page.data)>LIMIT:
        raise ValueError("Unexpected helper page.")
    return page.data,page.has_more


def _items(page,session,helper,turns):
    """Allowlisted facts only. Tool arguments, stdout and all message bodies stay private."""
    rows,more=_page(page)
    states={t["id"]:t["status"] for t in turns["data"]}
    data=[]
    for item in rows:
        key=getattr(item,"turn_id",None)
        if (key not in states or getattr(item,"session_id",session)!=session
                or getattr(item,"subagent_id",helper)!=helper):
            continue
        status=getattr(item,"status",None)
        if item.type=="message":
            if (item.role=="assistant" and item.phase=="final_answer"
                    and status==states[key]=="completed"):
                data.append(dict(id=_id(item.id),turn_id=key,status=status))
        elif (item.type in ("function_call_output","command_execution","web_search_call")
              and status in ("in_progress","completed","failed","incomplete")):
            entry=dict(id=_id(item.id),type=item.type,turn_id=key,status=status)
            if item.type=="function_call_output":
                if helper:  # Only the parent can request a Studio function.
                    continue
                entry["call_id"]=_id(item.call_id)
            elif item.type=="command_execution" and status=="completed" and type(item.exit_code) is int:
                entry["exit_code"]=store.integer(item.exit_code,-2**31,2**31-1,"exit code")
            data.append(entry)
    return dict(data=data,has_more=more or turns["has_more"])


def fetch(api,calls,results,authorized):
    """One root turn and at most one page per collection. No SDK autopagination."""
    pending=[(turn,call,q) for turn,call,q in calls if isinstance(q,Request) and call not in results]
    if not pending:
        return results
    turn,_,req=pending[0]
    session=req.session
    if any(t!=turn or q.parent!=req.parent or q.session!=session for t,_,q in pending):
        return None

    def read(method,*args,**kwargs):
        if not authorized():
            raise PermissionError("The assignment changed.")
        return method(*args,timeout=4,**kwargs)

    def child(item):
        if item.session_id!=session or item.parent_agent_id!=req.parent:
            raise ValueError("Unexpected helper scope.")
        return _state(item,("active","closed"),"opened_at","closed_at")

    def activity(item,ident):
        if (item.session_id!=session or item.subagent_id!=ident
                or (ident is None and item.agent_id!=req.parent)):
            raise ValueError("Unexpected session turn.")
        return _state(item,_TURN_STATES,"created_at","started_at","completed_at")

    root=read(api.turns.retrieve,_id(turn),session_id=session)
    if (root.id!=turn or root.session_id!=session or root.subagent_id is not None
            or root.agent_id!=req.parent or root.status not in ("waiting","in_progress")):
        return None
    page=dict(order="desc",limit=LIMIT)
    routes=[(call,*_route(query.path)) for _,call,query in pending]
    children,ids,more=[],set(),False
    if any(route.startswith("/subagents") for _,route,_ in routes):
        rows,more=_page(read(api.subagents.list,session,**page))
        if any(r.session_id!=session for r in rows):
            return None
        children=[child(r) for r in rows if r.parent_agent_id==req.parent]
        ids={r["id"] for r in children}
    turns={}
    items={}
    for call,route,params in routes:
        ident=params.get("helper")
        key=params.get("turn")
        if ident=="$SUBAGENT_ID" and len(ids)==1 and not more:
            ident=children[0]["id"]
        if not route:
            # observe() already retrieved this session and matched the pending action.
            result=dict(current_turn=activity(root,None),operations=operations())
        elif route=="/subagents":
            result=dict(data=children,has_more=more)
        elif ident and ident not in ids:
            result={"error":"Choose an exact helper ID from this task's current subagents list."}
        elif route==_HELPER:
            result=child(read(api.subagents.retrieve,ident,session_id=session))
            if result["id"]!=ident:
                return None
        else:
            resource=api.subagents if ident else api
            scope=dict(session_id=session) if ident else {}
            target=dict(session_id=session)
            if ident:
                target["subagent_id"]=ident
            current=ident is None and key==turn
            if current:
                result=dict(data=[activity(root,None)],has_more=False)
            else:
                if ident not in turns:
                    rows,extra=_page(read(resource.turns.list,ident or session,**scope,**page))
                    if not ident:
                        # A mixed session history can also contain child turns.
                        # Read those only from a verified direct helper's history.
                        if any(r.session_id!=session for r in rows):
                            return None
                        rows=[r for r in rows if r.subagent_id is None]
                    turns[ident]=dict(data=[activity(row,ident) for row in rows],has_more=extra)
                result=turns[ident]
            if key and not any(t["id"]==key for t in result["data"]):
                result={"error":"Choose a turn from the current turns list."}
            elif route.endswith("/items"):
                if (ident,key) not in items:
                    if key:
                        result=dict(data=[t for t in result["data"] if t["id"]==key],has_more=False)
                        data=read(resource.turns.items.list,key,**target,**page)
                    else:
                        data=read(resource.items.list,ident or session,**scope,**page)
                    items[ident,key]=_items(data,session,ident,result)
                result=items[ident,key]
            elif key:
                item=root if current else read(resource.turns.retrieve,key,**target)
                result=activity(item,ident)
                if result["id"]!=key:
                    return None
        results[call]=result
    return results
