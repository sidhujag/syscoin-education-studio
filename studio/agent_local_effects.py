"""Actual private local tool results on the existing model/session receipt.

This metadata never becomes operation arguments or a second paid request.
"""
import json
from .agent_store import digest, encode, identifier, text

FIELD="own_effects"
LIVE_SOURCES=("private_call","meet")
SOURCES=("work","direct","group",*LIVE_SOURCES)

def settled(proposal):
    """One entry per settled native request. A missing effect means it failed."""
    if not isinstance(proposal,dict) or not proposal.get("own_requests"):
        return {}
    committed={effect["name"]:effect for effect in proposal.get(FIELD,())}
    pending=proposal.get("own_pending_effect",{}).get("name")
    return {item["name"]:committed.get(item["name"]) for item in proposal["own_requests"]
            if item["name"]!=pending}


def outcomes(proposal):
    return {name:dict(ok=effect is not None) for name,effect in settled(proposal).items()}


def for_step(db, usage):
    """Reopen this worker's private status, without copying it into a checkpoint."""
    if usage and (row:=db.execute("""SELECT proposed FROM agent_model_runs
            WHERE actor=(SELECT actor FROM person) AND usage_ref=? AND scope='private'
            AND kind='ordinary'""",(usage,)).fetchone()):
        return outcomes(json.loads(row[0] or "null"))
    return {}


def settle_position(db,proposal,name,at):
    """Order a local result when it settles, including a rejected staged edit."""
    from .agent_store import observation_position
    position=observation_position(db)
    for attempt in proposal.get("own_requests",()):
        if attempt["name"]==name:
            attempt.update(position=position,at=at)
    return position


def recorded(db,actor,request,call):
    """Check a call in the same local writer before applying a mutable operation."""
    return db.execute("""SELECT 1 FROM agent_model_runs r, json_each(r.proposed,?) e
        WHERE r.actor=? AND r.request_id=? AND json_extract(e.value,'$.key')=? LIMIT 1""",
        ("$."+FIELD,actor,request,digest(call))).fetchone() is not None


def record(db, actor, request, call, name, result, *, at, source, origins):
    """Record one exact completed local effect in the same writer as its action."""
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
                raise ValueError("The original local tool result changed.")
            return
    position=settle_position(db,proposal,name,at)
    effects.append(dict(key=key,name=name,result=result,at=at,source=source,origins=origins,position=position))
    db.execute("UPDATE agent_model_runs SET proposed=? WHERE actor=? AND request_id=?",
               (encode(proposal),actor,request))
