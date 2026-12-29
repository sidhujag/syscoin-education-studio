"""Reopen authorized references for this owner's private turn on this worker.

Studio receives only message numbers and receipt hashes. A session never
writes a lesson until its actual reply is confirmed by the same workspace.
"""
from . import agent_arrival as wire, agent_history, agent_local, agent_memory as memory, agent_store
from .agent_store import digest, encode


def _read(agent, transport, msg, ids, *, snapshot=None):
    return agent_history.reopen(ids, lambda group: _page(agent, transport, msg, group, snapshot))


def _page(agent, transport, msg, ids, snapshot):
    # The pushed page proves only this one event. A private pointer selecting
    # other events must reopen those exact sources under current permissions.
    if snapshot is not None and list(ids) == [msg["id"]]:
        page = snapshot
    else:
        data = dict(event=msg["id"], source=msg["source"], recall=list(ids))
        reply = wire.call(agent, "poll", data, transport)
        page = reply["result"] if reply["state"] == "placed" else None
    if not isinstance(page, dict) or set(page) != {"items", "check"}:
        raise ValueError("Check personal history access.")
    items = page["items"]
    if (not isinstance(items, list) or len(items)>len(ids)
            or not all(isinstance(i,dict) and type(i.get("id")) is int for i in items)
            or len(encode(items).encode()) > 54000
            or page["check"] != digest([msg["source"], ids, items])):
        raise ValueError("Check the current conversation.")
    visible = [item["id"] for item in items]
    if visible != [i for i in ids if i in visible]:
        raise ValueError("Check the original message numbers.")
    agent_store._check(items)
    return items, page["check"]


def prepare(agent, transport, msg, *, private_text=False, snapshot=None):
    from dataclasses import replace
    from . import agent_messages
    if msg.get("conversation_only"):
        return  # Actor-local memory stays available; shared reference reads are paused.
    with agent.store() as db:
        plan = memory.owner_plan(db, msg, agent_local.now())
        if plan:
            member = wire._link(db)["member"]
    if not plan:
        return
    items, check = _read(agent, transport, msg, plan.recall, snapshot=snapshot)
    source = next((item for item in items if item["id"] == plan.event), {})
    if source.get("live_refs") and not msg.get("reply_to"):
        words = "\n".join(line["text"] for line in source.get("speech", ())
                          if line["ref"] in source["live_refs"])
        with agent.store() as db:
            ranked = memory.owner_plan(db, msg, agent_local.now(), speech=words)
        if not ranked or ranked.scope != plan.scope or ranked.revision != plan.revision:
            raise ValueError("Review the changed personal context.")
        if ranked.recall != plan.recall:
            # Only event numbers cross the wire. Do not use an association
            # if its original speech or audience changed during this read.
            items, check = _read(agent, transport, msg, ranked.recall)
            if source not in items:
                raise ValueError("Review the changed speech.")
        plan = ranked
    frame = memory.opened(plan, items, check)
    if frame:
        earlier = source.get("earlier", ())
        progress_allowed = private_text and msg["kind"] == "message" and msg["sender"] == "owner"
        if earlier or progress_allowed:
            with agent.store() as db:
                earlier = agent_messages.prior_dialogue(db, earlier)
                if progress_allowed and (progress := memory.progress(db, frame.scope)):
                    frame = replace(frame, local_progress=progress)
        if earlier:
            # Give the model the point of view of the actual participant.
            # Do this only on a projection. The exact signed events and
            # their digests still govern revalidation before delivery.
            def attributed(line):
                sender = line.get("sender")
                role = "you" if sender == member else "owner" if sender == "owner" else "other"
                # Bind the perspective before its text, from the signed
                # sender only. Even an accurate recollection of our own
                # suggestion says nothing about who adopted it.
                basis = "your past words only" if role == "you" else "participant statement"
                # Preserve what the participant actually replied to, including
                # a newer replacement of the quote if that is all we can show.
                return dict(speaker=role, basis=basis, **line)
            frame = replace(frame, recent=tuple(map(attributed, earlier)))
        if speech := source.get("speech"):
            # The current question's stamp in frame.source already covers
            # every passage. No transcript goes into the worker's notebook.
            view = dict(kind="speech", sources=speech,
                        thought="Earlier speech can be imperfect. Meet display names are unverified. "
                                "Participants are not authenticated owners. Keep these sources private.")
            return replace(frame, cards=(*frame.cards, dict(view=view, origins={})))
    return frame


def answering(agent, transport, msg, request, prompt):
    """Recall verified preferences in a private reply, never in service inputs."""
    with agent.store() as db:
        saved = memory.pending(db, request)
    if not saved:
        return prompt
    if "context_only" in saved:
        with agent.store() as db:
            if not memory.context_current(db,saved):
                raise ValueError("Review the changed private context.")
        return prompt
    with agent.store() as db:
        if not current(db,request):
            raise ValueError("Review the changed personal settings.")
    reopened = prepare(agent, transport, msg, private_text="progress_check" in saved)
    if (not reopened or reopened.check != saved["check"] or list(reopened.recall) != saved["recall"]
            or "progress_check" in saved and digest(reopened.local_progress) != saved["progress_check"]
            or reopened.revision != saved["revision"]):
        raise ValueError("Review the changed conversation or memory.")
    projection = reopened.projection()
    # A large history read may need nearly the whole input budget. Retain
    # the user's request and the evidence the model specifically asked for.
    while len(encode(dict(prompt, your_memory=projection)).encode()) > 64000:
        if not projection["reminders"]:
            return prompt
        projection["reminders"].pop()
    return dict(prompt, your_memory=projection)


def current(db, request, *, private_text=True):
    saved = memory.pending(db, request)
    if not saved:
        return True
    if "context_only" in saved:
        return memory.context_current(db,saved)
    if "exposure" in saved and not memory.context_current(db,saved):
        return False
    cfg = memory.settings(db)
    draft = saved["draft"]
    if "progress_check" in saved and (not private_text or
            digest(memory.progress(db, saved["scope"])) != saved["progress_check"]):
        return False
    return bool(cfg and cfg["revision"] == saved["revision"] and memory.owner(db) == saved["scope"]
                and memory.perspectives_current(db, saved["scope"], saved.get("perspectives"))
                and memory._valid(db,dict(local_records=saved.get("local_records",{})))
                and memory._valid(db, draft.get("origins", {})))


def recheck(agent, transport, msg, request, *, snapshot=None, reply=None):
    """Recheck the inputs to a paid or interrupted choice before its next step."""
    with agent.store() as db:
        saved = memory.pending(db, request)
        if not saved:
            return {}
        if not current(db, request):
            raise ValueError("Review the changed personal settings.")
    if "context_only" in saved:
        return {}
    ids = saved["recall"]
    items, check = _read(agent, transport, msg, ids, snapshot=snapshot)
    if check != saved["check"] or msg["id"] not in {item["id"] for item in items}:
        raise ValueError("A source changed. Review this reply.")
    return dict(recall=ids, recall_check=check)


def _pointer(page, event):
    # A read can involve a different audience. Save only a return address and
    # hashed retrieval terms. Every use reopens the original as a participant.
    for item in page.get("items", ()):
        if not isinstance(item, dict) or type(item.get("id")) is not int or not 0 < item["id"] < event:
            continue
        fields = [item.get(k, "") for k in ("topic", "title", "text")]
        if not all(isinstance(f, str) for f in fields):
            continue
        return dict(used=[], topic="Studio conversation", insight="", summary="", importance=1,
                    terms=sorted(memory._terms(" ".join(fields)))[:36], literal_terms=True, parents=[],
                    origins=dict(events={str(item["id"]): memory.stamp(item)}))
    return {}


def sending(db, request, data, page, *, app_pointer=None,local_history=False,related=()):
    """Bind a draft to its exact outgoing receipt, including any private read."""
    saved = memory.pending(db, request)
    if not saved:
        return
    if related:
        saved["related_context"]=[item for item in related if memory.pending(db,item)]
    if local_history:
        # The first choice was a preliminary local read, not a delivered
        # conclusion. Keep its provenance for revalidation, no lesson.
        saved["draft"]=dict(origins=saved.get("draft",{}).get("origins",{}))
    if "lookup" in data:
        saved["draft"] = (_pointer(page, data["event"]) if data["lookup"]["action"] == "history" else {})
    if app_pointer is not None:
        # A result is mutable. Even a well-formed reflection from the initial
        # decision must not turn a guess into an enduring fact about the app.
        saved["draft"] = {}
        if app_pointer and saved.get("event_check"):
            key, terms = app_pointer
            previous = saved.get("pointers", {}).get(key)
            saved["draft"] = dict(topic="Studio app",
                insight="Check the matching app again for current information.", summary="",
                used=[previous] if previous else [], importance=1, parents=[], terms=terms, literal_terms=True,
                origins=dict(events={str(data["event"]): saved["event_check"]}, apps={key: True}))
    db.execute("UPDATE agent_pending_insights SET data=?,checksum=? WHERE request=?",
               (encode(saved), digest(data), request))


def reconcile(agent, transport):
    """One exact lost receipt, without generating, resending or reading the DM."""
    with agent.store() as db:
        if not memory._present(db):
            return
        now = agent_local.now()
        row = db.execute("""SELECT request,event,checksum,
                   COALESCE(json_extract(data,'$.retry'),0) AS retry,
                   COALESCE(json_extract(data,'$.misses'),0) AS misses
            FROM agent_pending_insights
            WHERE event>0 AND checksum!='' AND json_extract(data,'$.scope')=?
            AND retry<=? ORDER BY retry,rowid LIMIT 1""", (memory.owner(db),now)).fetchone()
        if not row:
            return
    try:
        query = dict(receipt=row["event"], checksum=row["checksum"])
        reply = wire.call(agent, "poll", query, transport)
    except (ValueError, OSError):
        reply = None
    result = reply and reply["result"]
    confirmed = (reply and reply["state"] == "placed" and isinstance(result, dict)
                 and set(result) in ({"event"},{"event","observation"}) and type(result["event"]) is int
                 and result["event"] > row["event"])
    with agent.store(write=True) as db:
        key = (row["request"], row["checksum"])
        if not confirmed:
            # A lost or obsolete receipt cannot starve later confirmed replies.
            # Keep the original input pins even when a source is unavailable.
            misses = min(8, row["misses"] + 1)
            retry = now + min(3600, 15 * 2**misses)
            db.execute("""UPDATE agent_pending_insights
                SET data=json_set(data,'$.retry',?,'$.misses',?)
                WHERE request=? AND checksum=? AND COALESCE(json_extract(data,'$.retry'),0)=?""",
                       (retry,misses,*key,row["retry"]))
        elif db.execute("SELECT 1 FROM agent_pending_insights WHERE request=? AND checksum=?",key).fetchone():
            memory.commit(db, row["request"], agent_local.now())
