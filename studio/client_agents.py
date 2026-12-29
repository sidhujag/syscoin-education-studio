"""OpenAI Agents SDK transport, metering and root-result validation.

The caller supplies the project credential and any optional assessment validators.
"""
from contextlib import contextmanager
from dataclasses import dataclass, replace
import re


_ID = re.compile(r"[A-Za-z0-9_-]{1,180}")


@dataclass(frozen=True)
class Observation:
    state: str
    session: str = ""
    text: str = ""
    spent: int | None = None
    inputs: int | None = None
    outputs: int | None = None
    cached: int | None = None
    helpers: int = 0
    turns: int = 0
    searches: int = 0
    commands: int = 0
    memory: str = ""
    history: str = ""
    messages: tuple = ()
    checks: tuple = ()
    browser: tuple = ()
    assessment: dict | None = None
    evidence: dict | None = None


def _number(value):
    return value if type(value) is int and 0 <= value < 2**63 else None


def _identity(remote, job):
    if (not isinstance(remote.id, str) or not _ID.fullmatch(remote.id)
            or remote.metadata.get("studio_request") != job["nonce"]
            or job["session"] and remote.id != job["session"]):
        raise ValueError("Unexpected assignment identity.")
    return remote.id


def _stores(remote, job):
    """A new member's first session creates stores. Reuse only the exact same pair."""
    offered = getattr(getattr(remote,"agent",None),"tools",None) or ()
    tools = {t.type:t for t in offered if getattr(t,"type",None) in ("memory","history")}
    ids = {}
    for name in ("memory","history"):
        value = getattr(tools.get(name),"store_id",None)
        if not isinstance(value,str) or not _ID.fullmatch(value) or job[name] and job[name]!=value:
            return {}
        ids[name] = value
    return ids


@contextmanager
def client_for(key,timeout=12,*,observe_headers=None):
    """Load the SDK only on use. Never auto-retry an ambiguous creation."""
    from openai import OpenAI, DefaultHttpxClient
    options={"event_hooks":{"response":[observe_headers]}} if observe_headers else {}
    with OpenAI(api_key=key, base_url="https://api.openai.com/v1", timeout=timeout, max_retries=0,
                http_client=DefaultHttpxClient(follow_redirects=False, trust_env=False,**options)) as client:
        yield client


def cancel(api,job,pending):
    try:
        if job.get("outcome"):
            # Cancelling the writer alone does not clear a pending independent check.
            api.events.create(pending.session,events=[{"type":"agent.session.input.clear_outcome"}],
                              idempotency_key="clear-"+job["nonce"])
    finally:
        api.events.create(pending.session, events=[{"type":"agent.session.input.cancel"}],
                          idempotency_key="stop-"+job["nonce"])
    return replace(pending,state="stopping")


def _capped(remote,job):
    return _number(getattr(getattr(remote,"spend_control",None),"limit",None))==job["cents"]


def _usage(remote):
    usage=getattr(remote,"usage",None)
    tokens=getattr(usage,"input_tokens_details",None)
    return dict(spent=_number(getattr(getattr(remote,"spend_control",None),"consumed",None)),
                cached=_number(getattr(tokens,"cached_tokens",None)),
                inputs=_number(getattr(usage,"input_tokens",None)),
                outputs=_number(getattr(usage,"output_tokens",None)))


def pages(resource, key, *, current=lambda: True, **kwargs):
    """Keep API ordering and bound work per worker lease. Recheck before every page."""
    values,seen=[],set()
    for _ in range(20):
        if not current():
            return values,False
        page=resource.list(key,limit=100,**kwargs)
        values.extend(page.data)
        if page.has_more is False:
            return values,True
        after=page.data[-1].id if page.data else None
        if not after or after in seen:
            break
        seen.add(after)
        kwargs["after"]=after
    return values,False


def _root_inputs(items, roots):
    requests=[m for m in items if m.type=="message" and m.role=="user" and m.turn_id in roots]
    return requests,[(m,c.text) for m in requests for c in m.content if c.type=="input_text"]


def _helpers(api, session, read_pages):
    agents,complete=read_pages(api.subagents,session,order="desc")
    if not complete:
        return None
    for agent in agents:
        if agent.session_id!=session or not _ID.fullmatch(agent.id):
            raise ValueError("Unexpected helper identity.")
    return agents


def terminal_execution(api, session, helpers, *, read_pages=pages):
    """Check execution, not report text; reuse these exact turns for a report."""
    def terminal(turns):
        return all(t.session_id==session and t.status in ("completed","failed","cancelled") for t in turns)
    turns,complete=read_pages(api.turns,session,order="desc")
    if not complete or not terminal(turns) or not any(t.subagent_id is None for t in turns):
        return None
    children={}
    if helpers:
        listed=_helpers(api,session,read_pages)
        if listed is None:
            return None
        for helper in listed:
            ident=helper.id
            extra,complete=read_pages(api.subagents.turns,ident,session_id=session,order="desc")
            # A newly opened helper may not have a visible turn yet. A
            # closed, never-used helper needs no turn to establish completion.
            if (not complete or not terminal(extra) or any(t.subagent_id!=ident for t in extra)
                    or (not extra and helper.status!="closed")):
                return None
            children[ident]=extra
    return turns,children


def input_receipt(api, session, roots, *, read_pages=pages):
    """Optional exact observed direction evidence, never a result answer."""
    items,complete=read_pages(api.items,session,order="desc")
    if complete:
        _,messages_in=_root_inputs(items,roots)
        return dict(messages=tuple(text for _,text in messages_in))
    return {}


def _result(api, remote, directions=0, helpers=0, *, expected=(), brief="", targets=(), web=False,
            assessment=None, linked=None, observed=None, read_pages=pages, execution=None):
    session = remote.id
    if execution is None:
        turns,complete=read_pages(api.turns,session,order="desc")
        if not complete:
            return {"state":"failed"}
    else:
        turns=list(execution[0])
    mine = [t for t in turns if t.session_id==session and t.subagent_id is None]
    unfinished = ("queued","waiting","in_progress")
    if not mine or any(t.status in unfinished for t in turns):
        return {}
    # Additional roots need a matching direction or a verified revision below.
    revisions=int(bool(assessment and any(e["verdict"]=="needs_revision"
                                          for e in assessment["evaluations"][:-1])))
    if len(mine)>directions+1+revisions or any(t.status!="completed" for t in mine):
        return {"state":"failed"}
    items,complete=read_pages(api.items,session,order="desc")
    if not complete:
        return {"state":"failed"}
    roots={turn.id for turn in mine}
    messages = [item for item in items if item.type=="message" and item.turn_id in roots
                and item.role=="assistant" and item.status=="completed" and item.phase!="commentary"]
    if not messages:
        return {}
    # Newer root items resolve turns with identical creation timestamps.
    latest=max(getattr(t,"created_at",None) or 0 for t in mine)
    recent={t.id for t in mine if (getattr(t,"created_at",None) or 0)==latest}
    final=next((m for m in messages if m.turn_id in recent),None)
    if not final:
        return {}
    requests,messages_in=_root_inputs(items,roots)
    received=tuple(text for _,text in messages_in)
    # Every submitted parent input in this reference adapter is one text
    # block. A missing initial item is not another input; an unexpected
    # user item in the observed root is positive contrary evidence.
    unexpected_shape=any(len(m.content)!=1 or m.content[0].type!="input_text" for m in requests)
    if assessment:
        # Newest-first terminal messages also disambiguate equal turn timestamps.
        ordered=list(reversed(dict.fromkeys(m.turn_id for m in messages)))
        evaluated=[r["turn_id"] for r in assessment["evaluations"]]
        if len(ordered)<len(evaluated) and roots.issubset(evaluated) and ordered==evaluated[:len(ordered)]:
            # The receipt for a revision can become visible before the new final.
            # Keep the reservation and poll again. Do not return its predecessor.
            return {}
        updates=[(msg,text) for msg,text in messages_in if text!=brief or msg.turn_id!=ordered[0]]
        positions={id(m):i for i,m in enumerate(items)}
        finals={m.turn_id:positions[id(m)] for m in reversed(messages)}
        if (len(ordered)!=len(mine) or len(messages_in)-len(updates)>1
                or unexpected_shape
                or not linked or not linked(assessment,ordered,final,updates,expected)
                or any(positions[id(msg)]<finals[msg.turn_id] for msg,_ in messages_in)):
            return dict(state="failed",messages=received)
    else:
        # A transport acknowledgement doesn't identify which input a final
        # answers. The list is newest-first, including ties within one second.
        # Zero submitted directions is still an exact input history.
        updates=messages_in[:len(expected)]
        if (unexpected_shape or received not in (expected, (*expected, brief))
                or updates and updates[0][0].turn_id!=final.turn_id
                or any(items.index(msg)<items.index(final) for msg in requests)):
            return dict(state="failed",messages=received)
    children={t.subagent_id for t in turns if t.subagent_id}
    if helpers:
        checked=execution[1] if execution is not None else None
        if checked is None:
            listed=_helpers(api,session,read_pages)
            if listed is None:
                return {"state":"failed"}
            ids=[helper.id for helper in listed]
        else:
            ids=checked
        for ident in ids:
            children.add(ident)
            if checked is None:
                extra,complete=read_pages(api.subagents.turns,ident,session_id=session,order="desc")
                if not complete:
                    return {"state":"failed"}
                # A parent can go idle before its helpers. Their newest
                # turns may only be visible on the helper-specific endpoint.
                if any(t.status in unfinished for t in extra):
                    return {}
            else:
                extra=checked[ident]
            turns.extend(extra)
            extra,complete=read_pages(api.subagents.items,ident,session_id=session,order="desc")
            if not complete:
                return {"state":"failed"}
            items.extend(extra)
    # A provisioned helper is not evidence of a second opinion. Count a
    # helper only for a completed turn with an actual returned answer.
    answered={m.turn_id for m in items if m.type=="message" and m.role=="assistant"
              and m.status=="completed" and m.phase!="commentary" and m.output_text.strip()}
    used={t.subagent_id for t in turns if t.subagent_id in children
          and t.status=="completed" and t.id in answered}
    # Keep bounded factual outcomes. Command text, stdout and the helpers'
    # conversation are not part of the supervisor's review packet.
    codes={i.id:(i.exit_code if getattr(i,"status",None)=="completed" and
                 type(getattr(i,"exit_code",None)) is int else None)
           for i in items if i.type=="command_execution"}
    if targets and not observed:
        raise ValueError("Missing evidence validator.")
    evidence=observed(session,turns,items,final,targets,web=web) if targets else None
    return dict(state="completed",text=final.output_text,messages=received,evidence=evidence,
                helpers=len(used),turns=len({t.id for t in turns}),
                searches=len({i.id for i in items if i.type=="web_search_call"
                              and getattr(i,"status",None)=="completed"
                              and getattr(i.action,"type",None)=="search"}),
                commands=len(codes),checks=tuple(codes.values()))
