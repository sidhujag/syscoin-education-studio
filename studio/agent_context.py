"""Select a shared private window from the agent's approved local observations."""
from . import agent_observation_turn as attention


HISTORY_HINT = ("Some recent observations were omitted. If you need more context, "
                "page back in local history when available.")


def payload(item):
    """Keep the original source labels and evidence, without reply controls."""
    return {k:v for k,v in item["body"].items() if k not in ("reply_allowed","reply_purpose")}


def recent(db,agent,approved,*,limit=12,exclude_ticket=None,exclude=(),exclude_events=(),speech_only=False):
    """Return original rows in packing priority, and whether eligible rows were left out.

    Look back one extra page per source so a busy thread cannot consume the
    whole candidate window. Callers pack against their own byte budget and
    present the selected rows chronologically.
    """
    if type(limit) is not int or not 1<=limit<=128:
        raise ValueError("Choose a bounded history count.")
    depth=min(128,2*limit+len(exclude_events)+len(exclude))
    rows=attention.observations(db,agent,approved,limit=depth,per_source=True,speech_only=speech_only,
                                exclude_ticket=exclude_ticket)
    omitted=False
    seen=set()
    latest=[]
    rest=[]
    for item in sorted(rows,key=attention._chronological,reverse=True):
        if item["id"] in exclude or (item["source"] in ("studio_chat","studio_callbacks")
                                      and item["source_id"] in exclude_events):
            continue
        body=item["body"]
        if body.get("withheld") or body.get("superseded"):
            continue
        # Records already put away by the agent age out with the ordinary
        # window. Only fresh, unhandled arrivals compete for the extra lookback.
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
