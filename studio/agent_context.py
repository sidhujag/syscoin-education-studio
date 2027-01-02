"""Select a shared private window from the agent's approved local observations."""
from collections import Counter
from typing import NamedTuple
from unicodedata import category

from . import agent_observation_turn as attention
from .agent_store import encode


HISTORY_HINT = ("This view may be incomplete. If you need more context, "
                "page back in local history when available. An ellipsis may mark a gap in an earlier passage.")
CONTINUATION = ("The working context is full. In your private reflection, summarize what matters "
                "for the next turn across sources, including open questions and constraints. "
                "Use only what you actually saw. Leave it empty if nothing needs carrying forward.")


SELF_GUIDANCE = ("Your source-labelled private observations, work, notes and reflections form one history. "
                 "You manage it and reminders; Studio coordinates signed shared resources.")


PRIVATE=("work","reflection")
SHARED=("studio_chat","studio_callbacks")


def self_status(db,actor,now,goal="",*,starting=False):
    """The actor's current local activity, not a new task or memory store."""
    from . import agent_activity
    from .agent_recall import _safe
    person=db.execute("SELECT actor,paused FROM person").fetchone()
    if not person or person["actor"]!=actor:
        return None
    state=agent_activity.local_status(db,actor,now)
    # A read-only price preview includes the own lease it is about to take.
    # Actual model turns always read the real activity state.
    if starting and goal and state != "paused":
        state="working"
    status=dict(source="actor_local_activity",status=state)
    # Ordinary inference also runs without the optional signed Live SDK.
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_live_calls'").fetchone():
        from importlib.util import find_spec
        if find_spec("cryptography") is not None:
            from . import agent_live
            if live_session:=agent_live.known_open_session(db,actor,now):
                status["local_live_session"]=live_session
    if state=="working":
        # A new active task may not yet have authored history. Read only
        # existing local work leases, not queued tasks, briefs or arguments.
        # The current ordinary work already has its own objective in input.
        rows=list(db.execute("""SELECT g.objective FROM goals g WHERE g.id!=? AND g.lease!=''
            AND g.deadline>? AND g.state NOT IN ('completed','failed')
            AND EXISTS (SELECT 1 FROM originated o WHERE o.goal=g.id)
            ORDER BY g.deadline DESC,g.id LIMIT 4""",(goal,now)))
        entries=[]
        for index,row in enumerate(rows[:3]):
            value=row["objective"]
            if _safe("observation",value):
                label=objective_text(value)
                entries.append((index,dict(text=label) if label==value else dict(text=label,excerpt=True)))
        packed,_=pack(entries,budget=1200)
        if packed:
            status["active_objectives"]=[body for _,body in packed]
        if len(packed)<len(rows):
            status["more_active_work"]=True
    return status


def _activity_text(status):
    return ("\nCurrent own local activity: "+encode(status)) if status else ""


ALLOWANCE_GUIDE=" Own allowance: rolling 24h before new request; null=no local cap, provider limits unknown. Keep private."


def self_status_text(db,actor,now,goal="",*,allowance=None,starting=False):
    status=self_status(db,actor,now,goal,starting=starting)
    if status and allowance:
        status["allowance"]=allowance
    return _activity_text(status)


IDLE_ACTIVITY=_activity_text(dict(source="actor_local_activity",status="idle"))


def activity_change(current,previous=IDLE_ACTIVITY):
    """A fresh context has no active work. Ongoing sessions still see work ending."""
    return current if current!=previous else ""


def excerpted(rows):
    """An admitted source view is already shorter than its exact local record."""
    return any(isinstance(row,dict) and row.get("excerpt") is True for row in rows)


def with_history_hint(instructions, incomplete, *, context=""):
    """Share one instruction across bounded views, preserving their evidence."""
    # Nested guidance starts on a new line. Newlines in JSON evidence are
    # escaped, so a quotation of the same words cannot suppress the hint.
    line="\n"+HISTORY_HINT
    if incomplete and HISTORY_HINT not in instructions and line not in context:
        instructions+=line
    return instructions+context


class LocalPin(NamedTuple):
    """An actor-local result, its shared observations and its local receipt stamps."""
    stamp: str
    parents: tuple
    studio_reads: tuple = ()
    retained: tuple = ()


def source(ident):
    # Work uses the existing opaque goal ID. All other automatic entries
    # use a qualified source prefix.
    return "work" if ident.startswith(("model:", "effect:")) else ident.partition(":")[0] if ":" in ident else "work"


def families(pins):
    kinds=set()
    for key,pin in pins.items():
        if not isinstance(pin,LocalPin) or source(key) in PRIVATE:
            kinds.add(source(key))
        if isinstance(pin,LocalPin):
            kinds.update(source(parent) for parent,_ in pin.parents)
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


def private_pin(db,agent,approved,ident,*,authored=False,origins=None,record=None):
    """Reopen a local result and its sources in the same private snapshot."""
    from . import agent_recall
    reads={}
    stamp,parents=agent_recall.context_evidence(db,ident,agent,authored=authored,origins=origins,
                                                studio_reads=reads)
    if not stamp:
        return None
    evidence=attention.open_ids(db,agent,parents) if parents else ()
    if len(evidence)!=len(parents):
        return None
    active=[]
    retained=[]
    for row in evidence:
        body=row["body"]
        if body.get("withheld"):
            return None
        # A correction is part of the original's history. It cannot support
        # current context or a conclusion that cites the superseded source.
        if attention.stale(body) and (row["id"]!=ident or not record or
                any(record.get(k)!=body.get(k) for k in ("superseded","superseded_sources"))):
            return None
        proof=(row["id"],row["body_stamp"])
        # A retained local receipt has the same lifetime whether opened by
        # its own ID or through a conclusion. Neither opens a connection.
        if (not row["pending"] and row["source"] not in SHARED
                and not attention._active(db,agent,row["scope"],row["source"])):
            retained.append(proof)
        elif row["source"] in approved:
            active.append(proof)
        else:
            return None
    return LocalPin(stamp,tuple(active),tuple(sorted(reads.items())),tuple(retained))


def recall_pin(db,agent,approved,item):
    """Direct records keep their exact stamp. A private result or a retained
    citation outside the active sources must also prove its local evidence.
    """
    from . import agent_recall
    kind=item["source"]
    if kind not in PRIVATE and kind not in attention.SOURCES:
        return agent_recall.record_pin(db,item["id"],agent)
    pin=private_pin(db,agent,approved,item["id"],record=item)
    # A current source of the same kind can belong to a different account.
    # Keep a retained proof whenever this particular receipt is inactive.
    if pin and kind in attention.SOURCES and not pin.retained:
        return pin.stamp
    return pin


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


def _personal(db,agent,approved,exclude,origins,skipped,positions=None):
    if not any(kind in approved for kind in PRIVATE):
        return
    from . import agent_memory, agent_recall
    db=agent_recall._recall_read(db)
    if "work" in approved:
        for record,stamp in agent_recall.recent_work(db,agent,authored=True,skipped=skipped,exclude=exclude,positions=positions):
            key=record["id"]
            if key not in exclude:
                pin=private_pin(db,agent,approved,key,authored=True,origins=origins)
                if pin and pin.stamp==stamp:
                    yield record,pin
    if "reflection" in approved:
        admitted=0
        for card in agent_memory.recent_reflections(db,limit=3,exclude=exclude):
            view=card["view"]
            key=view["source_id"]
            if pin:=private_pin(db,agent,approved,key,origins=origins):
                if admitted==2:
                    skipped[key]=pin.stamp
                    continue
                admitted+=1
                record=dict(id=key,source="reflection",audience=view["audience"],at=view["at"],
                            text=view["topic"]+"\n"+view["thought"],tentative=True,
                            provenance=view["provenance"])
                if "recalled_provenance" in view:
                    record["recalled_provenance"]=view["recalled_provenance"]
                if positions is not None:
                    positions[key]=card["position"]
                yield record,pin


def projected_ids(cards, *, complete_only=False):
    """A reminder excerpt still leaves room for the current original."""
    return {key for card in cards for view in (card["view"], *card["view"].get("sources", ()))
            if (key := view.get("source_id") or view.get("id"))
            and not (complete_only and view.get("excerpt"))}


def without_presented(card, presented):
    """A presented source is not the independent reflection that cites it."""
    view=card["view"]
    if view["source_id"] in presented:
        return None
    if details:=view.get("sources"):
        visible=[item for item in details if item["id"] not in presented]
        if len(visible)!=len(details):
            view=dict(view)
            if visible:
                view["sources"]=visible
            else:
                view.pop("sources")
            return dict(card,view=view)
    return card


def payload(item):
    """Keep the original source labels and evidence, without reply controls."""
    return {k:v for k,v in item["body"].items() if k not in ("reply_allowed","reply_purpose")}


def _excerpt(text):
    """Keep both ends of long prose with a visible gap. Never cut a word or a byte."""
    from . import client_terms
    if not isinstance(text,str) or len(text.encode())<=512:
        return None
    def edge(part,first):
        lines=list(client_terms._sentences(part))
        if len(lines)>1:
            return part.removesuffix(lines[-1]).rstrip() if first else part.removeprefix(lines[0]).lstrip()
        words=part.rsplit(None,1) if first else part.split(None,1)
        if len(words)==2:
            return words[0] if first else words[1]
        # Some writing systems separate sentences with punctuation alone.
        cuts=[i+1 for i,c in enumerate(part) if category(c)=="Po" and not c.isascii()]
        return (part[:cuts[-1]] if first else part[cuts[0]:]) if cuts else ""
    raw=text.encode()
    start=edge(raw[:256].decode(errors="ignore"),True)
    end=edge(raw[-256:].decode(errors="ignore"),False)
    if start and end:
        return start+" … "+end


def objective_text(value):
    """Use the same source label for active work and saved checkpoints."""
    budget=512
    raw=value.encode()
    if len(raw)<=budget:
        return value
    from .agent_store import task_title
    value=task_title(value)
    raw=value.encode()
    if len(raw)<=budget:
        return value
    excerpt=_excerpt(value)
    if excerpt and len(excerpt.encode())<=budget:
        return excerpt
    # Labels need not have word boundaries. Keep both ends, dropping only
    # incomplete UTF-8 characters at the visible gap.
    gap=" … "
    edge=(budget-len(gap.encode()))//2
    return raw[:edge].decode(errors="ignore").rstrip()+gap+raw[-edge:].decode(errors="ignore").lstrip()


_CHAT_HISTORY_FIELDS={"_chat_event","_chat_source","_chat_complete"}


def call_input(row):
    """Project a local call history row onto its actual provider input."""
    return ({k:v for k,v in row.items() if k not in _CHAT_HISTORY_FIELDS}
            if isinstance(row,dict) and _CHAT_HISTORY_FIELDS.intersection(row) else row)


def _short(value):
    if isinstance(value,dict):
        # Keep sender, audience, timing and the exact reference together.
        if excerpt:=_excerpt(value.get("text")):
            return dict(value,text=excerpt,excerpt=True)
    elif isinstance(value,(tuple,list)) and len(value)==1:
        row=value[0]
        # History exchanges are atomic. No tool inputs, private results,
        # screen frames or pending direct messages become ordinary prose.
        if (isinstance(row,dict) and "_chat_event" not in row
                and call_input(row).keys()=={"role","content"} and row["role"] in ("user","assistant")
                and (excerpt:=_excerpt(row["content"]))):
            short=dict(row,content=excerpt)
            # A shortened passage is not the complete original source.
            short.pop("_chat_complete",None)
            return [short]


def _cost(value):
    # Call history groups are flattened into the same input array. Count
    # one separator per row, without charging for their internal brackets.
    if isinstance(value,(tuple,list)):
        return len(encode([call_input(row) for row in value]).encode())-1 if value else 0
    return len(encode(value).encode())+1


def pack(entries,*,budget=3600,limit=None,keep_first=False,fits=None):
    """Pack model views in priority order, keeping original handles for replay."""
    entries=list(entries)
    sizes=[_cost(value) for _,value in entries]
    # The first byte and the per-entry separators cover both array brackets.
    if (sum(sizes)+1<=budget and (limit is None or len(entries)<=limit)
            and (fits is None or fits(tuple(value for _,value in entries)))):
        return entries,False
    available=budget-1
    selected={}
    for index,(_,value) in enumerate(entries):
        if limit is not None and len(selected)>=limit:
            break
        if index==0 and keep_first:
            selected[index]=value
            available-=sizes[index]
            continue
        size=sizes[index]
        short=_short(value)
        if short and (short_size:=_cost(short))<size:
            value,size=short,short_size
        if size<=available and (fits is None or fits((*selected.values(),value))):
            selected[index]=value
            available-=size
    # Restore full passages where they fit. Skipped records do not take a
    # slot and excerpts never replace the originals in the agent's history.
    result=[]
    for index,value in selected.items():
        handle,original=entries[index]
        if value is not original:
            extra=sizes[index]-_cost(value)
            if extra<=available and (fits is None or fits(tuple((selected | {index:original}).values()))):
                value=selected[index]=original
                available-=extra
        result.append((handle,value))
    return result,True


def _fit_reminders(db, reminders, fresh):
    """Keep explicit inputs and fit whole ranked lessons around current observations."""
    from . import agent_history, agent_memory, agent_recall
    used = set(fresh)
    ranked = {}
    for i, card in enumerate(reminders):
        evidence = agent_recall._ContextMemo(reminders=True)
        current = agent_memory._valid(db, card["origins"], evidence)
        if card.get("key"):
            ranked[i] = evidence.references() if current else None
        else:
            # An explicit history page or pinned note is part of the request.
            used.update(evidence.references())
    keep = []
    for i, card in enumerate(reminders):
        if i in ranked:
            needed = ranked[i]
            if needed is None or len(used.union(needed)) > agent_history.MAX_REFERENCES:
                continue
            used.update(needed)
        keep.append(card)
    return keep, used


def recent(db,agent,approved,*,limit=12,exclude_ticket=None,exclude=(),exclude_events=(),
           prompt_ids=(), reminders=None, selected_thread=None):
    """Return original rows in packing priority and whether this view may be incomplete.

    Look back one extra page per source so a busy thread cannot consume the
    whole candidate window. Older records outside that page require explicit
    recall. Callers pack the combined view and present rows chronologically.
    Narrow any draft reminders before numbering cards and binding the receipt.
    """
    if type(limit) is not int or not 1<=limit<=128:
        raise ValueError("Choose a bounded history count.")
    # Reserve space for bounded evidence already in the prompt. A live
    # session's seen IDs may grow throughout the call and only filter rows.
    depth=min(128,2*limit+len(exclude_events)+len(prompt_ids))
    ordinary=[kind for kind in approved if kind in attention.SOURCES]
    rows=attention.observations(db,agent,ordinary,limit=depth,per_source=True,exclude_ticket=exclude_ticket)
    # A deliberate exact source read may see older local records even when
    # another conversation occupies the ordinary global recency window.
    focused=[]
    if selected_thread:
        focused=attention.thread_observations(db,agent,ordinary,*selected_thread,limit=depth)
        existing={item['id'] for item in rows}
        rows.extend(item for item in focused if item['id'] not in existing)
    origins={}
    skipped={}
    excluded=set(prompt_ids).union(exclude or ())
    # Private adapters already return newest first within each source.
    # Preserve their order on same-second ties without ordering opaque IDs.
    positions={}
    for index,(record,pin) in enumerate(_personal(db,agent,approved,excluded,origins,skipped,positions)):
        rows.append(dict(id=record["id"],source=record["source"],source_id=record["id"],local_order=-index,
                         position=positions.get(record["id"],0),observed=record["at"],body=record,body_stamp=pin))
    # Each adapter reads its own bounded page. A full page can hide older
    # observations even when none of its rows can enter the current prompt.
    counts=Counter(item["source"] for item in rows)
    omitted=any(count>=depth for count in counts.values())
    seen=set()
    latest=[]
    rest=[]
    def eligible(item):
        return (item["id"] not in excluded and not (
            item["source"] in ("studio_chat","studio_callbacks") and item["source_id"] in exclude_events)
            and not item["body"].get("withheld") and not attention.stale(item["body"]))
    # Prefer only the first eligible selected-source observation; keep every
    # other record in ordinary chronological order and the existing budget.
    focus=next((item for item in sorted(focused,key=attention._chronological,reverse=True)
                if eligible(item) and pack([(item,payload(item))])[0]),None)
    ordered_rows=sorted(rows,key=lambda item:(bool(focus and item["id"]==focus["id"]),
                                              attention._chronological(item)),reverse=True)
    for item in ordered_rows:
        if not eligible(item):
            continue
        body=item["body"]
        # Records already put away by the agent age out with the ordinary
        # window. Personal results have no inbox disposition.
        if len(latest)+len(rest)>=limit and item.get('pending') is False:
            omitted=True
            continue
        # A record that cannot fit even alone, including its labels and any
        # safe excerpt, must not consume a thread slot or receipt budget.
        if not pack([(item,payload(item))])[0]:
            omitted=True
            continue
        # Adapters without a stable thread key are represented by source.
        key=(item["source"],body.get("thread"))
        if key in seen:
            rest.append(item)
        else:
            seen.add(key)
            latest.append(item)
    # A short summary may need many original records to be reopened.
    # Budget distinct inputs before inference, while a skipped item can
    # still be offered through ordinary history. Never trim its evidence.
    from . import agent_history
    # Preserve one ordinary recent observation per distinct conversation
    # before extra records from any one source, including the selected one.
    ordered = latest + rest
    selected, used = [], set()
    # Leave space for the observations themselves. In a busy second a
    # previous summary can sort before the new messages it never saw.
    for item in ordered[:limit]:
        if item["id"] not in origins and len(used) < agent_history.MAX_REFERENCES:
            used.add(item["id"])
    projected = set()
    if reminders:
        kept, used = _fit_reminders(db, reminders, used)
        omitted |= len(kept) < len(reminders)
        reminders[:] = kept
        projected = projected_ids(kept, complete_only=True)
    for item in ordered:
        if item["id"] in projected:
            continue
        if len(selected) == limit:
            omitted = True
            break
        key = item["id"]
        needed = origins.get(key, (key,))
        if len(used.union(needed)) > agent_history.MAX_REFERENCES:
            omitted = True
            continue
        selected.append(item)
        used.update(needed)
    # A missing preview indicates a gap only if this turn could have read
    # the original. It never consumes a prompt slot or a receipt.
    if not omitted:
        for key,stamp in skipped.items():
            if key in excluded or key in projected:
                continue
            pin=private_pin(db,agent,approved,key,authored=source(key)=="work")
            if pin and pin.stamp==stamp:
                omitted=True
                break
    return selected, omitted
