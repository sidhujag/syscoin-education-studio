"""Signed chat authority for tests that supply a synthetic voice lease."""
from studio import agent_arrival as wire, agent_call_memory as memory, agent_messages
from studio import agent_observation_turn as attention


def own_reply_visible(agent,transport,item,receipt):
    event,checksum=receipt
    if event=="chat-post":
        result=wire.call(agent,"chat",dict(action="receipt",operation=checksum),transport)["result"]
        confirmed=(result.get("receipt") or {}).get("event_id")
    else:
        result=wire.call(agent,"poll",dict(receipt=event,checksum=checksum),transport)["result"]
        confirmed=result.get("event")
    original=result.get("observation")
    if not original or confirmed!=item["source_id"] or original["id"]!=confirmed:
        return False
    fresh=attention._item(item["source"],item["scope"],confirmed,original,item["observed"])
    return fresh["body_stamp"]==item["body_stamp"]


def visible(grant,pins):
    expected,own=memory.shared_context_plan(grant,pins)
    if not expected:
        return {}
    transport=wire.https(grant._cfg.origin)
    stamps=agent_messages.event_stamps(grant._agent,transport,list(expected))
    return {item["id"]:item["body_stamp"] for key,(item,stamp) in expected.items()
            if stamps.get(key)==stamp or item["id"] in own and
            own_reply_visible(grant._agent,transport,item,own[item["id"]])}
