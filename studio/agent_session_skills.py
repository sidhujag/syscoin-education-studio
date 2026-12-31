"""Typed, local, read-only functions for an explicitly opted-in personal session.

The caller owns the signed-in model grant, session, lease and call allowance.
This adapter never looks up Studio, hands a sandbox code, or runs its program.
Only a pinned, tested private tool in the worker's own slot can run here.
"""
import re
from contextlib import closing

from . import agent_tools as registry, agent_wasm as wasm, text_rules
from .agent_store import digest, encode, text

TOOL = "managed_skills"
PROGRAMMATIC = "managed_programmatic"
MAX_CALLS = 4
_CATALOG = 16
_ID = re.compile(r"[a-zA-Z0-9_-]{1,180}")
_HELD = "Check this session's original skill and input."


def _inventory(db, actor, *, ids=None):
    if (not registry.installed(db)
            or not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='person'").fetchone()
            or not db.execute("SELECT 1 FROM person WHERE actor=? AND NOT paused", (actor,)).fetchone()):
        return
    registry._actor(db, actor)
    # The session exposes only current authored private versions. Recheck
    # the original pinned IDs without loading unrelated later artifacts.
    source, args = "agent_tools t", (actor,)
    if ids is not None:
        source = "json_each(?) selected CROSS JOIN agent_tools t ON t.id=selected.value"
        args = (encode(list(dict.fromkeys(ids))), actor)
    rows = db.execute(f"""SELECT t.*,v.* FROM {source} CROSS JOIN agent_tool_versions v
        WHERE t.id=v.tool AND t.personal=v.version AND t.author=? AND t.shared=0
        AND v.state='private' AND v.origin IN ('authored','examples-v1')
        ORDER BY v.created DESC,v.version DESC,t.id""", args)
    for card in registry._discover_rows(db, actor, rows, set(), False, None):
        if not card["shared"] and not card["capabilities"]:
            yield card


def _topics(value):
    return {t for t in re.findall(r"[^\W_]+", text_rules.canonical_casefold(value)) if 2<=len(t)<=40}


def _entry(card, words):
    # A practice tool's purpose may be a copy of an old private objective.
    # Advertise only terms which the caller has already put into this brief.
    title = _topics(card["name"])
    matching = sorted(words & (title | _topics(card["purpose"])),key=lambda t:(t not in title,t))
    topics = matching[:10]
    contract = card["contract"]
    name = "skill_" + digest([card["id"],card["version"]])[:20] + "_v" + str(card["version"])
    description = (f"Tested local transformation from {contract['input']} to {contract['output']}. "
                   "Use the returned value only if ok is true.")
    if topics:
        description += " Matching terms in this task: " + ", ".join(topics) + "."
    return dict(id=card["id"],version=card["version"],digest=card["digest"],name=name,
                contract=contract,topics=topics,description=description)


def _safe(value, secrets):
    return not any(key and (key in value or encode(key)[1:-1] in value) for key in secrets)


def snapshot(db, actor, *, public=False, brief="", secrets=()):
    """Rank the actor's callable versions, preserving zero-overlap alternatives."""
    if public is not False or not wasm.engine_path():
        return []
    words = _topics(brief)
    entries = [_entry(card,words) for card in _inventory(db,actor)]
    valid = [item for item in entries if _safe(encode(item),secrets)]
    return sorted(valid,key=lambda item: -len(item["topics"]))[:_CATALOG]


def current(db, actor, skills, *, public=False):
    """Only the original inventory counts. New skills cannot replace a retired one."""
    if skills == []:
        return True
    if public is not False or type(skills) is not list or len(skills)>_CATALOG:
        return False
    try:
        live = {card["id"]:card for card in _inventory(db,actor,ids=[item["id"] for item in skills])}
        for item in skills:
            card = live.pop(item["id"])
            if encode(_entry(card,set(item["topics"]))) != encode(item):
                return False
        return True
    except (KeyError,TypeError,ValueError):
        return False


def tools(skills, *, programmatic=False):
    """Native Agents session schema, independent of any particular model name."""
    result = []
    for item in skills:
        kind = item["contract"]["input"]
        schema = (dict(type="array",items=dict(type="string"),maxItems=128)
                  if kind=="strings" else dict(type=kind))
        spec = dict(type="function",name=item["name"],description=item["description"],
                    parameters=dict(type="object",properties={"value":schema},
                                    required=["value"],additionalProperties=False))
        if programmatic is True:
            spec["defer_loading"] = True
        result.append(spec)
    if result:
        if programmatic is True:
            result.append(dict(type="tool_search"))
        result.append(dict(type="programmatic_tool_calling",enabled=programmatic is True))
    return result


def _caller(action, programmatic):
    caller = getattr(action,"caller",None)
    if caller is None or caller == {"type":"direct"}:
        return True
    return (programmatic is True and type(caller) is dict and set(caller)=={"type","caller_id"}
            and caller["type"]=="program" and isinstance(caller["caller_id"],str)
            and _ID.fullmatch(caller["caller_id"]))


def execute(db, actor, skills, action, *, request, objective, public=False, programmatic=False, secrets=()):
    """One callback, in the caller's write transaction. Return only a typed result."""
    with closing(_execute_batch(db,actor,skills,(action,),request=request,objective=objective,
                                public=public,programmatic=programmatic,secrets=secrets)) as results:
        return next(results)


def _execute_batch(db, actor, skills, actions, *, request, objective, public=False, programmatic=False, secrets=()):
    """Private ordered callback batch, wholly consumed in the same writer."""
    # The managed writer changes only immutable tool/cost receipts and
    # callback outputs between these checks. Detached callers always
    # revalidate, even if a receipt starts an implicit transaction.
    repeatable=db.in_transaction is True
    checked=False
    for action in actions:
        args = getattr(action,"arguments",None)
        call = getattr(action,"call_id",None)
        turn = getattr(action,"turn_id",None)
        if (getattr(action,"type",None)!="function_call" or getattr(action,"status","completed")!="completed"
                or getattr(action,"subagent_id",None) is not None
                or getattr(action,"namespace",None) is not None or not _caller(action,programmatic)
                or not all(type(value) is str and _ID.fullmatch(value) for value in (turn,call))
                or type(args) is not dict or set(args)!={"value"} or not request):
            raise ValueError(_HELD)
        if not (checked and db.in_transaction is True):
            if not current(db,actor,skills,public=public):
                raise ValueError(_HELD)
            checked=repeatable and db.in_transaction is True
        item = next((s for s in skills if s["name"]==getattr(action,"name",None)),None)
        if not item or not _safe(encode(item),secrets):
            raise ValueError(_HELD)
        value = args["value"]
        raw = wasm.encode(value,item["contract"]["input"])
        if not _safe(raw,secrets):
            raise ValueError(_HELD)
        from .agent_local import now
        receipt = registry.execute(db,actor,item["id"],item["version"],value,objective=objective,
                                   request_id="session-tool:"+digest([request,call]),now=now())
        if receipt["digest"]!=item["digest"]:
            raise ValueError(_HELD)
        answer = encode(dict(ok=receipt["ok"],value=receipt.get("value")))
        if not _safe(answer,secrets):
            raise ValueError(_HELD)
        yield text(answer,16384)
