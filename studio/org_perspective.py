"""Read archived personal interpretations and their exact evidence links."""
from . import org_knowledge, org_store as store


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
        # The historical explicit citation was already linked. A different finding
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
    org_affect.save_performance(db,actor,turn,focus.get("performance"))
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
    db.execute("CREATE INDEX IF NOT EXISTS org_influence_member ON org_influences(member_id,turn_id DESC)")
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
