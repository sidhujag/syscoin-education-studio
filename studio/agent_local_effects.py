"""Actual private local tool results on the existing model/session receipt.

This metadata never becomes operation arguments or a second paid request.
"""
import json
from .agent_store import digest, encode, identifier, text

FIELD="own_effects"
LIVE_SOURCES=("private_call","meet")
SOURCES=("work","direct","group",*LIVE_SOURCES)

class AlreadyHandled(ValueError):
    """A local call identifier cannot describe a second change."""


def settled(proposal):
    """One entry per settled native request. A missing effect means it failed."""
    if not isinstance(proposal,dict) or not proposal.get("own_requests"):
        return {}
    committed={effect["key"]:effect for effect in proposal.get(FIELD,())}
    pending=proposal.get("own_pending_effect")
    waiting=digest(pending["call"]) if pending else None
    return {index:committed.get(item["key"]) for index,item in enumerate(proposal["own_requests"])
            if item["key"]!=waiting}


def outcomes(proposal):
    grouped={}
    for index,effect in settled(proposal).items():
        grouped.setdefault(proposal["own_requests"][index]["name"],[]).append(effect is not None)
    return {name:dict(ok=all(flags),results=flags) if len(flags)>1 else dict(ok=flags[0])
            for name,flags in grouped.items()}


def for_step(db, usage):
    """Reopen this worker's private status, without copying it into a checkpoint."""
    if usage and (row:=db.execute("""SELECT proposed FROM agent_model_runs
            WHERE actor=(SELECT actor FROM person) AND usage_ref=? AND scope='private'
            AND kind='ordinary'""",(usage,)).fetchone()):
        return outcomes(json.loads(row[0] or "null"))
    return {}


def settle_position(db,proposal,call,at,*,deferred=True):
    """Preserve batch order. A deferred edit receives its position at settlement."""
    from .agent_store import observation_position
    if not proposal.get("own_requests"):
        return observation_position(db)
    key=digest(call)
    for attempt in proposal["own_requests"]:
        if attempt["key"]==key:
            if deferred:
                attempt.update(position=observation_position(db),at=at)
            return attempt["position"]
    raise ValueError("Unknown local function call.")


def record(db, actor, request, call, name, result, *, at, source, origins, deferred=False):
    """Record an effect in the same writer as its action. Return False on exact replay."""
    if (source not in SOURCES or type(at) is not int or not isinstance(origins,dict)
            or not isinstance(name,str) or not isinstance(result,dict)):
        raise ValueError("Invalid local tool result.")
    identifier(name)
    text(encode(result),64000)  # Same exact local history value bound, never silently truncate.
    row=db.execute("""SELECT kind,scope,proposed FROM agent_model_runs
        WHERE actor=? AND request_id=?""",(actor,request)).fetchone()
    if (not row or row["scope"]!="private"
            or row["kind"]!=("live" if source in LIVE_SOURCES else "ordinary")):
        raise ValueError("Check the original private local tool request.")
    proposal=json.loads(row["proposed"] or "{}")
    if not isinstance(proposal,dict):
        raise ValueError("Invalid local tool receipt.")
    effects=proposal.setdefault(FIELD,[])
    key=digest(call)
    for prior in effects:
        if prior["key"]==key:
            if prior["name"]!=name or prior["result"]!=result or prior["source"]!=source:
                raise AlreadyHandled("This local tool call was already handled.")
            return False
    position=settle_position(db,proposal,call,at,deferred=deferred)
    effects.append(dict(key=key,name=name,result=result,at=at,source=source,origins=origins,position=position))
    db.execute("UPDATE agent_model_runs SET proposed=? WHERE actor=? AND request_id=?",
               (encode(proposal),actor,request))
    return True
