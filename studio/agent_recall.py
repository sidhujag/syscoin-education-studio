"""Extractive lookup for one private personal store, with no Studio access."""
import base64
import binascii
import heapq
import json
import re
import unicodedata

from . import agent_store, client_terms


_BUDGET = 9000
_FIELD = 1000
_RANKING = 6
_IDENTIFIER_RANKING = 5
_NOTE_STOPS = "。！？।॥؟"
_NOTE_TERMINATORS = re.compile(rf"[{_NOTE_STOPS}]+")
# Match explicit credential assignments, including those shorter than the
# general text validator's minimum. A discussion of private work is allowed.
_CREDENTIAL = re.compile(
    r"""\b(?:password|passphrase|api[ _-]?key|client[ _-]?secret|(?:access|auth|refresh)[ _-]?token)"""
    r"""["']?\s*[:=]\s*\S""", re.I)


def _local_goals(db, *, exact=False, within=None):
    # Only project eligible goal text out of SQLite. An ordinary operator retry
    # can have an operation ID. Mail before the reservation marker used mail:.
    exclusions = {
        "reserved_goals": "",
        "goal_collaboration": "workspace!=''",
        "goal_operations": "operation LIKE 'mail:%'",
    }
    sources = [("originated","goal",""),
               ("selected","ref","kind='result' AND state IN ('withdrawing','withdrawn')")]
    for name, condition in exclusions.items():
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone():
            sources.append((name,"goal",condition))
    def operand(table, field, condition):
        where=[condition] if condition else []
        if exact:
            # Correlate each indexed operand, not the materialized EXCEPT
            # result. Exact ID sets may come from a JSON list rather than a
            # constant, so the planner cannot always push down an outer filter.
            where.append(f"{field}=g.id")
        elif within is not None and table=="originated":
            # Restrict the positive set once; exclusions still run as one
            # set operation, not repeated scans for each selected goal.
            where.append(f"{field} IN ({within})")
        return f"SELECT {field} FROM {table}"+(" WHERE "+" AND ".join(where) if where else "")
    return " EXCEPT ".join(operand(*source) for source in sources)


def _iteration(db, goal):
    """Original private text/pure-work loop, not a release or a reserved turn."""
    from . import agent_iterative, agent_outcomes
    saved = agent_iterative.policy(db, goal)
    if not saved:
        return
    row = db.execute(f"""SELECT g.*,p.actor,p.identity FROM goals g CROSS JOIN person p
        WHERE g.id=? AND g.context='private' AND g.memories='[]'
        AND g.id IN ({_local_goals(db, exact=True)})""", (goal,)).fetchone()
    if not row:
        return
    config = json.loads(saved["config"])
    if (config["identity"] != row["identity"] or config.get("assignment") or config.get("local_attention")
            or config.get("owned_actions") or config.get("public_actions") or config.get("studio_actions")
            or agent_outcomes.installed(db) and db.execute(
                "SELECT 1 FROM agent_model_trials WHERE goal=?", (goal,)).fetchone()):
        return
    # This is a whole-goal boundary. A temporarily unavailable paid or
    # releasable capability must not allow private reminders into a note
    # that a later turn can use as its operation argument.
    if (db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_public_scopes'").fetchone()
            and db.execute("SELECT 1 FROM agent_public_scopes WHERE goal=?", (goal,)).fetchone()
            or db.execute("""SELECT 1 FROM checkpoints WHERE goal=? AND json_valid(value)
                AND json_extract(value,'$.tool_plan.owned') IS NOT NULL""", (goal,)).fetchone()):
        return
    return row, saved, config


def iteration_current(db, goal):
    """Offer optional memory only on an eligible ordinary private model step."""
    item = _iteration(db, goal)
    return bool(item and item[0]["phase"] == "iterate")


def iteration_receipt(db, goal, memo=None):
    """Pin only the exact own completed terminal answer, never an intermediate."""
    from . import agent_history
    memo = {} if memo is None else memo
    if goal not in memo:
        if len(memo) >= agent_history.MAX_REFERENCES:
            return None
        memo[goal] = None  # Reject cycles and share validation of repeated sources.
        memo[goal] = _iteration_receipt(db,goal,memo)
    return memo[goal]


def _iteration_receipt(db, goal, memo):
    from . import agent_local, agent_memory, agent_outcomes, client_expenses
    try:
        if not agent_outcomes.installed(db):
            return
        item = _iteration(db, goal)
        if not item:
            return
        row, saved, config = item
        if (row["state"] != "completed" or row["phase"] != "done" or not 1 <= row["step"] <= config["steps"]
                or not _safe(goal, row["objective"], row["brief"], row["result"])):
            return
        step = row["step"] - 1
        key = agent_local.decision_key(row["identity"], goal, step)
        checkpoint = db.execute("""SELECT value,receipt FROM checkpoints
            WHERE goal=? AND step=? AND phase='iterate'""", (goal, step)).fetchone()
        if not checkpoint:
            return
        run = db.execute("""SELECT r.* FROM agent_model_runs r
            JOIN agent_model_steps s ON s.actor=r.actor AND s.usage_ref=r.usage_ref
            WHERE r.actor=? AND r.request_id=? AND s.goal=? AND s.task='iteration'""",
            (row["actor"], key, goal)).fetchone()
        if not run:
            return
        value, usage = json.loads(checkpoint["value"]), json.loads(checkpoint["receipt"])
        proposal = json.loads(run["proposed"] or "null")
        if (run["state"] != "completed" or run["kind"] != "ordinary" or run["scope"] != "private"
                or run["delegate"] or run["check_id"] or run["plan_digest"] or run["payer"] != config["payer"]
                or run["objective"] != client_expenses.objective_id(row["objective"])
                or run["route"] != saved["route"] or run["effort"] != saved["effort"]
                or run["route"] not in config["routes"]
                or not isinstance(proposal,dict) or set(proposal) != {"action","next"}
                or proposal["action"] != "answer" or value != dict(proposal,text=run["text"])
                or run["text"] != row["result"] or not run["text"]
                or any(usage.get(k)!=run[k] for k in ("route","effort","usage_ref"))):
            return
        lineage=agent_memory.iteration_context(db,goal,row["step"],memo=memo)
        if lineage is None:
            return
        # Billing can be reconciled later without rewriting the observation.
        # Keep the completed action, provider route and exact local content.
        return agent_store.digest([row["identity"],row["actor"],goal,step,
                    row["objective"],row["brief"],row["arguments"],value,key,run["digest"],run["usage_ref"],
                    run["route"],run["effort"],run["payer"],lineage["pins"]])
    except (KeyError,IndexError,TypeError,ValueError):
        return


def _practice(db, local, args=()):
    # A practice note can repeat an assigned objective. Require the originating
    # personal exercise as well as its still-active private tool version.
    live = {(key, version, digest) for key, version, digest in db.execute("""
        SELECT t.id,v.version,v.digest FROM agent_tools t JOIN agent_tool_versions v
        ON v.tool=t.id AND v.version=t.personal JOIN person p ON p.actor=t.author
        WHERE t.shared=0 AND v.origin IN ('authored','examples-v1')
        AND v.state IN ('private','pending','checked') AND NOT EXISTS (
            SELECT 1 FROM selected s WHERE s.kind='tool' AND s.ref=t.id AND s.version=v.version
            AND s.state IN ('withdrawing','withdrawn'))""")}
    lessons, plans = set(), {}
    if live:
        for goal, phase, action, key, version, digest in db.execute(f"""
                SELECT goal,phase,coalesce(json_extract(value,'$.decision'),json_extract(value,'$.action')),
                    json_extract(value,CASE phase WHEN 'learn' THEN '$.id' ELSE '$.tool.id' END),
                    json_extract(value,CASE phase WHEN 'learn' THEN '$.version' ELSE '$.tool.version' END),
                    json_extract(value,CASE phase WHEN 'learn' THEN '$.digest' ELSE '$.tool.digest' END)
                FROM checkpoints WHERE phase IN ('learn','plan','decision') AND json_valid(value)
                AND goal IN ({local}) ORDER BY rowid""", args):
            current = (key, version, digest) in live
            if phase != "learn":
                plans[goal] = current
            if current and action in ("author", "revise"):
                lessons.add(agent_store.digest([key, version]))
    return lessons, plans


def _safe(key, *fields):
    try:
        agent_store.identifier(key)
        for value in fields:
            agent_store.text(value, 64000, empty=True)
    except ValueError:
        return False
    return not any("join1_" in part or _CREDENTIAL.search(part) for part in (key, *fields))


def observation_text(item):
    """Only the same screened attribution and visible prose for lookup or recall."""
    body=item["body"]
    if body.get("withheld"):
        return ""
    label=body.get("name") or body.get("role") or ""
    if body.get("speech"):
        label+=f" [{body['speech']}]"
    line="\n".join(str(v) for v in (label,body.get("title"),body.get("text")) if v)
    if values:=body.get("coordination",{}).get("facts",{}).get("values"):
        line+="\n"+agent_store.encode(values)
    if "card_data" in body:
        line+="\n"+agent_store.encode(body["card_data"])
        if body.get("card_actions"):
            line+="\n"+agent_store.encode(body["card_actions"])
    elif body.get("attachment"):
        line+="\n"+agent_store.encode(body["attachment"])
    return line if line and _safe("observation",line) else ""


def _sources(db, query, limit, agent=None, *, include_observations=True, include_reflections=True,memo=None,only=None):
    from . import agent_observation_turn as attention, agent_memory
    # A previously selected page names exact local IDs. Reopen only those
    # records, including any original note dependencies of a work result.
    native=None if only is None else sorted(key for key in only
        if key.partition(":")[0] not in {*attention.SOURCES,"reflection"})
    local = (_local_goals(db,within="SELECT value FROM json_each(?)" if native is not None else None)
             if native is None or native else None)
    practice = None
    def practices(*, plans=False):
        nonlocal practice
        if practice is None:
            # Notes are visited before completed work and may need provenance
            # from another goal. An exact plan alone needs only selected goals.
            exact = native is not None and plans
            practice = (_practice(db,local if native is None or exact else _local_goals(db),
                                  (agent_store.encode(native),) if exact else ())
                        if local is not None else (set(),{}))
        return practice
    notes = set()
    note_filter="" if native is None else """ AND (m.id IN (SELECT value FROM json_each(?))
        OR m.id IN (SELECT j.value FROM goals g,json_each(g.memories) j
                    WHERE g.id IN (SELECT value FROM json_each(?))))"""
    args=() if native is None else (agent_store.encode(native),)*2
    # For a history search, load the withdrawn memory IDs once rather than
    # scanning the selection ledger for every note. The stored refs are
    # non-null. Keep exact opens on their short-circuiting receipt lookup.
    withdrawn = "s.state IN ('withdrawing','withdrawn')"
    current = (f"m.id NOT IN (SELECT s.ref FROM selected s WHERE s.kind='memory' AND {withdrawn})"
               if native is None else
               f"NOT EXISTS (SELECT 1 FROM selected s WHERE s.kind='memory' AND s.ref=m.id AND {withdrawn})")
    for order, key, text, origin, at in db.execute("""
            SELECT rowid,id,text,provenance,created FROM memories m WHERE """+current+note_filter,args):
        if not _safe(key, text):
            continue
        if origin == "personal":
            source = "note"
        elif re.fullmatch(r"personal-note:[1-9][0-9]*", origin):
            # Migration accepts only explicitly selected, unlinked notes and
            # reflections by this author. It does not preserve their subtype.
            source = "transferred note"
        elif origin == "local practice" and key in practices()[0]:
            source = "practice"
        else:
            continue
        notes.add(key)
        if only is None or key in only:
            yield key, source, at, order, (text,), {}

    # One source-typed local timeline. The observation adapter rechecks
    # current placement/mailbox ownership and original source projection.
    # This explicit local read does not grant automatic model attention,
    # disposition, external reply or authority to reopen a private resource.
    from types import SimpleNamespace
    if agent is None:
        identity,actor=db.execute("SELECT identity,actor FROM person").fetchone()
        agent=SimpleNamespace(identity=identity,actor=actor,path=None)
    if include_observations:
        ids=[] if only is None else sorted(key for key in only if key.partition(":")[0] in attention.SOURCES)
        items=(attention.iter_observations(db,agent,list(attention.SOURCES),retained=None) if only is None
               else attention.open_ids(db,agent,ids) if ids else ())
        for item in items:
            body=item["body"]
            if not (line:=observation_text(item)):
                continue
            at=body.get("at",item["observed"])
            if type(at) is not int:
                continue
            meta=dict(pending=item["pending"],audience=body.get("audience","private"))
            meta.update({k:body[k] for k in ("speech","timing","direction","delivery","claimed_sender") if k in body})
            if body.get("superseded"):
                meta["superseded"]=True
            yield item["id"],item["source"],at,item["source_id"],(line,),meta

    # A reflection is a fallible interpretation, not a replay of the original.
    # Owner-response-specific memories stay in their own revalidated live
    # conversation context, never reopened as an offline fact.
    if include_reflections and agent_memory._present(db):
        views=agent_memory._perspectives(db,"personal")
        # Each independent ranked source has its own bounded lineage.
        # Preserve an explicit memo only for an exact nested source lookup.
        ids=[] if only is None else sorted(key.removeprefix("reflection:") for key in only if key.startswith("reflection:"))
        where="" if only is None else " AND id IN (SELECT value FROM json_each(?))"
        for row in db.execute("SELECT rowid,* FROM agent_insights WHERE scope='personal'"+where,
                              () if only is None else (agent_store.encode(ids),)):
            if record:=agent_memory._reflection_record(db,row,views,memo):
                id,source,at,line=(record.pop(k) for k in ("id","source","at","text"))
                yield id,source,at,row["rowid"],(line,),record

    if local is None:
        return
    for order, key, question, brief, result, inputs, phase, at in db.execute(f"""
            SELECT c.rowid,g.id,g.objective,g.brief,g.result,g.memories,c.phase,c.recorded
            FROM goals g JOIN checkpoints c ON c.goal=g.id AND c.step=g.step-1
            WHERE g.id IN ({local}) AND g.state='completed' AND g.phase='done'
            AND c.phase IN ('answer','decision','summarize','iterate')""",
            () if native is None else (agent_store.encode(native),)):
        if (phase == "summarize" and not practices(plans=True)[1].get(key)
                or phase == "iterate" and not iteration_receipt(db,key,memo)):
            continue
        if not _safe(key, question, brief, result) or not set(json.loads(inputs)) <= notes:
            continue
        yield key, "work", at, order, (question, "" if brief == result else brief, result), {}


def _terms(text):
    return set(client_terms._terms(text))


def _score(fields, terms, identifiers=(), *, soft=(), attribution=""):
    return client_terms._match_score(" ".join((attribution, *fields)),terms,identifiers,soft)


def _note_sentences(text):
    """Keep each adjacent terminator and Unicode closing punctuation with its sentence."""
    start = 0
    for match in _NOTE_TERMINATORS.finditer(text):
        end = match.end()
        # ASCII neutral quotes are Po, unlike Unicode final/closing punctuation.
        while end < len(text) and (text[end] in "\"'" or unicodedata.category(text[end]) in ("Pe", "Pf")):
            end += 1
        yield text[start:end]
        start = end
    if start < len(text):
        yield text[start:]


def _snippet(text, terms, identifiers=(), *, soft=(), direct_note=False, legacy_excerpt=False):
    if len(text.encode()) <= _FIELD:
        return text
    # Keep qualifications, abbreviations, signs and quantities intact. Include
    # adjacent sentences, especially short amendments following a matched fact.
    parts = [s.strip() for line in text.splitlines() for s in client_terms._sentences(line) if s.strip()]
    excerpt = _excerpt(parts, terms, identifiers, soft)
    if (direct_note and (not excerpt or (identifiers or soft) and not legacy_excerpt)
            and any(stop in text for stop in _NOTE_STOPS)):
        # Skipping an oversized paragraph can leave a weaker line. Compare
        # complete, readable excerpts and keep the original on ties.
        parts = [piece.strip() for part in parts for piece in _note_sentences(part) if piece.strip()]
        candidate = _excerpt(parts, terms, identifiers, soft)
        if not excerpt or (client_terms._match_score(candidate, terms, identifiers, soft)
                           > client_terms._match_score(excerpt, terms, identifiers, soft)):
            excerpt = candidate
    # A direct note may still contain readable, relevant complete sentences
    # when its ordinary strongest sentence exceeds the field bound.
    if not excerpt and direct_note and terms and not (identifiers or soft):
        candidate = _excerpt(parts, terms, readable=True)
        if client_terms._match_score(candidate, terms):
            return candidate
    return excerpt


def _excerpt(parts, terms, identifiers=(), soft=(), *, readable=False):
    if not parts:
        return ""
    # A spelling hint must not displace readable evidence with a sentence
    # that cannot fit. Older receipts keep their original sentence choice.
    candidates=(n for n,part in enumerate(parts) if not (identifiers or soft or readable) or len(part.encode())<=_FIELD)
    i = max(candidates, key=lambda n: (client_terms._match_score(parts[n],terms,identifiers,soft), n),default=None)
    if i is None:
        return ""
    excerpt = parts[i]
    if len(excerpt.encode()) > _FIELD:
        return ""
    for span in parts[i+1:]:
        if len((excerpt + " " + span).encode()) > _FIELD:
            break
        excerpt += " " + span
    for span in reversed(parts[:i]):
        if len((span + " " + excerpt).encode()) > _FIELD:
            break
        excerpt = span + " " + excerpt
    return excerpt


def _snippets(source, fields, terms, identifiers=(), *, soft=(), legacy_excerpt=False):
    direct = source in ("note", "transferred note")
    return tuple(_snippet(field, terms, identifiers=identifiers, soft=soft, direct_note=direct,
                          legacy_excerpt=legacy_excerpt) for field in fields)


def _literal_window(text,terms,*,normalized=True):
    # An indivisible long sentence is still a memory. When sentence selection
    # cannot return usable evidence, keep a bounded literal window, labelled
    # as an excerpt; exact source continuation can recover the rest.
    if not terms:
        return text[:_FIELD].encode()[:_FIELD].decode(errors="ignore")
    words=client_terms._normalized(text) if normalized else text
    for match in client_terms._WORD.finditer(words):
        tokens=(match.group(),) if normalized else client_terms._words(match.group())
        if not terms.intersection(tokens):
            continue
        start=match.start()
        if normalized and not text.isascii():
            # Folding can expand a character or remove a combining mark.
            # Count the same projection to locate the original source span.
            offset=0
            for i,char in enumerate(text):
                offset+=len(client_terms._normalized(char))
                if offset>start:
                    start=i
                    break
        left=text[:start].encode()[-_FIELD//3:].decode(errors="ignore")
        return (left+text[start:]).encode()[:_FIELD].decode(errors="ignore")
    return ""


def _ranked_parts(source,fields,terms,identifiers,soft,meta,*,legacy_excerpt=False):
    parts=_snippets(source,fields,terms,identifiers,soft=soft,legacy_excerpt=legacy_excerpt)
    attribution=meta.get("claimed_sender","") if terms else ""
    if any(parts) and (not terms or _score(parts,terms,identifiers,soft=soft,attribution=attribution)):
        return parts,False
    # Preserve version 6 receipts when another word already yielded a
    # readable window. Recover a missing match using the scorer's tokens.
    windows=tuple(_literal_window(field,terms,normalized=False) for field in fields)
    if terms and (not any(windows) or not _score(windows,terms,identifiers,soft=soft,attribution=attribution)):
        windows=tuple(_literal_window(field,terms) for field in fields)
    return windows,True


def _record(key, source, at, parts, meta):
    if source == "work":
        labels = ("Question", "Evidence", "Answer")
        text = "\n".join(f"{name}\n{part}" for name, part in zip(labels, parts) if part)
    else:
        text = parts[0]
    return dict(id=key, source=source, at=at, text=text, **meta)


def open_local_record(db,ident,memo=None):
    """Exact note, work or reflection lookup, with the same local authority."""
    from . import agent_memory
    if not isinstance(ident,str):
        return None
    if ident.startswith("reflection:"):
        return agent_memory.open_reflection(db,ident,memo=memo)
    for key,source,at,_,parts,meta in _sources(db,"",1,include_observations=False,include_reflections=False,memo=memo,only={ident}):
        if key==ident:
            return _record(key,source,at,parts,meta)


SELECTION_SCHEMA=dict(type="object",properties=dict(
    query=dict(type="string"),cursor=dict(type="string"),
    open=dict(type="array",items=dict(type="string"))),
    required=["query","cursor","open"],additionalProperties=False)
READ_GUIDE=(" For local memory, choose a topic (empty means recent timeline), "
            "a cursor returned for that same topic, or exact source/parent link IDs in open. "
            "Use an empty query when opening links. To continue a long record or batch, keep the same open IDs and its returned cursor. "
            "A range is a partial source, not a new memory: text characters followed by ordered source links. "
            "This reads only your own current private "
            "memory; no network, provider mailbox request, or automatic disclosure.")


def selection(value):
    """One read-only local history selector. Never a signed Studio request."""
    if (type(value)is not dict or set(value)!={"query","cursor","open"}
            or not isinstance(value["query"],str) or len(value["query"])>200
            or not isinstance(value["cursor"],str) or len(value["cursor"])>900
            or not isinstance(value["open"],list) or len(value["open"])>4
            or any(not isinstance(k,str) or not 0<len(k)<=128 for k in value["open"])
            or len(set(value["open"]))!=len(value["open"])
            or value["open"] and (value["query"] or value["cursor"] and not value["cursor"].startswith("record1_"))
            or not value["open"] and value["cursor"].startswith("record1_")):
        raise ValueError("Choose a local topic/page or distinct exact source links.")
    if not _safe("history",value["query"]):
        raise ValueError("Keep credentials out of history selectors.")
    return value


def _actor(db):
    from types import SimpleNamespace
    identity,actor=db.execute("SELECT identity,actor FROM person").fetchone()
    return SimpleNamespace(identity=identity,actor=actor,path=None)


def exact_record(db,ident,agent=None,memo=None):
    """Exact currently authorized record, with no outbound mailbox reply authority."""
    from . import agent_observation_turn as attention
    if not agent:
        agent=_actor(db)
    if ident.partition(":")[0] not in attention.SOURCES:
        raw=open_local_record(db,ident,memo)
    else:
        items=attention.open_records(db,agent,[ident])["items"]
        raw=items[0] if items else None
    if not raw:
        return None
    return {k:v for k,v in raw.items() if k not in ("reply_allowed","reply_purpose")}


# Additive derived labels are not source evidence. A page records which
# presentation fields it originally used, independently of its source stamps.
_PRESENTATION_LABELS=("direction","claimed_sender","recalled_provenance")


def _presentation_fields(record):
    if record.get("source")=="personal_mail":
        return _PRESENTATION_LABELS[:2]
    if record.get("source")=="reflection":
        return ("direction","recalled_provenance")
    return _PRESENTATION_LABELS[:1]


def _record_stamp(record):
    derived={"pending",*_presentation_fields(record)}
    return agent_store.digest({k:v for k,v in record.items() if k not in derived})


def record_evidence(db,ident,agent=None,memo=None):
    """The current exact record and its original source pin, in the same read."""
    # A malicious/corrupt circular pointer must not keep reopening itself.
    memo={("local-record",ident):None} if memo is None else memo
    try:
        if record:=exact_record(db,ident,agent,memo):
            return record,_record_stamp(record)
    except (ValueError,RecursionError):
        pass
    return None,None


def record_pin(db,ident,agent=None,memo=None):
    memo={} if memo is None else memo
    key=("local-record",ident)
    if key in memo:
        return memo[key]
    memo[key]=None
    record,pin=record_evidence(db,ident,agent,memo)
    if record is not None:
        memo[key]=pin
        memo["local-record-source",ident]=record["source"]
    return memo[key]


def record_source(db,ident,expected,memo=None):
    """Return only the source kind of the same current exact local pin."""
    memo={} if memo is None else memo
    if expected and record_pin(db,ident,memo=memo)==expected:
        return memo.get(("local-record-source",ident))


def _page_fits(page):
    return len(agent_store.encode(page).encode())<=_BUDGET


def _open_cursor(binding,index,offset,stamp):
    raw=agent_store.encode([binding,index,offset,stamp]).encode()
    return "record1_"+base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _open_before(binding,cursor,count):
    if not cursor:
        return 0,0,""
    try:
        if not re.fullmatch(r"record1_[A-Za-z0-9_-]+",cursor):
            raise ValueError
        raw=cursor[8:]
        saved,index,offset,stamp=json.loads(base64.b64decode(raw+"="*(-len(raw)%4),altchars=b"-_",validate=True))
        if (saved!=binding or type(index)is not int or not 0<=index<count
                or type(offset)is not int or offset<0 or type(stamp)is not str
                or (not re.fullmatch(r"[0-9a-f]{64}",stamp) if offset else stamp!="")
                or _open_cursor(binding,index,offset,stamp)!=cursor):
            raise ValueError
        return index,offset,stamp
    except (ValueError,TypeError,binascii.Error,UnicodeError):
        raise ValueError("Reopen the current memory source before continuing.") from None


def _open_binding(db,selector):
    return agent_store.digest([_history_binding(db,"",""),selector["open"]])


def _source_length(record):
    return len(record.get("text",""))+len(record.get("links",()))


def _source_slice(record,start,end):
    # One ordered source range: Unicode text characters, then complete
    # association records. Labels and source identity stay on every page.
    text=record.get("text","")
    size=len(text)
    links=record.get("links",())
    total=size+len(links)
    if not 0<=start<end<=total:
        raise ValueError("Check the original memory source range.")
    result=dict(record,excerpt=True,range=[start,end,total])
    if "text" in record:
        result["text"]=text[start:min(end,size)]
    if "links" in record:
        result["links"]=links[max(0,start-size):max(0,end-size)]
    return result


def _open_page(db,agent,selector,read):
    ids=selector["open"]
    binding=_open_binding(db,selector)
    start,offset,stamp=_open_before(binding,selector["cursor"],len(ids))
    result=dict(items=[],truncated=False)
    for index in range(start,len(ids)):
        ident=ids[index]
        try:
            record=read(ident)
        except ValueError:
            record=None
        if offset and (not record or _record_stamp(record)!=stamp or offset>=_source_length(record)):
            raise ValueError("A selected local memory changed.")
        if not record:
            continue
        current=_record_stamp(record)
        after=_open_cursor(binding,index+1,0,"") if index+1<len(ids) else ""
        def candidate(item,cursor):
            page=dict(items=[*result["items"],item],truncated=bool(cursor))
            if cursor:
                page["cursor"]=cursor
            return page
        length=_source_length(record)
        # A character or complete association occupies at least one byte.
        # Never allocate an overlong trial slice merely to discover its size.
        if length-offset<=_BUDGET:
            item=_source_slice(record,offset,length) if offset else record
            full=candidate(item,after)
            if _page_fits(full):
                result=full
                offset=0
                continue
        # Fit the same ordered range including escaped JSON and continuation
        # metadata, rather than guessing from raw byte count.
        lo,hi=offset+1,min(length-1,offset+_BUDGET)
        best=None
        while lo<=hi:
            end=(lo+hi)//2
            trial=candidate(_source_slice(record,offset,end),_open_cursor(binding,index,end,current))
            if _page_fits(trial):
                best=trial
                lo=end+1
            else:
                hi=end-1
        if best is not None:
            return best
        if result["items"]:
            return dict(result,truncated=True,cursor=_open_cursor(binding,index,offset,current if offset else ""))
        raise ValueError("The source metadata exceeds the local memory page.")
    # Missing later references do not leave a spurious continuation.
    result.pop("cursor",None)
    result["truncated"]=False
    return result


def model_page(db,agent,selector):
    """The selected page/open uses the same SDK history and current sources."""
    selector=selection(selector)
    if not selector["open"]:
        return page(db,selector["query"],limit=6,agent=agent,cursor=selector["cursor"])
    return _open_page(db,agent,selector,lambda key:exact_record(db,key,agent))


def _page_source_stamp(db,agent,ident):
    record=exact_record(db,ident,agent)
    if record is None:
        raise ValueError("A selected local memory is no longer available.")
    # Retaining an unchanged previously pending observation does not rewrite
    # its original content. Discard, correction or authorization loss does.
    return _record_stamp(record)


def capture_page(db,agent,selector):
    found=model_page(db,agent,selector)
    # Exact opens already returned the full current source. Ranked excerpts
    # still need their original full-source pin in the same transaction.
    view=[_record_stamp(row) for row in found["items"]]
    stamps=[_page_source_stamp(db,agent,row["id"]) if not selector["open"] or "range" in row
            else stamp for row,stamp in zip(found["items"],view)]
    pin=dict(binding=_history_binding(db,selector["query"],""),rows=[
        [row["id"],stamp] for row,stamp in zip(found["items"],stamps)],
        truncated=found["truncated"],cursor=found.get("cursor",""),
        view=agent_store.digest(view),
        labels=sorted({key for row in found["items"] for key in _presentation_fields(row) if key in row}))
    # A single page has no next cursor to record its excerpt rules.
    if not selector["open"] and any(row.get("excerpt") for row in found["items"]):
        pin["ranking"]=_RANKING
    return found,pin


def restore_page(db,agent,selector,pin,*,legacy_offer=False):
    """Read the exact selected IDs. A legacy excerpt requires the caller's whole-offer proof."""
    selection(selector)
    required={"binding","rows","truncated","cursor"}
    if (not isinstance(pin,dict) or not required<=pin.keys() or pin.keys()-required-{"view","labels","ranking"}
            or "ranking" in pin and (type(pin["ranking"]) is not int
                                     or pin["ranking"] not in (4,_IDENTIFIER_RANKING,_RANKING) or "view" not in pin)
            or pin["binding"]!=_history_binding(db,selector["query"],"")
            or type(pin["truncated"])is not bool or type(pin["cursor"])is not str
            or not isinstance(pin["rows"],list) or len(pin["rows"])>6):
        raise ValueError("Check the original local history selection.")
    # Receipts before the presentation set had only the direction label.
    # Do not add later derived metadata to an already chosen projection,
    # even if all original sources still authorize it on a fresh page.
    labels=pin.get("labels",["direction"])
    if (not isinstance(labels,list) or any(type(k) is not str or k not in _PRESENTATION_LABELS for k in labels)
            or labels!=sorted(set(labels))):
        raise ValueError("Check the original local history presentation.")
    records={}
    for item in pin["rows"]:
        if (not isinstance(item,list) or len(item)!=2 or not isinstance(item[0],str)
                or item[0] in records):
            raise ValueError("A selected local memory changed.")
        record=exact_record(db,item[0],agent)
        if not record or _record_stamp(record)!=item[1]:
            raise ValueError("A selected local memory changed.")
        records[item[0]]=record
    ids=list(records)
    if selector["open"]:
        opened=selector["open"]
        binding=_open_binding(db,selector)
        start,offset,stamp=_open_before(binding,selector["cursor"],len(opened))
        end,stop,next_stamp=(_open_before(binding,pin["cursor"],len(opened))
                              if pin["cursor"] else (len(opened),0,""))
        allowed=opened[start:end+bool(stop)]
        if [key for key in allowed if key in records]!=ids:
            raise ValueError("Check the original local history selection.")
        if ((offset and (not ids or ids[0]!=opened[start] or _record_stamp(records[ids[0]])!=stamp))
                or (stop and (not ids or ids[-1]!=opened[end] or _record_stamp(records[ids[-1]])!=next_stamp))):
            raise ValueError("A selected local memory changed.")
        # Both existing page cursors already identify any original partial
        # record. Reconstruct that range from the exact pinned source.
        by_id={}
        for index in range(start,end+bool(stop)):
            key=opened[index]
            if key not in records:
                continue
            record=records[key]
            left=offset if index==start else 0
            right=stop if index==end else _source_length(record)
            by_id[key]=_source_slice(record,left,right) if left or index==end else record
    else:
        # This is receipt recovery, not a new ranked search. An unchanged
        # full source needs no current query match, and its original order
        # was already selected. A newly saved page binds the exact excerpt.
        soft=set()
        if pin.get("ranking")==_RANKING:
            terms,identifiers,soft=client_terms._literal_query(selector["query"])
        elif "ranking" in pin:
            terms,identifiers=client_terms._query_words(selector["query"])
        else:
            terms,identifiers=_terms(selector["query"]),set()
        by_id={}
        for key,source,at,_,fields,meta in _sources(db,selector["query"],len(ids),agent,only=set(ids)):
            # Version 4 split note sentences only when the first excerpt was empty.
            if pin.get("ranking")==_RANKING:
                parts,_=_ranked_parts(source,fields,terms,identifiers,soft,meta)
            else:
                # Earlier pins selected this exact source, not a fresh query
                # match. Reconstruct only their original excerpt rules.
                parts=_snippets(source,fields,terms,identifiers,soft=soft,legacy_excerpt=pin.get("ranking")==4)
            if not any(parts):
                raise ValueError("A selected local memory changed.")
            record=_record(key,source,at,parts,meta)
            if parts!=fields:
                if "view" not in pin and selector["query"] and not legacy_offer:
                    # Direct history and mail recovery cannot prove an old
                    # query-dependent projection without its saved digest.
                    raise ValueError("Reopen the selected local excerpt.")
                record["excerpt"]=True
            by_id[key]=record
    if set(by_id)!=set(ids):
        raise ValueError("A selected local memory changed.")
    def presented(record):
        return {k:v for k,v in record.items() if k not in _presentation_fields(record) or k in labels}
    result=dict(items=[presented(by_id[key]) for key in ids],truncated=pin["truncated"])
    if "labels" in pin and sorted({k for row in result["items"] for k in _presentation_fields(row) if k in row})!=labels:
        raise ValueError("A selected local history presentation changed.")
    if pin["cursor"]:
        if not selector["open"]:
            _before(pin["binding"],pin["cursor"],legacy=True)
        result["cursor"]=pin["cursor"]
    if len(agent_store.encode(result).encode())>_BUDGET or ("view" in pin and
            agent_store.digest([_record_stamp(row) for row in result["items"]])!=pin["view"]):
        raise ValueError("A selected local memory changed.")
    return result


def encode_page_pin(pin):
    return base64.urlsafe_b64encode(agent_store.encode(pin).encode()).decode().rstrip("=")


def decode_page_pin(value):
    try:
        if len(value)>8192 or not re.fullmatch(r"[A-Za-z0-9_-]+",value):
            raise ValueError
        return json.loads(base64.b64decode(value+"="*(-len(value)%4),altchars=b"-_",validate=True))
    except (ValueError,TypeError,binascii.Error,UnicodeError):
        raise ValueError("Check the original local memory page pin.") from None


def _history_binding(db, query, exclude):
    identity,actor=db.execute("SELECT identity,actor FROM person").fetchone()
    seat=agent_store.placement(db)
    # The cursor is not authority. Refuse a page chain across changed
    # placement or mailbox generation, and recheck every source on each read.
    mail=None
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='personal_mailbox'").fetchone():
        from . import agent_mailbox
        try:
            mail=agent_mailbox._policy(db).get("permission")
        except ValueError:
            pass
    return agent_store.digest([identity,actor,list(seat) if seat else None,mail,query.strip(),exclude])


def _cursor(binding,rank,*,version=_RANKING):
    return f"mem{version}_"+base64.urlsafe_b64encode(agent_store.encode([binding,list(rank)]).encode()).decode().rstrip("=")


def _before(binding,cursor,*,legacy=False,version=_RANKING):
    if not cursor:
        return None
    try:
        if (type(cursor)is not str or len(cursor)>900
                or not re.fullmatch(r"mem[123456]_[A-Za-z0-9_-]+",cursor)
                or not legacy and not cursor.startswith(f"mem{version}_")):
            raise ValueError
        raw=cursor[5:]
        saved,rank=json.loads(base64.b64decode(raw+"="*(-len(raw)%4),altchars=b"-_",validate=True))
        if (saved!=binding or not isinstance(rank,list) or len(rank)!=6
                or any(type(rank[i]) is not int or rank[i]<0 for i in (0,3))
                or type(rank[1]) is not int or type(rank[2]) is not bool
                or not all(type(rank[i]) is str and 0<len(rank[i])<=128 for i in (4,5))
                or _cursor(binding,rank,version=int(cursor[3]))!=cursor):
            raise ValueError
        return tuple(rank)
    except (ValueError,TypeError,KeyError,binascii.Error,UnicodeError):
        raise ValueError("Reopen the current memory search before paging.") from None


def page(db, query, *, limit=None, exclude="", agent=None, cursor="",only=None):
    """Return private matches in relevance and completion order. Empty query selects recent records."""
    if limit is None:
        profile = agent_store.preference_profile(db.execute("SELECT preferences FROM person").fetchone()[0])
        limit = profile.get("recall", 6)
    if type(limit) is not int or limit < 1 or not isinstance(query, str) or type(cursor) is not str:
        raise ValueError("Use a text query and a positive result limit.")
    query = query.strip()
    terms,identifiers,soft = client_terms._literal_query(query)
    version = _RANKING
    result = dict(items=[], truncated=False)
    binding=_history_binding(db,query,exclude)
    before=_before(binding,cursor,version=version)
    if query and not terms:
        return result

    def ranked():
        for key, source, at, order, fields, meta in _sources(db, query, min(128, limit+1), agent,only=only):
            if key == exclude or only is not None and key not in only:
                continue
            attribution=meta.get("claimed_sender","") if query else ""
            score=_score(fields,terms,identifiers,soft=soft,attribution=attribution) if query else 0
            if query and not score:
                continue
            parts,fallback = _ranked_parts(source,fields,terms,identifiers,soft,meta)
            # Rank only visible evidence; fallback fragments keep a source
            # discoverable without displacing an equal complete match.
            if query and parts != fields:
                score=_score(parts,terms,identifiers,soft=soft,attribution=attribution)
            if not any(parts) or query and not score:
                result["truncated"] = True
                continue
            # Rows from different tables have unrelated row numbers. At equal
            # relevance and time, prefer a direct note to a prior answer.
            rank = score-int(bool(query and fallback)), at, source.endswith("note"), order, key, source
            if before is None or rank<before:
                yield rank, key, source, parts, parts != fields, meta

    # Retain just the top candidates, even for a large personal history.
    candidates = heapq.nlargest(min(limit, _BUDGET // 40) + 1, ranked())
    last=None
    more=False
    for rank, key, source, parts, excerpt, meta in candidates:
        if len(result["items"]) == limit:
            result["truncated"] = more = True
            break
        item = _record(key,source,rank[1],parts,meta)
        if excerpt:
            item["excerpt"] = True
            result["truncated"] = True
        result["items"].append(item)
        # Reserve cursor bytes when more candidates are available.
        trial=dict(result,cursor=_cursor(binding,rank,version=version))
        if len(agent_store.encode(trial).encode()) > _BUDGET:
            result["items"].pop()
            result["truncated"] = more = True
            break
        last=rank
    if more and last is not None:
        result["cursor"]=_cursor(binding,last,version=version)
    return result
