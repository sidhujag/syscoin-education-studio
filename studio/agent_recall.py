"""Extractive lookup for one private personal store, with no Studio access."""
import heapq
import json
import re

from . import agent_store, client_terms


_BUDGET = 9000
_FIELD = 1000
# Match explicit credential assignments, including those shorter than the
# general text validator's minimum. A discussion of private work is allowed.
_CREDENTIAL = re.compile(
    r"""\b(?:password|passphrase|api[ _-]?key|client[ _-]?secret|(?:access|auth|refresh)[ _-]?token)"""
    r"""["']?\s*[:=]\s*\S""", re.I)


def _local_goals(db):
    # Only project eligible goal text out of SQLite. An ordinary operator retry
    # can have an operation ID. Mail before the reservation marker used mail:.
    exclusions = {
        "reserved_goals": "SELECT goal FROM reserved_goals",
        "goal_collaboration": "SELECT goal FROM goal_collaboration WHERE workspace!=''",
        "goal_operations": "SELECT goal FROM goal_operations WHERE operation LIKE 'mail:%'",
    }
    sources = ["SELECT goal FROM originated",
               "SELECT ref FROM selected WHERE kind='result' AND state IN ('withdrawing','withdrawn')"]
    for name, sql in exclusions.items():
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone():
            sources.append(sql)
    return " EXCEPT ".join(sources)


def _practice(db, local):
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
                AND goal IN ({local}) ORDER BY rowid"""):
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


def _sources(db):
    local = _local_goals(db)
    lessons, plans = _practice(db, local)
    notes = set()
    for order, key, text, origin, at in db.execute("""
            SELECT rowid,id,text,provenance,created FROM memories m WHERE NOT EXISTS (
            SELECT 1 FROM selected s WHERE s.kind='memory' AND s.ref=m.id
            AND s.state IN ('withdrawing','withdrawn'))"""):
        if not _safe(key, text):
            continue
        if origin == "personal":
            source = "note"
        elif re.fullmatch(r"personal-note:[1-9][0-9]*", origin):
            # Migration accepts only explicitly selected, unlinked notes and
            # reflections by this author. It does not preserve their subtype.
            source = "transferred note"
        elif origin == "local practice" and key in lessons:
            source = "practice"
        else:
            continue
        notes.add(key)
        yield key, source, at, order, (text,)

    # These are attributed prior chat observations on the current signing
    # placement, never self-authored memories or verified facts. They are
    # exposed only when the agent explicitly searches its private history.
    from . import agent_messages
    if (scope:=agent_messages._scope(db)) and agent_messages._has_observations(db):
        for order,event,raw,observed in db.execute("""SELECT rowid,event,payload,observed FROM arrival_observations
                WHERE workspace=? AND reference=? AND member=? AND payload IS NOT NULL""",scope):
            item=json.loads(raw)
            key="studio-event-"+agent_store.digest([*scope,event])
            line=f"Studio event #{event} · {item['name']} ({item['thread']})\n{item['text']}"
            if _safe(key,line):
                yield key,"studio observation",item.get("at",observed),order,(line,)

    for order, key, question, brief, result, inputs, phase, at in db.execute(f"""
            SELECT c.rowid,g.id,g.objective,g.brief,g.result,g.memories,c.phase,c.recorded
            FROM goals g JOIN checkpoints c ON c.goal=g.id AND c.step=g.step-1
            WHERE g.id IN ({local}) AND g.state='completed' AND g.phase='done'
            AND c.phase IN ('answer','decision','summarize')"""):
        if phase == "summarize" and not plans.get(key):
            continue
        if not _safe(key, question, brief, result) or not set(json.loads(inputs)) <= notes:
            continue
        yield key, "work", at, order, (question, "" if brief == result else brief, result)


def _terms(text):
    return set(client_terms._terms(text, index=True, subphrases=True))


def _snippet(text, terms):
    if len(text.encode()) <= _FIELD:
        return text
    # Keep qualifications, abbreviations, signs and quantities intact. Include
    # adjacent sentences, especially short amendments following a matched fact.
    parts = [s.strip() for line in text.splitlines() for s in client_terms._sentences(line) if s.strip()]
    if not parts:
        return ""
    i = max(range(len(parts)), key=lambda n: (len(_terms(parts[n]) & terms), n))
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


def page(db, query, *, limit=None, exclude=""):
    """Return private matches in relevance and completion order. Empty query selects recent records."""
    if limit is None:
        profile = json.loads(db.execute("SELECT preferences FROM person").fetchone()[0])
        limit = profile.get("recall", 6)
    if type(limit) is not int or limit < 1 or not isinstance(query, str):
        raise ValueError("Use a text query and a positive result limit.")
    query = query.strip()
    terms = set(client_terms._terms(query))
    result = dict(items=[], truncated=False)
    if query and not terms:
        return result

    def ranked():
        for key, source, at, order, fields in _sources(db):
            if key == exclude:
                continue
            matched = set().union(*(_terms(field) & terms for field in fields)) if query else set()
            if query and not matched:
                continue
            parts = tuple(_snippet(field, terms) for field in fields)
            # Rank only the evidence that actually fits. An indivisible line
            # cannot consume a slot and hide the next readable result.
            if query and parts != fields:
                matched = set().union(*(_terms(part) & terms for part in parts))
            if not any(parts) or query and not matched:
                result["truncated"] = True
                continue
            # Rows from different tables have unrelated row numbers. At equal
            # relevance and time, prefer a direct note to a prior answer.
            rank = len(matched), at, source.endswith("note"), order
            yield rank, key, source, parts, parts != fields

    # Retain just the top candidates, even for a large personal history.
    candidates = heapq.nlargest(min(limit, _BUDGET // 40) + 1, ranked())
    for rank, key, source, parts, excerpt in candidates:
        if len(result["items"]) == limit:
            result["truncated"] = True
            break
        if source == "work":
            labels = ("Question", "Evidence", "Answer")
            text = "\n".join(f"{name}\n{part}" for name, part in zip(labels, parts) if part)
        else:
            text = parts[0]
        item = dict(id=key, source=source, at=rank[1], text=text)
        if excerpt:
            item["excerpt"] = True
            result["truncated"] = True
        result["items"].append(item)
        if len(agent_store.encode(result).encode()) > _BUDGET:
            result["items"].pop()
            result["truncated"] = True
            break
    return result
