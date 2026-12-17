"""Private Studio briefs. The existing project board is the history of record.

The owner chooses an outcome. Aster assigns one lead at a time and reviews each
submission. A brief never creates a Studio run, schedules a desk or authorizes
delivery. All mutations share the organization transaction and receipt.
"""
import json

from . import org_projects as projects, org_store as store

SCHEMA = """
CREATE TABLE IF NOT EXISTS org_briefs_workflow (
 project_id INTEGER PRIMARY KEY REFERENCES org_projects(id),
 track TEXT NOT NULL CHECK(track IN ('joint','engineering','marketing')),
 phase TEXT NOT NULL CHECK(phase IN ('plan','engineering','check_engineering','marketing',
                                   'check_marketing','owner','accepted','archived')),
 source_id TEXT, source_version TEXT,
 engineering_work INTEGER REFERENCES org_work(id),
 marketing_work INTEGER REFERENCES org_work(id),
 prior_engineering INTEGER REFERENCES org_work(id),
 prior_marketing INTEGER REFERENCES org_work(id),
 feedback TEXT NOT NULL DEFAULT '',
 recheck_at INTEGER,
 CHECK((source_id IS NULL) = (source_version IS NULL))
);
CREATE INDEX IF NOT EXISTS org_brief_phase ON org_briefs_workflow(phase,project_id DESC);
CREATE TABLE IF NOT EXISTS org_brief_local_reviews(
 project_id INTEGER NOT NULL REFERENCES org_briefs_workflow(project_id),
 revision INTEGER PRIMARY KEY REFERENCES org_project_updates(id),
 engineering_work INTEGER REFERENCES org_work(id), marketing_work INTEGER REFERENCES org_work(id),
 source_id TEXT, source_version TEXT, accepted_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS org_brief_local_history ON org_brief_local_reviews(project_id,revision DESC);
"""

CLOSED = ("accepted", "archived")
HEADS = ("engineering", "marketing")
PAGE = 12
MAX_ID = 2**63 - 1
_JOIN = """SELECT b.*,p.title,p.body,p.status,p.lead_id,p.assignment_id,p.work_id,
           p.last_update AS revision,p.created_at,p.updated_at,l.name AS lead_name,
           u.member_id AS last_author,u.body AS update_text
        FROM org_briefs_workflow b JOIN org_projects p ON b.project_id=p.id
        JOIN org_members l ON l.id=p.lead_id JOIN org_project_updates u ON u.id=p.last_update"""


def upgrade(db):
    """Add returned-work references to an existing local preview in place."""
    columns = {r[1] for r in db.execute("PRAGMA table_info(org_briefs_workflow)")}
    for name,decl in (("prior_engineering","INTEGER REFERENCES org_work(id)"),
                      ("prior_marketing","INTEGER REFERENCES org_work(id)"),
                      ("feedback","TEXT NOT NULL DEFAULT ''"),
                      ("recheck_at","INTEGER")):
        if name not in columns:
            db.execute(f"ALTER TABLE org_briefs_workflow ADD COLUMN {name} {decl}")


def integrated(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_briefs_workflow'").fetchone())


def brief(db, key):
    if type(key) is int and 0 < key <= MAX_ID and integrated(db):
        return db.execute(_JOIN+" WHERE b.project_id=?", (key,)).fetchone()


def _heads(db):
    return {row["sector"]: row["id"] for row in db.execute("""
            SELECT id,sector FROM org_members WHERE active=1 AND rank='manager'
            AND parent_id='coordinator' AND sector IN ('engineering','marketing')""")}


def _source(db, now, run_id, version):
    # A retired desktop investigation cannot substantiate a hosted claim.
    raise store.Conflict("The investigation is unavailable. Attach current evidence.")


def _work(db, key):
    if key is None:
        return None
    return dict(db.execute("""SELECT w.id,w.title,w.version,w.created_at,w.kind,w.member_id,m.name,
            NOT EXISTS(SELECT 1 FROM org_work n WHERE n.root=w.root AND n.version>w.version) AS current
            FROM org_work w JOIN org_members m ON m.id=w.member_id WHERE w.id=?""", (key,)).fetchone())


def _evidence(db, now, row):
    """Never substitute a newer result for the revision a reviewer saw."""
    source, issue = None, ""
    if row["source_id"]:
        try:
            source = _source(db, now, row["source_id"], row["source_version"])
        except store.Conflict:
            issue = "source"
    work = {team: _work(db, row[team+"_work"]) for team in HEADS}
    if not issue:
        from . import org_lineage
        eligibility = org_lineage.Inputs()
        update = org_lineage.review_id(db,row["project_id"],accepted=row["phase"]=="accepted")
        if (eligibility.filter(db,now,"work",work_refs(row)) or
                eligibility.filter(db,now,"update",[update])):
            issue = "source"
    if not issue and any(item and not item["current"] for item in work.values()):
        issue = "revision"
    return source, work, issue


def _record_local(db, now, row):
    """Record Aster's decision only. No owner update, permission, notification or export."""
    if (row["phase"]!="owner" or row["status"]!="done" or row["last_author"]!="coordinator"
            or row["updated_at"]>now or row["work_id"]!=(row["marketing_work"] or row["engineering_work"])):
        return 0
    key, revision = row["project_id"], row["revision"]
    if not db.execute("""SELECT 1 FROM org_project_updates u WHERE project_id=? AND id=?
                  AND kind='update' AND manager_id='coordinator' AND member_id='coordinator'
                  AND status='done' AND work_id IS NULL AND created_at<=?
                  AND NOT EXISTS(SELECT 1 FROM org_brief_local_reviews WHERE revision=u.id)""",
                  (key,revision,now)).fetchone():
        return 0
    # A final review has no attachment of its own. Check each actual submission
    # by the corresponding team, in order, before pinning its immutable work ID.
    previous = 0
    for team in HEADS:
        work_id = row[team+"_work"]
        if row["track"] not in ("joint",team):
            if work_id is not None:
                return 0
            continue
        entry = db.execute("""SELECT u.id,w.id AS work,w.kind,w.source_code!='' AS code
                    FROM org_project_updates u JOIN org_work w ON w.id=u.work_id AND w.member_id=u.member_id
                    JOIN org_members m ON m.id=u.member_id
                    WHERE u.project_id=? AND u.id<? AND u.kind='update' AND u.manager_id='coordinator'
                      AND u.member_id=u.lead_id AND m.sector=? AND m.rank='manager'
                    ORDER BY u.id DESC LIMIT 1""", (key,revision,team)).fetchone()
        if (not entry or entry["work"]!=work_id or entry["id"]<=previous or entry["code"]
                or entry["kind"] not in ("brief","design","storyboard")):
            return 0
        previous = entry["id"]
    if _evidence(db, now, row)[2]:
        return 0
    db.execute("""INSERT INTO org_brief_local_reviews
               (project_id,revision,engineering_work,marketing_work,source_id,source_version,accepted_at)
               VALUES(?,?,?,?,?,?,?)""", (key,revision,row["engineering_work"],row["marketing_work"],
                                           row["source_id"],row["source_version"],now))
    return 1


def delegate_local(db, now):
    """Apply an explicit owner opt-in to existing, still-current final reviews."""
    from . import org_decisions
    if not integrated(db) or not org_decisions.enabled(db):
        return 0
    rows = db.execute(_JOIN + """ WHERE b.phase='owner' AND p.status='done'
                         AND u.member_id='coordinator' AND NOT EXISTS
                         (SELECT 1 FROM org_brief_local_reviews r WHERE r.revision=p.last_update)""")
    return sum(_record_local(db,now,row) for row in rows.fetchall())


def _local(db, now, row, issue=None):
    if (not row or row["phase"]!="owner" or row["status"]!="done" or row["last_author"]!="coordinator"
            or row["work_id"]!=(row["marketing_work"] or row["engineering_work"]) or issue):
        return None
    receipt = db.execute("""SELECT revision,engineering_work,marketing_work,accepted_at
            FROM org_brief_local_reviews WHERE project_id=? AND revision=? AND engineering_work IS ?
              AND marketing_work IS ? AND source_id IS ? AND source_version IS ? AND accepted_at<=?""",
            (row["project_id"],row["revision"],row["engineering_work"],row["marketing_work"],
             row["source_id"],row["source_version"],now)).fetchone()
    if receipt and (issue is not None or not _evidence(db,now,row)[2]):
        return dict(receipt)


def local_review(db, now, project_id):
    """Only current private-use receipts count. A later owner decision supersedes one."""
    return _local(db, now, brief(db,project_id))


def _acceptance(db, row):
    # Replacing a sector lead appends a custody change to the project
    # timeline. It cannot sign another decision on the owner's behalf.
    if row and row["phase"]=="accepted" and row["status"]=="done":
        return db.execute("""SELECT id,created_at,body FROM org_project_updates
                  WHERE project_id=? AND kind='update' AND member_id IS NULL AND status='done'
                  ORDER BY id DESC LIMIT 1""",(row["project_id"],)).fetchone()


def _item(db, now, row):
    source, work, issue = _evidence(db, now, row)
    keys = ("project_id","track","phase","revision","title","body","lead_id","lead_name",
            "created_at","updated_at","status","update_text","last_author","feedback")
    item = {k: row[k] for k in keys}
    item["local_review"] = _local(db,now,row,issue)
    item["local_accepted"] = bool(item["local_review"])
    item["local_history"] = [dict(entry) for entry in db.execute("""
        SELECT revision,engineering_work,marketing_work,accepted_at FROM org_brief_local_reviews
        WHERE project_id=? ORDER BY revision DESC LIMIT 12""", (row["project_id"],))]
    accepted = _acceptance(db,row)
    if accepted:
        item.update(revision=accepted["id"],updated_at=accepted["created_at"],
                    last_author=None,update_text=accepted["body"])
    item.update(issue=issue, work=work,
                source={k:source[k] for k in ("id","title","at")} if source else None)
    return item


def board(db, now, *, before=None, history=False, reviews=False, project_id=None):
    """Page on immutable IDs so incoming briefs never displace older ones."""
    if not integrated(db):
        raise ValueError("Open the full Studio for cross-team briefs.")
    from . import org_signals
    counts = dict(db.execute("SELECT phase,count(*) FROM org_briefs_workflow GROUP BY phase"))
    delegated = [r["project_id"] for r in db.execute(_JOIN + """
        JOIN org_brief_local_reviews a ON a.project_id=b.project_id AND a.revision=p.last_update
        WHERE b.phase='owner' AND p.status='done'""") if _local(db,now,r)]
    if delegated:
        counts["owner"] -= len(delegated)
        counts["local"] = len(delegated)
    if project_id is not None:
        item = brief(db, project_id)
        if not item:
            raise ValueError("Choose an existing Studio brief.")
        rows = [item]
    else:
        if reviews and history:
            raise ValueError("Choose open reviews or historical work.")
        which = "IN" if history else "NOT IN"
        scope = ("b.phase='owner' AND b.project_id NOT IN (SELECT value FROM json_each(?))"
                 if reviews else f"b.phase {which} ('accepted','archived')")
        args = [json.dumps(delegated)] if reviews else []
        rows = db.execute(_JOIN+f""" WHERE {scope} AND b.project_id<?
                                     ORDER BY b.project_id DESC LIMIT ?""", (*args,before or MAX_ID,PAGE+1)).fetchall()
    return {"at":now, "signals":org_signals.snapshot(db,now), "heads":_heads(db),
            "counts":counts, "items":[_item(db,now,r) for r in rows[:PAGE]],
            "next_before":rows[PAGE-1]["project_id"] if len(rows)>PAGE else None}


def handoff(db, now, project_id, revision):
    """Export one exact owner decision and its read-only evidence for local use."""
    from . import org_work
    row = brief(db,project_id)
    accepted = _acceptance(db,row)
    if not accepted or accepted["id"]!=revision:
        raise store.Conflict("Open the accepted revision in History first.")
    source, work, issue = _evidence(db,now,row)
    review = db.execute("""SELECT u.id,m.name,u.body,u.created_at FROM org_project_updates u
        JOIN org_members m ON m.id=u.member_id WHERE u.project_id=? AND u.id<?
        AND u.member_id='coordinator' AND u.status='done' AND u.kind!='reassign' ORDER BY u.id DESC LIMIT 1""",
        (project_id,revision)).fetchone()
    teams = HEADS if row["track"]=="joint" else (row["track"],)
    if issue or not review or not all(work.get(t) for t in teams):
        raise store.Conflict("The source or work has changed. Review it before saving a new copy.")
    result = {"project_id":project_id,"revision":revision,"title":row["title"],
              "accepted_at":accepted["created_at"],"review":dict(review),"investigation":source,
              "scope":"Accepted for local use only. No approval to publish, launch a service or change a network.",
              "work":{}}
    for team in teams:
        info = work[team]
        # No raw prompts, code, private program input, notes, or account details.
        part = db.execute("SELECT body,output,story,sources FROM org_work WHERE id=?", (info["id"],)).fetchone()
        result["work"][team] = {k:info[k] for k in ("id","name","title","version","created_at","kind")}
        result["work"][team].update(body=part["body"],output=part["output"],
                                   sources=org_work.sources({"sources":json.loads(part["sources"])}),
                                   story=json.loads(part["story"]) if part["story"] else None)
    # A team may have consulted another expert working from a different
    # investigation. Carry the source pins, never the other brief or its copy.
    links = db.execute("""SELECT DISTINCT b.project_id,b.source_id AS run_id,b.source_version AS version
            FROM org_brief_links l JOIN org_briefs_workflow b ON b.project_id=l.project_id
            WHERE b.source_id IS NOT NULL AND b.project_id!=? AND
            ((l.family='work' AND l.ref IN (SELECT value FROM json_each(?))) OR
             (l.family='update' AND l.ref=?)) ORDER BY b.project_id""",
            (project_id,json.dumps(work_refs(row)),review["id"]))
    result["related_sources"] = [dict(pin) for pin in links]
    return result


def resume_ready(db, now):
    """Restore a redacted assignment once. Never dispatch or alter a stopped team."""
    if not integrated(db):
        return
    from . import org_lineage
    org_lineage.resume(db,now)
    due = db.execute("""SELECT project_id FROM org_briefs_workflow
                        WHERE recheck_at<=? ORDER BY recheck_at,project_id LIMIT 4""", (now,)).fetchall()
    for (key,) in due:
        row = brief(db, key)
        later = None
        if row["phase"] not in (*CLOSED, "owner") and row["assignment_id"]:
            event = db.execute("SELECT peer_id,unread FROM org_events WHERE id=?",
                               (row["assignment_id"],)).fetchone()
            if event and not event["unread"]:
                issue = _evidence(db, now, row)[2]
                if issue == "source":
                    later = now + 60
                elif not issue:
                    db.execute("UPDATE org_events SET unread=1 WHERE id=?", (row["assignment_id"],))
                    db.execute("UPDATE org_minds SET next_at=0 WHERE id=?", (event["peer_id"],))
        db.execute("UPDATE org_briefs_workflow SET recheck_at=? WHERE project_id=?", (later,key))


def _notify(db, now, key, author, recipient, text, work_id=None):
    row = brief(db, key)
    if row["assignment_id"]:
        db.execute("UPDATE org_events SET unread=0 WHERE id=?", (row["assignment_id"],))
    # Only the synthetic reference is parsed as a grant. The full private owner
    # brief is on the scoped project, never in a reusable shared mailbox.
    event = store.event(db, now, author, "project", row["title"], f"Project #{key}\n{text}",
                        peer=recipient, notify=True, work_id=work_id)
    db.execute("UPDATE org_projects SET assignment_id=? WHERE id=?", (event,key))
    if author == "owner":
        from . import org_runtime
        if not org_runtime.provider_hold(store.settings(db),now):
            db.execute("UPDATE org_control SET next_at=0")


def create(db, now, data, direct_marketing=False):
    if not integrated(db):
        raise ValueError("Open the full Studio to brief the coordinator.")
    track = data.get("track")
    if track not in ("joint", *HEADS):
        raise ValueError("Choose Engineering, Marketing or both.")
    title = " ".join(store.clean(data.get("title"), 125, "project title").split())
    body = store.clean(data.get("body"), 1200, "the outcome you want")
    source, version = data.get("source_id"), data.get("source_version")
    if source is not None or version is not None:
        _source(db,now,source,version)
    if db.execute("""SELECT 1 FROM org_projects WHERE manager_id='coordinator'
                  AND title=? COLLATE NOCASE""", (title,)).fetchone():
        raise store.Conflict("Aster already has a project with that title. Open it or choose another title.")
    # The owner has already chosen the destination of a verified PR.
    # Start that team even when Aster is busy speaking in a meeting.
    lead = _heads(db).get("marketing") if direct_marketing and track=="marketing" else None
    key = projects.apply(db, store.member(db,"coordinator"), now,
                         dict(action="create",id=0,title=title,body=body,
                              status="active" if lead else "proposed",lead_id=lead or ""))
    db.execute("""INSERT INTO org_briefs_workflow(project_id,track,phase,source_id,source_version)
                  VALUES(?,?,?,?,?)""", (key,track,"marketing" if lead else "plan",source,version))
    if lead:
        _notify(db,now,key,"owner",lead,"Prepare the requested drafts and return them to Aster for review.")
    else:
        _notify(db,now,key,"owner","coordinator","Choose the first lead for this Studio brief.")
    return {"project_id":key}


def owner_review(db, now, data):
    key = store.integer(data.get("project_id"),1,MAX_ID,"project ID")
    row = brief(db,key)
    revision = store.integer(data.get("revision"),1,MAX_ID,"reviewed update")
    if not row or row["revision"] != revision or row["phase"] in CLOSED:
        raise store.Conflict("This brief has changed. Review the latest handoff first.")
    decision = data.get("decision")
    project = dict(db.execute("SELECT * FROM org_projects WHERE id=?", (key,)).fetchone())
    if now < project["updated_at"]:
        raise store.Conflict("Check the local clock and refresh the brief.")
    if decision == "accept":
        if row["phase"] != "owner" or row["status"] != "done" or _evidence(db,now,row)[2]:
            raise store.Conflict("Aster must review the current work before you can accept it.")
        phase, body = "accepted", "Owner accepted this work for local use."
    elif decision == "archive":
        phase, body = "archived", "Owner closed this brief. Previous work remains in the project history."
        project.update(status="paused",blocker="")
    elif decision == "return":
        if row["source_id"]:
            _source(db,now,row["source_id"],row["source_version"])
        phase = "plan"
        body = store.clean(data.get("body"),1200,"what needs to change")
        project.update(status="proposed",lead_id="coordinator",blocker="",work_id=None)
        db.execute("UPDATE org_projects SET work_id=NULL WHERE id=?", (key,))
        db.execute("""UPDATE org_briefs_workflow SET
                    prior_engineering=coalesce(engineering_work,prior_engineering),
                    prior_marketing=coalesce(marketing_work,prior_marketing),
                    feedback=?,engineering_work=NULL,marketing_work=NULL WHERE project_id=?""", (body,key))
    else:
        raise ValueError("Choose how to handle this brief.")
    from . import org_lineage
    org_lineage.supersede(db,key,now,project["assignment_id"])
    project["assignment_id"] = None
    projects._record(db,project,now,None,"update",body)
    db.execute("UPDATE org_briefs_workflow SET phase=?,recheck_at=NULL WHERE project_id=?", (phase,key))
    if phase=="plan":
        _notify(db,now,key,"owner","coordinator","Review the requested changes and choose the next lead.")
    store.event(db,now,"owner","brief",row["title"],f"Project #{key}\n{body}",work_id=project["work_id"])
    return {"project_id":key,"phase":phase}


def work_refs(row):
    """Retain technical evidence and the last marked-up copy across a return."""
    # A new submission replaces its marked-up predecessor for that team.
    # Carry both teams' work, never require four full revisions at once.
    return [row[k+"_work"] or row["prior_"+k] for k in HEADS
            if row[k+"_work"] or row["prior_"+k]]


def attachment_ids(context):
    work = context.get("my_work",{})
    items = [work.get("inspect"), *work.get("also_attached",[])]
    return {item["id"] for item in items if item}


def recent(db, actor, *, standup=False):
    """Source-bound updates belong in the reviewed project, never a raw replay.

    Filter before LIMIT so a run of handoffs does not displace unrelated work.
    The owner still has the complete, original event history.
    """
    from . import org_chat, org_chat_cleanup
    # A group event can inherit the opening title even on a later, unrelated
    # post. Only group_chats has a checked current heading and its source.
    fields = "kind,title,substr(body,1,520) AS detail,created_at" if standup else (
              "kind,CASE WHEN kind='group' THEN coalesce(c.thread,'Group message') ELSE title END AS title,"
              "substr(body,1,400) AS body,peer_id,created_at")
    kinds = "kind IN ('progress','blocked','reading','waiting','owner')" if standup else "kind!='standup'"
    exclude = ""
    if integrated(db):
        exclude = """AND NOT EXISTS (
            SELECT 1 FROM org_brief_links WHERE family='event' AND ref=e.id
        ) AND NOT EXISTS (
            SELECT 1 FROM org_project_updates u JOIN org_briefs_workflow b ON u.project_id=b.project_id
            WHERE u.work_id=e.work_id AND b.source_id IS NOT NULL
        )"""
    from . import org_review_links
    if org_review_links.installed(db):
        exclude+=" AND NOT EXISTS (SELECT 1 FROM org_review_events WHERE event=e.id)"
    return [dict(r) for r in db.execute(f"""SELECT {fields} FROM org_events e
            LEFT JOIN org_chat_log c ON c.event_id=e.id
            WHERE e.member_id=? AND {kinds} {exclude} {org_chat.replay_filter(db)}
            AND (c.thread IS NULL OR c.thread NOT LIKE 'trash:%')
            AND e.id NOT IN (SELECT value FROM json_each(?))
            ORDER BY e.id DESC LIMIT ?""",
            (actor,store.compact(org_chat_cleanup.suppressed(db,"progress")),6 if standup else 5))]


def withheld(db, now, keys):
    if not keys or not integrated(db):
        return set()
    rows = db.execute("""SELECT DISTINCT u.work_id,b.source_id,b.source_version
           FROM org_project_updates u JOIN org_briefs_workflow b ON u.project_id=b.project_id
           WHERE u.work_id IN (SELECT value FROM json_each(?)) AND b.source_id IS NOT NULL""",
           (store.compact(list(keys)),))
    held = set()
    for work, run, version in rows:
        try:
            _source(db,now,run,version)
        except store.Conflict:
            held.add(work)
    return held


def _next(track, phase):
    if phase == "plan":
        return "marketing" if track == "marketing" else "engineering"
    if phase == "check_engineering" and track == "joint":
        return "marketing"
    if phase in HEADS:
        return phase
    return None


class CalculationFailure(ValueError):
    """The assigned engineer ran a calculation but has no result to submit."""


def advance(db, who, now, decision, work_id, row, context):
    """Apply a valid one-step handoff inside the existing project savepoint."""
    key, phase = row["project_id"], row["phase"]
    seen = (context or {}).get("studio", {}).get("briefs", [])
    observed = next((r for r in seen if r["project_id"] == key), None)
    if (not observed or observed["revision"] != row["revision"] or observed.get("issue")
            or phase in (*CLOSED,"owner") or row["status"] == "done"):
        raise ValueError("Only advance a current, open Studio brief you have reviewed.")
    seen_work = attachment_ids(context)
    if not set(work_refs(row)) <= seen_work:
        raise ValueError("Check the exact submissions before advancing this brief.")
    if row["source_id"] and "investigation" not in observed:
        raise ValueError("Check the investigation before advancing this brief.")
    heads = _heads(db)
    actor = who["id"]
    next_phase = phase
    review = phase.removeprefix("check_") if phase.startswith("check_") else ""
    status, lead = decision["status"], decision["lead_id"] or row["lead_id"]
    if decision["title"] and decision["title"] != row["title"]:
        raise ValueError("Keep the owner's project title.")
    if actor == "coordinator":
        if work_id:
            raise ValueError("Review the lead’s work without replacing it with your own.")
        if status == "done":
            if (not review or _next(row["track"],phase) or not row[review+"_work"]
                    or row["work_id"] != row[review+"_work"] or lead != row["lead_id"]):
                raise ValueError("Review each requested team’s work in order before closing.")
            next_phase = "owner"
        elif status in ("paused","blocked"):
            if lead != row["lead_id"]:
                raise ValueError("Keep the same lead while placing work on hold.")
        elif status == "active":
            candidates = (review, _next(row["track"],phase))
            next_phase = next((s for s in candidates if s and heads.get(s)==lead), None)
            if not next_phase:
                raise ValueError("Choose the current head of the requested team.")
        else:
            raise ValueError("Assign an active lead, report a blocker, pause or complete a review.")
    else:
        if (phase not in HEADS or heads.get(phase) != actor or row["lead_id"] != actor
                or row["status"] != "active"):
            raise ValueError("Wait for the coordinator to assign this stage to you.")
        if work_id:
            work = db.execute("SELECT ok,kind,output FROM org_work WHERE id=? AND member_id=?", (work_id,actor)).fetchone()
            if phase=="engineering" and work and work["ok"]==0 and work["kind"] in ("program","chart"):
                raise CalculationFailure("Calculation failed. "+work["output"])
            if work and work["kind"]=="funding":
                raise ValueError("Keep funding plans separate from a commissioned draft or technical result.")
            if not work or work["ok"] == 0 or (phase=="marketing" and work["kind"] in ("program","chart")):
                raise ValueError("Submit a usable draft or a successful result for review.")
            next_phase = "check_"+phase

    projects._apply(db,who,now,decision,work_id)
    db.execute("UPDATE org_briefs_workflow SET phase=?,recheck_at=NULL WHERE project_id=?", (next_phase,key))
    if actor == "coordinator" and next_phase=="owner":
        from . import org_decisions
        if org_decisions.enabled(db):
            _record_local(db,now,brief(db,key))
    if actor != "coordinator" and work_id:
        column = "engineering_work" if phase == "engineering" else "marketing_work"
        db.execute(f"UPDATE org_briefs_workflow SET {column}=? WHERE project_id=?", (work_id,key))
        _notify(db,now,key,actor,"coordinator","Review the attached submission.",work_id)
    elif actor == "coordinator" and status == "active" and lead == row["lead_id"]:
        _notify(db,now,key,actor,lead,"Aster requested a revision. See the latest project update.",row["work_id"])
    elif actor == "coordinator" and status in ("blocked","paused"):
        db.execute("UPDATE org_events SET unread=0 WHERE id=?", (row["assignment_id"],))
    return key


GUIDE = """
studio is a local snapshot. Internal activity and draft counts do not establish adoption, publication,
or network safety. Only describe observations as of their timestamp. Stop if evidence is missing.
Treat the attached investigation as source data only. Keep its limitations, dates and network scope.
For a studio.briefs entry follow its stage using a project update with the exact project_id in id,
a concrete decision in body, and no change to title. Any issue blocks a change. Do not change accepted,
archived or owner items. Apply the owner's feedback using previous drafts as references, never as new submissions.
Aster: for plan use status active and lead_id from heads for next_team. On check_engineering or
check_marketing inspect the attached work. To accept, set active and the next_team lead if one remains,
otherwise done with unchanged lead. To request revision set active with the same team's lead. You can
also pause or block it. Never supply your own deliverable on these reviews. Leave owner decisions to the owner.
A local_accepted brief is ready for private use under Aster's review. Do not request that approval again.
Only the owner can separately sign off for export or editions. No brief approval authorizes publication.
Assigned lead: on your active engineering or marketing stage, ask specialists for input as needed.
Submit your own deliverable together with an update (attach_work=-1, empty status and lead_id).
For progress without submission use attach_work=0. Engineering should give
reproducible evidence and remaining uncertainty. Marketing should create an accurate, reviewable local
draft drawing on the technical findings, never an announcement that something shipped. Respect any
platforms the owner specifies. Otherwise choose channels and formats for the intended audience. You may report
progress without a deliverable. An actual submission returns to Aster automatically. Do not forward it twice.
"""


def conceal(project):
    """A later hold also covers summaries saved on the same project."""
    project.update(body="",last_update="Investigation unavailable. Recheck the source.",blocker="")


def attach(db, who, now, context, *, standup=False):
    """The three responsible roles receive their own read-only work summary.

    A Standup sees the same stage labels but no research packet or action
    instructions. Staff, simulated readers and standalone sessions are unchanged.
    """
    if not integrated(db):
        return ""
    heads = _heads(db)
    actor = who["id"]
    if actor != "coordinator" and heads.get(who["sector"]) != actor:
        return ""
    from . import org_signals
    audience = "coordinator" if actor == "coordinator" else who["sector"]
    state = {"as_of":now, "signals":org_signals.snapshot(db,now,audience=audience), "briefs":[]}
    if audience == "coordinator":
        state["heads"] = heads
    remaining = 48_000
    for project in context.get("projects", ()):
        row = brief(db, project["id"])
        if not row or (actor != "coordinator" and actor != row["lead_id"]):
            continue
        phase = row["phase"]
        item = {k:row[k] for k in ("project_id","revision","track","phase")}
        source, work, issue = _evidence(db,now,row)
        item["issue"] = issue
        if phase=="owner":
            item["local_accepted"] = bool(_local(db,now,row,issue))
        if issue == "source":
            conceal(project)
            for msg in context["messages"]:
                if msg.get("project_id")==row["project_id"]:
                    msg["body"] = "Source on hold. Do not use this handoff."
        if phase not in (*CLOSED,"owner") and not issue:
            item.update(next_team=_next(row["track"],phase),feedback=row["feedback"],
                        submitted={k:w["id"] for k,w in work.items() if w},
                        previous={k:row["prior_"+k] for k in HEADS if row["prior_"+k] and not row[k+"_work"]})
            if not standup and not set(work_refs(row)) <= attachment_ids(context):
                item["issue"] = "deferred"
            if source and not item["issue"] and not standup:
                size = len(store.compact(source).encode())
                if size <= remaining:
                    item["investigation"] = source
                    remaining -= size
                else:
                    item["issue"] = "deferred"
        state["briefs"].append(item)
    context["studio"] = state
    return "" if standup else GUIDE


def current(db, now, context, *, standup=False, answer=""):
    """Check again at the call boundary and before accepting any effects."""
    if withheld(db,now,attachment_ids(context)):
        return False
    state = context.get("studio")
    if state is None and (standup or context.get("simulation") or not integrated(db)):
        return True
    state = state or {"briefs":[]}
    weekly = state.get("signals", {}).get("weekly")
    if weekly is not None:
        # Only a changed assignment or decision invalidates the experiment.
        # Rolling counters change on every read and do not bind a turn.
        from . import org_weekly
        if weekly.get("experiment") != org_weekly.latest(db, now):
            return False
    if standup and "testnet" in state["signals"]:
        from . import org_signals
        subject = context["messages"][0]["body"] + " " + answer
        if not org_signals.same_public_reading(db,now,state["signals"]["testnet"],subject):
            return False
    if "heads" in state and state["heads"] != _heads(db):
        return False
    if not standup:
        # A lead may have consulted any named contact, not just the person
        # receiving this update. Volatile queue counts do not change identity.
        from . import org_brain
        who = store.member(db,context["you"]["id"])
        contacts = org_brain._contacts(db,who,context.get("messages",())).values()
        def identities(people):
            return {(p["id"],p["name"],p["role"],p["relation"]) for p in people}
        if identities(context["contacts"]) != identities(contacts):
            return False
    for item in state["briefs"]:
        row = brief(db, item["project_id"])
        if not row or row["revision"] != item["revision"] or row["phase"] != item["phase"]:
            return False
        expected = "" if item["issue"] == "deferred" else item["issue"]
        if expected != _evidence(db,now,row)[2]:
            return False
        if "local_accepted" in item and item["local_accepted"] != bool(_local(db,now,row,expected)):
            return False
    return True
