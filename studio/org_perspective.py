"""An individual's changing interpretation of events. History stays at the source.

One private, versioned note holds each thought. The extra row links it to a
particular experience, its prior interpretation, and the person's priorities.
"""
import re
import unicodedata

from . import org_knowledge, org_store as store

KINDS = ("belief", "goal", "relationship", "place", "interest", "insight", "question")
ATTENTION = ("core", "active", "background")
CONFIDENCE = ("tentative", "likely", "confident")
INSTRUCTIONS = """
Your memory is your own. A short string saves an ordinary lesson. Use an object instead
when an experience shapes a belief, goal, interest, open question or association with a
person or place. Capture your interpretation and why it matters, in your own words.
A relationship is your impression, never testimony from someone else. Let evidence
change your mind. Use core for a lasting principle, active for what is on your mind,
and background for something to recall when relevant. Choose your own goals and what
you will try next. Connect them to the shared purpose. Use focus and revisit_minutes
for the next step. Use a short stable subject (≤90), thought (≤450), why (≤260),
and the note ID in replaces to revise that view, or 0 for a new one. Evidence is
message:ID, post:ID, work:ID, milestone:ID, task:ID or voice:NOTE (the note number
on a recent_dialogue entry you actually used) from this turn, or empty for
your own reflection. Include no private quotes or access details. Leave memory empty
if nothing changed. A past view may be mistaken."""

_SCHEMA = """CREATE TABLE IF NOT EXISTS org_perspectives(
    note_id INTEGER PRIMARY KEY REFERENCES org_notes(id),
    member_id TEXT NOT NULL REFERENCES org_members(id),
    turn_id INTEGER UNIQUE NOT NULL REFERENCES org_turns(id),
    category TEXT NOT NULL, topic TEXT NOT NULL, attention TEXT NOT NULL,
    confidence TEXT NOT NULL, evidence TEXT NOT NULL, changed_from INTEGER REFERENCES org_notes(id)
)"""


def schema():
    from .org_brain import _choice, _object
    text = {"type": "string"}
    return {"anyOf": [text, _object(
        kind=_choice(*KINDS), subject=text, thought=text, why=text,
        attention=_choice(*ATTENTION), confidence=_choice(*CONFIDENCE),
        evidence=text, replaces={"type":"integer"})]}


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_perspectives'").fetchone())


def _task_ids(context):
    """Only completed results actually visible on this turn."""
    returned={item["id"] for name in ("my_tasks","requested_tasks") for item in context.get(name,())
              if item.get("status")=="completed" and item.get("result")}
    offered={item["task_id"] for name in ("quality_inbox","quality_followup") for item in context.get(name,())
             if item.get("result")}
    return returned,offered


def _task_origin(db,origin):
    """Follow only an explicitly credited note, never all the notes in recall."""
    from . import org_sessions
    if not origin or not org_sessions.policy(db):
        return False
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_note_inputs'").fetchone():
        return db.execute("SELECT 1 FROM org_sessions WHERE note=?",(origin,)).fetchone()
    return db.execute("""WITH RECURSIVE ancestors(id) AS (
            SELECT ? UNION SELECT i.source FROM org_note_inputs i JOIN ancestors a ON i.result=a.id)
        SELECT 1 FROM org_sessions WHERE note IN ancestors LIMIT 1""",(origin,)).fetchone()


def link_results(db,context,result,after,reflection,lesson,origin):
    """Give new, unqualified lessons the dependencies of the result being handled."""
    from . import org_review_links, org_sessions
    memory=result.get("memory")
    cited=reflection if isinstance(memory,dict) and memory.get("evidence") else None
    notes=[key for key in (reflection,lesson) if key and key>after]
    if not notes:
        return
    returned,offered=_task_ids(context)
    selected=offered & {(result.get("quality") or {}).get("task_id"),(result.get("task") or {}).get("followup")}
    asked={key for m in context.get("messages",()) if m.get("sender")=="owner" and m.get("body")
           for key in org_sessions._numbers(m["body"])}
    # An open review queue is not evidence for every note. Prefer a specific
    # reference over an incidental return, and never infer from pending jobs.
    messages=org_review_links.received(context)
    links=list(org_review_links.links(db,messages))
    shared={job for _,job,_ in links}
    # Mixed assignments need attribution. An unrelated agenda on the same turn
    # should not disappear with a reviewed check.
    implicit=shared if messages=={event for event,_,_ in links} else set()
    defaults=selected or (asked & (returned|offered|shared)) or (returned|implicit)
    inspiration=origin if _task_origin(db,origin) else None
    for key,title,body in db.execute("SELECT id,title,body FROM org_notes WHERE id IN (SELECT value FROM json_each(?))",
                               (store.compact(notes),)):
        jobs=set(org_review_links.copied(db,context,body))
        jobs.update(org_review_links.copied(db,context,title))
        # record() already linked an explicit citation. A different finding
        # copied verbatim still has its own source, even in a mixed note.
        if key!=cited:
            jobs.update(set(org_sessions._numbers(body)) & (returned|offered|shared))
            jobs=jobs or defaults
        sources=[inspiration] if inspiration and key!=cited else []
        if jobs:
            sources.extend(r[0] for r in db.execute("""SELECT note FROM org_sessions WHERE state='completed'
                       AND note IS NOT NULL AND id IN (SELECT value FROM json_each(?))""",
                       (store.compact(sorted(jobs)),)))
        org_knowledge.depends_on(db,key,sources)


def _evidence(context, value):
    if value == "":
        return ""
    match = re.fullmatch(r"(message|post|work|milestone|task|voice):([1-9]\d{0,16})",value)
    if not match:
        return None
    kind, ident = match[1],int(match[2])
    if kind=="voice":
        return value if any(m.get("note")==ident and m.get("text")
                            for m in context.get("recent_dialogue",())) else None
    if kind=="task":
        returned,offered=_task_ids(context)
        return value if ident in returned or ident in offered else None
    work = context.get("my_work",{})
    groups = context.get("group_chats",())
    choices = {
        "message": [*context.get("messages",()),*context.get("direct_history",())],
        "post": [p for group in groups for k in ("posts","earlier") for p in group[k]],
        "work": [*work.get("mine",()),*work.get("also_attached",()),work.get("inspect")],
        "milestone": context.get("practice",()),
    }
    for item in choices[kind]:
        if not item or item.get("id") != ident:
            continue
        if kind in ("post","message") and not item.get("body"):
            continue
        return value
    return None


def record(db, who, turn, now, value, context, trace, *, reader=False):
    """Only change one's own current thought, and only on evidence actually seen."""
    member = who["id"]
    kind, attention, confidence = value["kind"], value["attention"], value["confidence"]
    if kind not in KINDS or attention not in ATTENTION or confidence not in CONFIDENCE:
        return None
    subject = store.clean(value["subject"],100,"thought subject")
    thought = store.clean(value["thought"],500,"thought")
    why = store.clean(value["why"],280,"reason for change")
    evidence = _evidence(context,value["evidence"])
    if evidence is None:
        return None
    source_ids=[]
    if evidence.startswith("voice:"):
        ident=int(evidence.split(":")[1])
        if (not any(family=="note" and key==ident for family,key,*_ in trace)
                or not db.execute("""SELECT 1 FROM org_notes WHERE id=? AND member_id=?
                    AND withdrawn_at IS NULL AND superseded_by IS NULL""",(ident,member)).fetchone()):
            return None
        source_ids.append(ident)
    elif evidence.startswith("work:"):
        from . import org_review_links
        events=org_review_links.work_events(db,[int(evidence.split(":")[1])])
        source_ids.extend(source for _,_,source in org_review_links.links(db,events))
    elif evidence.startswith(("message:","post:")):
        from . import org_review_links
        source_ids.extend(source for _,_,source in org_review_links.links(db,[int(evidence.split(":")[1])]))
    elif evidence.startswith(("task:","milestone:")):
        task=int(evidence.split(":")[1])
        if evidence.startswith("milestone:"):
            row=db.execute("SELECT reference FROM org_milestones WHERE id=? AND member_id=? AND kind='verified'",
                           (task,member)).fetchone()
            task=row[0] if row else None
        if task:
            row=db.execute("""SELECT n.id FROM org_sessions s JOIN org_notes n ON n.id=s.note
                WHERE s.id=? AND s.state='completed' AND n.superseded_by IS NULL AND n.withdrawn_at IS NULL""",
                (task,)).fetchone()
            if not row:
                return None
            source_ids.append(row[0])
    if reader:
        from .org_readers import _neutral
        if not all(_neutral(part) for part in (subject,thought,why)):
            return None
    replaces = store.integer(value["replaces"],0,2**63-1,"prior memory")
    topic = " ".join(unicodedata.normalize("NFKC",subject).casefold().split())
    db.execute(_SCHEMA)
    db.execute("""CREATE INDEX IF NOT EXISTS org_perspective_member
        ON org_perspectives(member_id,category,topic,note_id DESC)""")
    prior = db.execute("""SELECT p.note_id,n.body,p.confidence,p.attention FROM org_perspectives p
        JOIN org_notes n ON n.id=p.note_id WHERE p.member_id=? AND p.category=? AND p.topic=?
        AND n.superseded_by IS NULL AND n.withdrawn_at IS NULL ORDER BY p.note_id DESC LIMIT 1""",
        (member,kind,topic)).fetchone()
    if replaces != (prior[0] if prior else 0):
        return None
    if replaces and not any(family=="note" and key==replaces for family,key,*_ in trace):
        return None
    title = f"{kind.capitalize()} · {subject}"
    label = "My impression" if kind=="relationship" else "My view"
    body = f"{label} ({confidence}) · {thought}\n{why}"
    if prior and (body,confidence,attention)==tuple(prior)[1:]:
        return prior[0]
    source = f"Personal reflection · {turn}"
    if replaces:
        note = org_knowledge.supersede(db,replaces,title=title,body=body,source=source,now=now)
    else:
        note = store.remember(db,now,member,"personal",who,"note",title,body,source)
    db.execute("INSERT INTO org_perspectives VALUES(?,?,?,?,?,?,?,?,?)",
               (note,member,turn,kind,topic,attention,confidence,evidence,replaces or None))
    org_knowledge.depends_on(db,note,source_ids)
    return note


def foreground(db, member):
    """Select a current goal, a guiding principle and one other active thought."""
    if not installed(db):
        return []
    return [row[0] for row in db.execute("""WITH priorities AS (
        SELECT p.note_id,CASE WHEN category='goal' AND attention='active' THEN 1
          WHEN attention='core' THEN 2 ELSE 3 END AS priority
        FROM org_perspectives p JOIN org_notes n ON p.note_id=n.id
        WHERE p.member_id=? AND p.attention!='background' AND n.withdrawn_at IS NULL
          AND n.superseded_by IS NULL)
        SELECT max(note_id) FROM priorities GROUP BY priority ORDER BY priority""",(member,))]


def describe(db, member, ids):
    if not ids or not installed(db):
        return {}
    return {r["note_id"]:dict(kind=r["category"],attention=r["attention"],
            confidence=r["confidence"],replaces=r["changed_from"],evidence=r["evidence"])
            for r in db.execute("""SELECT p.* FROM org_perspectives p
            WHERE member_id=? AND note_id IN (SELECT value FROM json_each(?))""",
            (member,store.compact(list(ids))))}

def changes(db, member, now, limit=5):
    """Owner drill-down. Show the latest interpretation and how it changed, without copying chat."""
    if not installed(db):
        return []
    from . import org_lineage
    rows = list(db.execute("""SELECT n.id,n.title,n.body,n.created_at,p.attention,p.confidence,
        p.category,p.evidence,p.changed_from,old.body AS prior FROM org_perspectives p
        JOIN org_notes n ON n.id=p.note_id
        LEFT JOIN org_notes old ON old.id=p.changed_from AND old.withdrawn_at IS NULL
        WHERE p.member_id=? AND n.withdrawn_at IS NULL AND n.superseded_by IS NULL
        ORDER BY (p.category='goal' AND p.attention='active') DESC,
        (p.attention='core') DESC,p.note_id DESC LIMIT ?""", (member,limit*4)))
    hidden = org_lineage.Inputs().filter(db,now,"note",
        [i for row in rows for i in (row["id"],row["changed_from"])])
    items = []
    for row in rows:
        if row["id"] in hidden:
            continue
        item = {key:row[key] for key in ("title","body","attention","confidence","category","created_at")}
        if action := _influence(db,member,row["id"],now):
            item["action"] = action
        if row["prior"] and row["changed_from"] not in hidden:
            item["previous"] = row["prior"]
        if row["evidence"]:
            source,ref = row["evidence"].split(":")
            item["source"] = {"message":"Private message", "post":"Group discussion",
                              "work":"Work", "milestone":"Milestone", "task":"Task",
                              "voice":"Voice note"}[source]
            if source in ("message", "post"):
                author = db.execute("""SELECT m.name FROM org_events e JOIN org_members m
                    ON m.id=e.member_id WHERE e.id=?""",(int(ref),)).fetchone()
                if author:
                    item["source"] += " · " + author[0]
            else:
                item["source"] += " #" + ref
        items.append(item)
        if len(items) >= limit:
            break
    return items

def influence(db, actor, turn, now, focus, trace, *, team_lesson=None, work=None):
    """Trace the member's own attribution. A retrieval alone does not imply influence."""
    if not isinstance(focus,dict):
        return
    from . import org_affect
    org_affect.save(db,actor,turn,now,focus["feeling"])
    origin = focus["inspired_by"]
    if not origin or not focus["step"].strip() or not any(
            family=="note" and ref==origin for family,ref,*_ in trace):
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_influences(
        turn_id INTEGER PRIMARY KEY REFERENCES org_turns(id),
        member_id TEXT NOT NULL REFERENCES org_members(id), at INTEGER NOT NULL,
        origin INTEGER NOT NULL REFERENCES org_notes(id), step TEXT NOT NULL,
        lesson INTEGER REFERENCES org_notes(id), work INTEGER REFERENCES org_work(id))""")
    db.execute("CREATE INDEX IF NOT EXISTS org_influence_origin ON org_influences(origin,turn_id DESC)")
    db.execute("INSERT INTO org_influences VALUES(?,?,?,?,?,?,?)",
               (turn,actor,now,origin,focus["step"].strip(),team_lesson,work))
    return origin


def _influence(db, member, note, now):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_influences'").fetchone():
        return None
    from . import org_lineage
    row = db.execute("""SELECT step,at,lesson,work FROM org_influences
                        WHERE origin=? AND member_id=? ORDER BY turn_id DESC LIMIT 1""",
                     (note,member)).fetchone()
    if not row:
        return None
    guards = org_lineage.Inputs()
    if guards.filter(db,now,"focus:"+member,[1]) or guards.filter(db,now,"work",[row["work"]]):
        return None
    result = dict(step=row["step"],at=row["at"])
    lesson = row["lesson"]
    if (lesson and not guards.filter(db,now,"note",[lesson]) and db.execute(
        "SELECT 1 FROM org_notes WHERE id=? AND withdrawn_at IS NULL AND superseded_by IS NULL",
        (lesson,)).fetchone()):
        result["lesson"] = lesson
        result["applied"] = db.execute("""SELECT count(DISTINCT member_id) FROM org_influences
            WHERE origin=? AND member_id<>?""",(lesson,member)).fetchone()[0]
    return result
