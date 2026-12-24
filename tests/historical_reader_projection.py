"""Historical simulated-reader receipt projection for tests, not a runtime or prompt."""
import re
from studio import documents, org_lab
from studio.org_readers import _neutral, _resource, OUTCOMES

_READINGS = {
    "library": "A public reference from reading_list.",
    "community": "A terminology guide with a public source.",
    "developers": "Public change metadata and documentation.",
    "upstream": "Cached public releases and pull requests.",
    "settlement": "Dated public references on application settlement.",
}

_LIBRARY = set(documents.PAGES) | {"auxpow-target", "auxpow-validation", "bitcoin-mining", "bitcoin-payment"}

_WORK = ("design", "proposal", "program", "chart", "funding")

_VISIBLE_WORK = (*_WORK, "storyboard")

def _inbox(incoming, contacts, invitations):
    messages, attached = [], set()
    for item in incoming:
        # Filtered events still belong to this recipient's snapshot. The
        # runtime acknowledges exactly these IDs, including administrative mail.
        msg = {"id": item["id"]}
        messages.append(msg)
        sender, kind = item.get("sender"), item.get("kind")
        if kind == "project" and contacts.get(sender) == "facilitator":
            ref = re.match(r"Project #([1-9][0-9]{0,18})\b", item.get("body", ""))
            if ref and (goal := invitations.get(int(ref[1]))):
                # Use the visible invitation rather than the status-bearing
                # administrative notification or the manager's private plan.
                msg.update(sender=sender, body=f"Project #{ref[1]} · {goal}")
                if _neutral(item.get("title")):
                    msg["title"] = item["title"]
                if item.get("work_id"):
                    attached.add((item["work_id"], sender))
            continue
        eligible = ((sender == "owner" and kind in ("message", "decision"))
                    or (sender in contacts and kind == "handoff"))
        if not eligible or not _neutral(item.get("body")) or (item.get("title") and not _neutral(item["title"])):
            continue
        msg["body"] = item["body"]
        if item.get("answers") and _neutral(item["answers"]["body"]):
            msg["answers"] = {"id":item["answers"]["id"],"body":item["answers"]["body"]}
        if sender in contacts:
            msg["sender"] = sender
            if item.get("simulated") is True:
                msg["simulated"] = True
            if item.get("title"):
                msg["title"] = item["title"]
            if item.get("work_id"):
                attached.add((item["work_id"], sender))
        else:
            attached.update((int(key), "owner") for key in re.findall(r"\bWork #([1-9][0-9]{0,14})\b", msg["body"], re.I))
            batch = item.get("batch")
            keys = ("start", "through", "total")
            if (isinstance(batch, dict) and all(type(batch.get(key)) is int for key in keys)
                    and 0 <= batch["start"] < batch["through"] <= batch["total"]):
                msg["batch"] = {key: batch[key] for key in keys}
                if _neutral(batch.get("previous")):
                    msg["batch"]["previous"] = batch["previous"]
    return messages, attached

def _story(story):
    """Preserve frame order and digital cast IDs without passing unrelated metadata."""
    frames = story.get("frames") if isinstance(story, dict) else None
    if not isinstance(frames, list) or not 2 <= len(frames) <= 6:
        return None
    visible = []
    for frame in frames:
        if not isinstance(frame, dict) or not _neutral(frame.get("scene")) or not _neutral(frame.get("caption")):
            return None
        cast = frame.get("member_ids", [])
        if not isinstance(cast, list) or len(cast) > 3 or not all(
                isinstance(key, str) and re.fullmatch(r"[a-z0-9_-]{1,100}", key) for key in cast):
            return None
        fields = {"scene": frame["scene"], "caption": frame["caption"], "member_ids": list(cast)}
        if frame.get("description"):
            if not _neutral(frame["description"]):
                return None
            fields["description"] = frame["description"]
        visible.append(fields)
    return {"frames": visible}

def _prototypes(work, actor, attached, invitations):
    additional = []
    for item in work.get("also_attached", []):
        visible = _prototypes({"inspect": item}, actor, attached, invitations)
        if visible.get("inspect"):
            additional.append(visible["inspect"])
    mine = [{k: row[k] for k in ("id", "title", "kind", "version", "ok") if k in row}
            for row in work.get("mine", []) if row.get("kind") in _VISIBLE_WORK and _neutral(row.get("title"))]
    result = {"mine": mine}
    if additional:
        result["also_attached"] = additional
    item = work.get("inspect") or {}
    own = item.get("member_id") == actor
    shared = any((item.get("id"), source) in attached for source in (item.get("member_id"), "owner", "project"))
    if item.get("kind") in _VISIBLE_WORK and (own or (shared and item["kind"]!="funding")):
        fields = ["id", "title", "kind", "body", "output", "ok", "version"]
        if own:
            fields.append("code")
        copy = {key: item[key] for key in fields if key in item}
        if all(_neutral(v) for v in copy.values() if isinstance(v, str) and v.strip()):
            if "simulated" in item:
                copy["simulated"] = bool(item["simulated"])
            for key in ("current_for", "historical_for"):
                references = item.get(key)
                if isinstance(references, list):
                    ids = [pid for pid in references if type(pid) is int and pid in invitations]
                    if ids:
                        copy[key] = list(dict.fromkeys(ids))
            if item["kind"] == "storyboard":
                if not (story := _story(item.get("story"))):
                    return result
                copy.update(story=story, fictional=True)
            result["inspect"] = copy
    return result

def prepare(context, schema):
    """Replace the default staff context and instructions before any inference."""
    from studio.org_brain import _choice, _object

    person = context["you"]
    you = {"id": person["id"]}
    for key in ("personality", "interests", "outlook"):
        if _neutral(person.get(key)):
            you[key] = person[key]
    contacts = {item["id"]: ("facilitator" if item["relation"] == "manager" else "peer")
                for item in context.get("contacts", []) if item.get("relation") in ("manager", "peer")
                and (item.get("sector", "community") == "community" or
                     (context.get("reading_project") and item["relation"]=="manager"))}
    # Only the caller can establish that a participant currently leads this
    # project. Closed or unrelated work cannot enter through an old message.
    invitations = {item["id"]: item["goal"] for item in context.get("assigned", [])
                   if type(item.get("id")) is int and item["id"] > 0 and _neutral(item.get("goal"))}
    messages, attached = _inbox(context["messages"], contacts, invitations)
    for item in context.get("assigned", []):
        if item.get("id") in invitations and type(item.get("work_id")) is int:
            attached.add((item["work_id"], "project"))
    memory = [{"body": item["body"]} for item in context.get("memory", [])
              if item.get("scope") == "personal" and item.get("source") in (None, "Personal reflection")
              and _neutral(item.get("body"))]
    library = [key for key in context.get("reading_list", []) if key in _LIBRARY]
    reads = {key: label for key, label in _READINGS.items() if key in context.get("available_readings", {})
             and (key != "library" or library)}
    previous = context.get("prior_reaction") or {}
    prepared = {
        "simulation": True, "you": you, "memory": memory, "messages": messages,
        "contacts": [{"id": key, "relation": rel} for key, rel in contacts.items()],
        "my_work": _prototypes(context.get("my_work", {}), you["id"], attached, invitations),
        "analysis_language": org_lab.LANGUAGE, "reading_list": library, "available_readings": reads,
        "last_read": _resource(context.get("last_read") or {}),
    }
    if previous.get("member_id") == you["id"]:
        prepared["prior_reaction"] = {k: previous[k] for k in ("outcome", "why", "question", "changed")
                                      if _neutral(previous.get(k))}
    if invitations:
        prepared["assigned"] = [{"id": key, "goal": goal} for key, goal in invitations.items()]
    context.clear()
    context.update(prepared)

    props = schema["properties"]
    props.pop("management", None)
    props.pop("team_lesson", None)
    props.pop("project", None)
    if invitations:
        props["project"] = _object(action=_choice("", "update"),
            id={"type": "integer", "enum": [0, *invitations]},
            title=_choice(""), body={"type": "string"}, status=_choice(""), lead_id=_choice(""))
    props["read"] = _choice("", *reads)
    props["reference"] = _choice("", *library)
    props["signal"] = _choice("progress", "waiting", "blocked")
    props["messages"]["items"]["properties"]["to"] = _choice(*contacts) if contacts else _choice("")
    props["deliverable"]["properties"]["kind"] = _choice("", *_WORK)
    text = {"type": "string"}
    props["reaction"] = _object(outcome=_choice(*OUTCOMES), why=text, question=text, changed=text)
    schema["required"] = list(props)
    return ""
