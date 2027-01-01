"""Reopen authorized references for this owner's private turn on this worker.

The actor retains observed signed history in its ordinary local mind.
Only current message numbers and receipt hashes cross the reply boundary.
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


def _media_sources(db, plan):
    """Only linked private attachments already observed in this placement."""
    from . import agent_messages
    scope = agent_messages._scope(db)
    ids = {item["source_id"] for card in plan.cards
           for page in card["origins"].get("observations", {}).values() for item in page["items"]
           if item["source"] == "studio_chat" and tuple(item["scope"]) == scope and item["source_id"] < plan.event}
    if not ids:
        return {}
    return dict(db.execute("""SELECT event,json_extract(payload,'$.media_revision') FROM arrival_observations
        WHERE workspace=? AND reference=? AND member=? AND event IN (SELECT value FROM json_each(?))
        AND json_type(payload,'$.media_check')='text' ORDER BY event DESC LIMIT ?""",
        (*scope, encode(sorted(ids)), agent_history.MAX_REFERENCES-len(plan.recall))))


def prepare(agent, transport, msg, *, private_text=False, snapshot=None):
    from dataclasses import replace
    if msg.get("conversation_only"):
        return  # Actor-local memory stays available; shared reference reads are paused.
    with agent.store() as db:
        plan = memory.owner_plan(db, msg, agent_local.now())
        if plan:
            member = wire._link(db)["member"]
            media = _media_sources(db, plan)
    if not plan:
        return
    items, check = _read(agent, transport, msg, (*plan.recall, *media), snapshot=snapshot)
    source = next((item for item in items if item["id"] == plan.event), {})
    from . import agent_messages,agent_recall
    with agent.store(write=True) as db:
        if memory.owner(db)!=plan.scope:
            raise ValueError("Review the changed personal context.")
        if media:
            # Only a signed removal changes the historical observation.
            # Neither the old lines nor their checks are current reply evidence.
            updates = [item for item in items if item["id"] in media and item.get("media_revision")
                       and item["media_revision"] != media[item["id"]]]
            if updates:
                agent_messages.capture_history(agent, db, updates)
            items = [source] if source else []
            check = digest([msg["source"], list(plan.recall), items])
        pages=agent_messages.capture_history(agent,db,items)
        # Current inbox delivery was already signed and captured. An empty
        # optional history projection cannot erase that actual observation.
        if not source:
            link=wire._link(db)
            if agent_messages.captured(db,link,msg["id"],msg["source"]):
                pages=agent_messages.observed_origins(agent,db,agent_messages._scope(db),[msg["id"]])
        # Background lines were actually observed but not independent new
        # evidence for this turn's reflection, just like recent context.
        background=agent_messages.capture_history(agent,db,source.get("earlier",()))
        # An optional signed thread excerpt may include a locally discarded
        # line. Use the same captured identities for the view and its origins.
        earlier={i["source_id"]:i["id"] for page in background.values() for i in page["items"]}
        records={key:agent_recall.record_pin(db,key,agent) for key in earlier.values()}
        if not any(i["source_id"]==plan.event for page in pages.values() for i in page["items"]):
            pages={}
        ranked=memory.owner_plan(db,msg,agent_local.now(),observations=pages,
                                   exclude_events=earlier)
        if not ranked or ranked.scope!=plan.scope or ranked.revision!=plan.revision:
            raise ValueError("Review the changed personal context.")
        plan=ranked
    frame = replace(plan,check=check if source else "",
                    source_terms=tuple(sorted(memory._terms(msg["body"])|memory._labels(msg["body"],writing=True))[:36]))
    if frame:
        origins=dict(observations=pages)
        if records:
            origins["local_records"]=records
        frame=replace(frame,source=encode(origins if pages else {}))
        if private_text and msg["kind"] == "message" and msg["sender"] == "owner":
            with agent.store() as db:
                if progress := memory.progress(db, frame.scope):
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
            frame = replace(frame, recent=tuple(attributed(line) for line in source["earlier"]
                                                if line["id"] in earlier))
    return frame



def resume(agent,msg,request,*,history=None,records=None,app=None,resource=None):
    """Continue private reasoning with already observed sources, no new wire read."""
    from dataclasses import replace
    from . import agent_messages
    with agent.store(write=True) as db:
        saved=memory.pending(db,request)
        if not saved or not (origins:=saved.get("source")):
            return
        valid,progress=_checked_context(db,saved)
        if not valid:
            return
        origins=dict(origins)
        if history is not None:
            pages=agent_messages.capture_history(agent,db,history.get("items",[]))
            origins=dict(origins,observations={**origins.get("observations",{}),**pages})
        if records:
            origins=dict(origins,local_records={**origins.get("local_records",{}),**records})
        if app:
            origins=dict(origins,apps={**origins.get("apps",{}),app[0]:app[1]})
        if resource:
            origins=dict(origins,resources={**origins.get("resources",{}),resource[0]:resource[1]})
        plan=memory.owner_plan(db,msg,agent_local.now(),observations=origins.get("observations"))
        if not plan or plan.scope!=saved["scope"] or plan.revision!=saved["revision"]:
            raise ValueError("Review the changed personal context.")
        return replace(plan,source=encode(origins),check=saved["check"],local_progress=progress,
                       source_terms=tuple(sorted(memory._terms(msg["body"])|memory._labels(msg["body"],writing=True))[:36]))


def answering(agent, transport, msg, request, prompt):
    """Recall verified preferences in a private reply, never in service inputs."""
    with agent.store() as db:
        saved = memory.pending(db, request)
    if not saved:
        return prompt
    if "context_only" in saved:
        with agent.store() as db:
            if not memory.context_current(db,saved,operational=True):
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


def current(db, request, *, private_text=True, receipt_only=False):
    valid,_ = _checked_context(db,memory.pending(db,request),private_text=private_text,receipt_only=receipt_only)
    return valid


def _checked_context(db, saved, *, private_text=True, receipt_only=False):
    """Return validity and only the private progress pinned by the original turn."""
    if not saved:
        return True,None
    if "context_only" in saved:
        return memory.context_current(db,saved,operational=True),None
    if "exposure" in saved and not memory.context_current(db,saved,operational=True):
        return False,None
    cfg = memory.settings(db)
    draft = saved["draft"]
    progress = None
    if "progress_check" in saved:
        if not private_text:
            return False,None
        if not receipt_only:
            progress = memory.progress(db, saved["scope"])
            if digest(progress) != saved["progress_check"]:
                return False,None
    return bool(cfg and cfg["revision"] == saved["revision"] and memory.owner(db) == saved["scope"]
                and ("exposure" in saved or memory.perspectives_current(db, saved["scope"], saved.get("perspectives")))
                and memory.operational_origins_current(db,dict(local_records=saved.get("local_records",{})),saved.get("direct_observations"))
                and memory.operational_origins_current(db,saved.get("source",{}),saved.get("direct_observations"))
                and memory._valid(db, draft.get("origins", {}))),progress


def recheck(agent,transport,msg,request,*,snapshot=None,reply=None,related=()):
    """Actual outward evidence is current; learned ancestry stays local."""
    from . import agent_messages
    with agent.store() as db:
        saved=memory.pending(db,request)
        if not saved:
            return {}
        if not current(db,request):
            raise ValueError("Review the changed personal settings.")
        ids=list(saved["recall"])
    if reply is not None:
        # Observe ordinary newly available corrections. A temporary replay
        # failure is not authority to forget captured experience or prevent
        # an otherwise current signed reply. Its actual destination and any
        # explicit live lookup remain independently checked by the server.
        try:
            agent_messages.catch_up(agent,transport)
        except (ValueError,OSError):
            pass
    with agent.store() as db:
        if not current(db,request) or not all(current(db,k) for k in related):
            raise ValueError("A source changed. Review this reply.")
    if "context_only" in saved or not saved["check"]:
        return {}
    items,check=_read(agent,transport,msg,ids,snapshot=snapshot)
    source=next((i for i in items if i["id"]==msg["id"]),None)
    current_check=(digest([msg["source"],[msg["id"]],[source]]) if source else "")
    with agent.store(write=True) as db:
        # A real correction supplied by this signed action read is a
        # newly observed source, not a reason to erase unrelated learning.
        if items:
            agent_messages.capture_history(agent,db,[*items,*((source or {}).get("earlier",()))])
        valid=(current(db,request) and all(current(db,k) for k in related)
               and {i["id"] for i in items}==set(ids)
               and current_check==saved["check"])
    if not valid:
        # The existing normal communication replay may reveal a correction
        # omitted by an invalidated read. Do not retry the model or effect.
        try:
            agent_messages.catch_up(agent,transport)
        except (ValueError,OSError):
            pass
        raise ValueError("A source changed. Review this reply.")
    return dict(recall=ids,recall_check=check)


def sending(db,request,data,*,related=()):
    """Bind only the exact pending outward context to its actual receipt."""
    saved=memory.pending(db,request)
    if not saved:
        return
    if related:
        saved["related_context"]=[item for item in dict.fromkeys(related)
                                  if item!=request and memory.pending(db,item)]
    db.execute("UPDATE agent_pending_insights SET data=?,checksum=? WHERE request=?",
               (encode(saved),digest(data),request))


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
