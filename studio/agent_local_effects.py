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


def visible_result(result):
    """Keep private receipt metadata out of tool responses and recall."""
    return {k:v for k,v in result.items() if not k.startswith("_")}


def outcomes(proposal):
    """The next decision sees actual local outcomes in their original call order."""
    grouped={}
    for index,effect in settled(proposal).items():
        name=proposal["own_requests"][index]["name"]
        detail=visible_result(effect["result"]) if effect is not None else None
        grouped.setdefault(name,[]).append(detail)
    result={}
    for name,details in grouped.items():
        flags=[item is not None for item in details]
        if len(details)==1:
            result[name]=dict(ok=flags[0])
            if flags[0]:
                result[name]["result"]=details[0]
        else:
            result[name]=dict(ok=all(flags),results=flags)
            if any(flags):
                result[name]["details"]=details
    # Keep exact operation identity and time even when a very large batch
    # has more prose labels than the existing native history page budget.
    # Normal labels stay exact; a clipped label is explicitly marked.
    from .agent_recall import _BUDGET
    for details in reversed(tuple(grouped.values())):
        for detail in reversed(details):
            if len(encode(result).encode())<=_BUDGET:
                return result
            if detail is None or not isinstance(reason:=detail.get("reason"),str):
                continue
            detail.update(reason="",reason_excerpt=True)
            lo,hi=0,len(reason)-1
            while lo<hi:
                middle=(lo+hi+1)//2
                detail["reason"]=reason[:middle]
                if len(encode(result).encode())<=_BUDGET:
                    lo=middle
                else:
                    hi=middle-1
            detail["reason"]=reason[:max(0,lo)]
    return result


def pending_file(db,actor,request,field,key=None,*,name=None,states=('requested',)):
    from . import agent_files
    row=db.execute("""SELECT * FROM agent_model_runs WHERE actor=? AND request_id=?
        AND scope='private' AND kind IN ('ordinary','live')""",(actor,request)).fetchone()
    if not row or row["kind"]=="ordinary" and row["state"]!="completed":
        return None
    proposal=json.loads(row["proposed"] or "{}")
    if not isinstance(proposal,dict):
        return None
    for effect in proposal.get(FIELD,()):
        result=effect.get("result",{})
        if (effect.get("name")== (name or agent_files.NAME) and result.get("state") in states and field in result
                and (key is None or effect.get("key")==key)):
            selected=result[field]
            if result.get("_request")==digest(selected):
                return row,proposal,effect,selected


def finish_file(db,actor,request,field,key,value,result,at,*,name=None,states=('requested',)):
    from .agent_store import observation_position
    original=pending_file(db,actor,request,field,key,name=name,states=states)
    if not original or original[3]!=value:
        return None
    _,proposal,found,_=original
    position=observation_position(db)
    private={k:v for k,v in found["result"].items() if k.startswith("_")}
    found.update(result=dict(result,**private),at=at,position=position)
    for attempt in proposal.get("own_requests",()):
        if attempt["key"]==key:
            attempt.update(at=at,position=position)
    db.execute("UPDATE agent_model_runs SET proposed=? WHERE actor=? AND request_id=?",
               (encode(proposal),actor,request))
    return result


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
