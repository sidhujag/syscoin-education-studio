"""Select a shared private window from the agent's approved local observations."""
from collections import Counter
from typing import NamedTuple

from . import agent_observation_turn as attention


HISTORY_HINT = ("This view may be incomplete. If you need more context, "
                "page back in local history when available.")


PRIVATE=("work","reflection")
SHARED=("studio_chat","studio_callbacks")


class LocalPin(NamedTuple):
    """An actor-local result and the exact observations it depends on."""
    stamp: str
    parents: tuple


def source(ident):
    # Work uses the existing opaque goal ID. All other automatic entries
    # use a qualified source prefix.
    return ident.partition(":")[0] if ":" in ident else "work"


def families(pins):
    kinds={source(key) for key in pins}
    for pin in pins.values():
        if isinstance(pin,LocalPin):
            kinds.update(source(key) for key,_ in pin.parents)
    return kinds


def shared(pins):
    """Fold all shared sources into the same signed read, once per original."""
    result={}
    for key,pin in pins.items():
        if isinstance(pin,LocalPin):
            result.update((k,v) for k,v in pin.parents if source(k) in SHARED)
        elif source(key) in SHARED and pin not in (None,"withdrawn"):
            result[key]=pin
    return result


def visible(key,pin,verified):
    """Check one result independently, including any shared sources it cites."""
    return shared({key:pin}).items()<=verified.items()


def private_pin(db,agent,approved,ident,*,authored=False):
    """Reopen a local result and its sources in the same private snapshot."""
    from . import agent_recall
    stamp,parents=agent_recall.context_evidence(db,ident,agent,authored=authored)
    if not stamp:
        return None
    evidence=attention.open_ids(db,agent,parents) if parents else ()
    if len(evidence)!=len(parents) or any(
            row["source"] not in approved or row["body"].get("withheld") or attention.stale(row["body"])
            for row in evidence):
        return None
    return LocalPin(stamp,tuple((row["id"],row["body_stamp"]) for row in evidence))


def open_ids(db,agent,approved,ids):
    """Only revalidate prior private results. Never attach the original brief or inputs."""
    ordinary=[key for key in ids if source(key) not in PRIVATE]
    rows=attention.open_ids(db,agent,ordinary) if ordinary else []
    for key in ids:
        kind=source(key)
        if kind in PRIVATE and kind in approved:
            if pin:=private_pin(db,agent,approved,key,authored=kind=="work"):
                rows.append(dict(id=key,source=kind,body_stamp=pin))
    return rows


def _personal(db,agent,approved,exclude):
    from . import agent_memory, agent_recall
    if "work" in approved:
        for record,stamp in agent_recall.recent_work(db,agent,authored=True):
            key=record["id"]
            if key not in exclude:
                pin=private_pin(db,agent,approved,key,authored=True)
                if pin and pin.stamp==stamp:
                    yield record,pin
    if "reflection" in approved:
        for card in agent_memory.recent_reflections(db):
            view=card["view"]
            key=view["source_id"]
            if key not in exclude and (pin:=private_pin(db,agent,approved,key)):
                yield dict(id=key,source="reflection",audience=view["audience"],at=view["at"],
                           text=view["topic"]+"\n"+view["thought"],tentative=True,
                           provenance=view["provenance"]),pin


def projected_ids(cards):
    """Exact records already included in a reminder, including opened evidence."""
    return {value for card in cards for value in (
        card["view"].get("source_id"),*(row.get("id") for row in card["view"].get("sources",())))
        if value}


def payload(item):
    """Keep the original source labels and evidence, without reply controls."""
    return {k:v for k,v in item["body"].items() if k not in ("reply_allowed","reply_purpose")}


def recent(db,agent,approved,*,limit=12,exclude_ticket=None,exclude=(),exclude_events=(),
           prompt_ids=()):
    """Return original rows in packing priority and whether this view may be incomplete.

    Look back one extra page per source so a busy thread cannot consume the
    whole candidate window. Callers pack against their own byte budget and
    present the selected rows chronologically.
    """
    if type(limit) is not int or not 1<=limit<=128:
        raise ValueError("Choose a bounded history count.")
    # Reserve space for bounded evidence already in the prompt. A live
    # session's seen IDs may grow throughout the call and only filter rows.
    depth=min(128,2*limit+len(exclude_events)+len(prompt_ids))
    ordinary=[kind for kind in approved if kind in attention.SOURCES]
    rows=attention.observations(db,agent,ordinary,limit=depth,per_source=True,exclude_ticket=exclude_ticket)
    for record,pin in _personal(db,agent,approved,set(prompt_ids).union(exclude or ())):
        rows.append(dict(id=record["id"],source=record["source"],source_id=record["id"],
                         observed=record["at"],body=record,body_stamp=pin))
    # Each adapter reads its own bounded page. A full page can hide older
    # observations even when none of its rows can enter the current prompt.
    counts=Counter(item["source"] for item in rows)
    omitted=any(count>=depth for count in counts.values())
    seen=set()
    latest=[]
    rest=[]
    for item in sorted(rows,key=attention._chronological,reverse=True):
        if item["id"] in prompt_ids or (exclude is not None and item["id"] in exclude) or (
                item["source"] in ("studio_chat","studio_callbacks") and item["source_id"] in exclude_events):
            continue
        body=item["body"]
        if body.get("withheld") or attention.stale(body):
            continue
        # Records already put away by the agent age out with the ordinary
        # window. Personal results have no inbox disposition.
        if len(latest)+len(rest)>=limit and item.get('pending') is False:
            omitted=True
            continue
        # Adapters without a stable thread key are represented by source.
        key=(item["source"],body.get("thread"))
        if key in seen:
            rest.append(item)
        else:
            seen.add(key)
            latest.append(item)
    ordered=latest+rest
    return ordered[:limit],omitted or len(ordered)>limit
