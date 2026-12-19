"""Resolve only the granted parent session's function calls, once per batch.

Inspect the current root using the Sessions SDK. A lost read cannot be repeated
as a different tool. A lost tool-result acknowledgement can resend only the
same saved events with the same provider idempotency key.
"""
import json

from . import agent_session_skills as skills, agent_store, client_agents, client_session_api as inspect
from .agent_store import digest, encode


def _calls(remote, settings, keys):
    actions = remote.required_actions or ()
    if not 1<=len(actions)<=skills.MAX_CALLS:
        raise ValueError()
    calls, seen, fields = [], set(), []
    names = {s["name"] for s in settings["skills"]}
    for action in actions:
        if (action.type!="function_call" or not isinstance(action.arguments,dict)
                or getattr(action,"status","completed")!="completed"
                or not all(isinstance(s,str) and client_agents._ID.fullmatch(s)
                           for s in (action.call_id,action.turn_id))
                or action.call_id in seen or getattr(action,"subagent_id",None) is not None
                or getattr(action,"namespace",None) is not None):
            raise ValueError()
        seen.add(action.call_id)
        caller = getattr(action,"caller",None)
        if action.name==inspect.NAME and settings["helpers"] and caller in (None,{"type":"direct"}):
            request = inspect.arguments(remote,settings["helpers"],action.arguments)
        elif action.name in names:
            request = action
        else:
            raise ValueError()
        calls.append((action.turn_id,action.call_id,request))
        fields.append((action.turn_id,action.call_id,action.name,action.arguments,caller))
    if len({t for t,_,_ in calls})!=1:
        raise ValueError()
    raw = encode(sorted(fields))
    if len(raw.encode())>65536 or any(k in raw for k in keys):
        raise ValueError()
    return sorted(calls),digest([remote.id,remote.agent.id,raw])


def separate_receipts(db):
    """Upgrade the first-used ledger in the caller's write transaction.

    Earlier workers used one name for two incompatible tables. A rename
    keeps both in-flight and terminal rows, including the original keys and
    WITHOUT ROWID constraint. Never guess or overwrite a conflicting ledger.
    """
    columns = tuple(r[1] for r in db.execute("PRAGMA table_info(agent_session_actions)"))
    if not columns:
        return True
    if columns==("operation","checksum","summary"):
        target = "agent_session_commands"
    elif columns==("request","call_id","stamp","kind","output","accepted"):
        target = "agent_session_callbacks"
    else:
        return False
    if db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (target,)).fetchone():
        return False
    db.execute(f"ALTER TABLE agent_session_actions RENAME TO {target}")
    return True


def _reserve(db, request, calls, stamp):
    db.execute("""CREATE TABLE IF NOT EXISTS agent_session_callbacks(
        request TEXT,call_id TEXT,stamp TEXT,kind TEXT,output TEXT,accepted INTEGER DEFAULT 0,
        PRIMARY KEY(request,call_id)) WITHOUT ROWID""")
    old = {row["call_id"]:row for row in db.execute(
        "SELECT * FROM agent_session_callbacks WHERE request=?", (request,))}
    used = [old[call] for _,call,_ in calls if call in old]
    if used:
        if (len(used)!=len(calls) or any(r["stamp"]!=stamp or r["output"] is None for r in used)
                or len({r["accepted"] for r in used})!=1):
            raise ValueError()
        return {r["call_id"]:r["output"] for r in used},bool(used[0]["accepted"])
    add = [(request,call,stamp,"read" if isinstance(q,inspect.Request) else "skill") for _,call,q in calls]
    for kind,limit in (("read",inspect.LIMIT),("skill",skills.MAX_CALLS*inspect.LIMIT)):
        if sum(r["kind"]==kind for r in old.values()) + sum(r[-1]==kind for r in add)>limit:
            raise ValueError()
    db.executemany("INSERT INTO agent_session_callbacks(request,call_id,stamp,kind) VALUES(?,?,?,?)",add)
    return {},False


def _run(agent, job, settings, api, remote, authorized, keys, calls):
    session = job["session"]
    if any(isinstance(q,inspect.Request) for _,_,q in calls):
        # fetch also checks that the requested turn is the current parent.
        reads = inspect.fetch(api,calls,{},authorized)
        if reads is None:
            raise ValueError()
    else:
        if not authorized():
            raise ValueError()
        turn = calls[0][0]
        root = api.turns.retrieve(turn,session_id=session,timeout=4)
        if (root.id!=turn or root.session_id!=session or root.subagent_id is not None
                or not remote.agent.id or root.agent_id!=remote.agent.id
                or root.status not in ("waiting","in_progress")):
            raise ValueError()
        reads = {}
    results = {}
    with agent.store(write=True) as db:
        if not authorized(db):
            raise ValueError()
        for _,call,query in calls:
            if isinstance(query,inspect.Request):
                output = encode(reads[call])
            else:
                output = skills.execute(db,agent.actor,settings["skills"],query,
                    request=job["request"],objective=job["objective"],public=settings["public"],
                    programmatic=settings["programmatic"],secrets=keys)
            if any(key in output for key in keys):
                raise ValueError()
            agent_store.text(output,65536)
            db.execute("UPDATE agent_session_callbacks SET output=? WHERE request=? AND call_id=?",
                       (output,job["request"],call))
            results[call] = output
    return results


def resolve(agent,job,settings,api,remote,authorized,keys,*,cooling):
    try:
        calls, stamp = _calls(remote,settings,keys)
        with agent.store(write=True) as db:
            if not authorized(db) or not separate_receipts(db):
                return False
            outputs, accepted = _reserve(db,job["request"],calls,stamp)
        if accepted:
            return True
        if not outputs:
            outputs = _run(agent,job,settings,api,remote,authorized,keys,calls)
        events = []
        for turn,call,query in calls:
            value = json.loads(outputs[call])
            ok = "error" not in value if isinstance(query,inspect.Request) else value["ok"] is True
            result = dict(output=outputs[call]) if ok else dict(error="No verified result for that call.")
            events.append(dict(type="agent.session.input.tool_result",turn_id=turn,call_id=call,
                               success=ok,**result))
    except (TypeError,ValueError,KeyError,AttributeError):
        return False
    # A successful parent-turn read can itself exhaust the remaining
    # project allowance. Keep the saved output and let a later poll send it.
    if cooling():
        return True
    if not authorized():
        return False
    api.events.create(job["session"],events=events,idempotency_key="tools-"+job["nonce"]+"-"+stamp)
    with agent.store(write=True) as db:
        if authorized(db):
            db.execute("UPDATE agent_session_callbacks SET accepted=1 WHERE request=? AND stamp=?",
                       (job["request"],stamp))
    return True
