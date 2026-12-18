"""Internal projects and their append-only updates. The caller owns the transaction."""

from . import org_store as store


STATUSES = ("proposed", "active", "blocked", "done", "paused")
BOARD_LIMIT, UPDATE_LIMIT = 30, 12
SCHEMA = """
CREATE TABLE IF NOT EXISTS org_projects (
 id INTEGER PRIMARY KEY,
 proposer_id TEXT NOT NULL REFERENCES org_members(id),
 manager_id TEXT NOT NULL REFERENCES org_members(id),
 lead_id TEXT NOT NULL REFERENCES org_members(id),
 title TEXT NOT NULL, body TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('proposed','active','blocked','done','paused')),
 blocker TEXT NOT NULL DEFAULT '',
 created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
 assignment_id INTEGER REFERENCES org_events(id),
 work_id INTEGER REFERENCES org_work(id),
 last_update INTEGER, update_count INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS org_project_managers ON org_projects(manager_id,updated_at DESC);
CREATE INDEX IF NOT EXISTS org_project_leads ON org_projects(lead_id,updated_at DESC);
CREATE TABLE IF NOT EXISTS org_project_updates (
 id INTEGER PRIMARY KEY,
 project_id INTEGER NOT NULL REFERENCES org_projects(id),
 member_id TEXT REFERENCES org_members(id),
 kind TEXT NOT NULL CHECK(kind IN ('create','update','reassign')),
 title TEXT NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL,
 manager_id TEXT NOT NULL REFERENCES org_members(id),
 lead_id TEXT NOT NULL REFERENCES org_members(id),
 created_at INTEGER NOT NULL, work_id INTEGER REFERENCES org_work(id)
);
CREATE INDEX IF NOT EXISTS org_project_history ON org_project_updates(project_id,id DESC);
CREATE INDEX IF NOT EXISTS org_project_evidence ON org_project_updates(project_id,id DESC)
 WHERE work_id IS NOT NULL;
"""


def pin(db, kind, ref, work_id):
    """Record the chosen revision in the same transaction as its destination.

    Earlier workers attached everything produced in the same turn. A work_id
    from one of those turns, even with matching prose, is not proof of intent.
    Install lazily so existing hosted workspace images need no offline rewrite.
    """
    db.execute("""CREATE TABLE IF NOT EXISTS org_attachment_pins(
        kind TEXT NOT NULL CHECK(kind IN ('handoff','update')),
        ref INTEGER NOT NULL, work_id INTEGER NOT NULL REFERENCES org_work(id),
        version INTEGER NOT NULL, PRIMARY KEY(kind,ref)) WITHOUT ROWID""")
    db.execute("""INSERT INTO org_attachment_pins(kind,ref,work_id,version)
                  SELECT ?,?,id,version FROM org_work WHERE id=?""",(kind,ref,work_id))


def pinned(db, kind, ref, work_id):
    if not work_id or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_attachment_pins'").fetchone():
        return False
    return bool(db.execute("""SELECT 1 FROM org_attachment_pins a JOIN org_work w
        ON w.id=a.work_id AND w.version=a.version WHERE a.kind=? AND a.ref=? AND a.work_id=?""",
        (kind,ref,work_id)).fetchone())


def confirmed(db, key, work_id):
    """Only the latest explicit submission, never a newer private edit or a guessed ID."""
    if not work_id:
        return False
    row = db.execute("""SELECT u.id,u.work_id FROM org_project_updates u
        JOIN org_projects p ON p.id=u.project_id WHERE p.id=? AND p.work_id=?
        AND u.work_id IS NOT NULL ORDER BY u.id DESC LIMIT 1""",(key,work_id)).fetchone()
    if not row or row["work_id"]!=work_id:
        return False
    if pinned(db,"update",row["id"],work_id):
        return True
    # Versioned Studio briefs already recorded an exact assignment separately.
    from . import org_coordination
    brief = org_coordination.brief(db,key)
    return bool(brief and work_id in (brief["engineering_work"],brief["marketing_work"]))


def _lead(db, manager_id, lead_id, *, assigning=False):
    lead = store.member(db, lead_id)
    if lead_id != manager_id and lead["parent_id"] != manager_id:
        raise ValueError("Assign a project to yourself or a current direct report.")
    if assigning and lead["reading_project"]==0:
        from . import org_readers
        if org_readers.prior(db,lead_id).get("outcome") == "passed":
            raise ValueError("This reader has passed. Choose another lead.")


def _record(db, project, now, actor, kind, body, work_id=None, *, assigned=False, notify_manager=False):
    """Append the historical snapshot and update the matching board card."""
    key, manager, lead = project["id"], project["manager_id"], project["lead_id"]
    title, status = project["title"], project["status"]
    notification = project["assignment_id"]
    if assigned or status == "done":
        if notification:
            db.execute("UPDATE org_events SET unread=0 WHERE id=?", (notification,))
            notification = None
        if assigned and (lead != manager or notify_manager) and status != "done":
            attachment = work_id
            if not attachment and confirmed(db,key,project["work_id"]):
                attachment = project["work_id"]
            notification = store.event(db, now, actor or "studio", "project", title,
                                       f"Project #{key} ({status})\n{body}", peer=lead,
                                       notify=True, work_id=attachment)
            if kind!="create":
                from . import org_project_sources
                org_project_sources.notice(db,key,notification,title)
            # A roster change may create this notification outside a model
            # turn. Carry the source restrictions on the original child task.
            from . import org_coordination
            if org_coordination.integrated(db) and not org_coordination.brief(db,key):
                db.execute("""INSERT OR IGNORE INTO org_brief_links
                              SELECT 'event',?,l.project_id FROM org_brief_links l
                              JOIN org_project_updates u ON u.id=l.ref
                              WHERE l.family='update' AND u.project_id=?""",(notification,key))
    elif notification and work_id:
        # Unopened invitations point to the current evidence. Preserve receipts
        # for work that was already delivered, and all explicit handoffs.
        db.execute("UPDATE org_events SET work_id=? WHERE id=? AND unread=1", (work_id,notification))
    entry = db.execute("""INSERT INTO org_project_updates
        (project_id,member_id,kind,title,body,status,manager_id,lead_id,created_at,work_id)
        VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (key,actor,kind,title,body,status,manager,lead,now,work_id)).lastrowid
    if work_id:
        pin(db,"update",entry,work_id)
    db.execute("""UPDATE org_projects SET manager_id=?,lead_id=?,title=?,status=?,blocker=?,
                  updated_at=?,assignment_id=?,work_id=coalesce(?,work_id),last_update=?,
                  update_count=update_count+1 WHERE id=?""",
               (manager,lead,title,status,project["blocker"],now,notification,work_id,entry,key))
    if assigned or status in ("paused","done"):
        db.execute("DELETE FROM org_reading WHERE project=?",(key,))
    return key


def apply(db, who, now, decision, work_id=None, *, context=None):
    """Ordinary projects and Studio briefs share one board and revision log."""
    if isinstance(decision, dict) and decision.get("action")=="invite":
        from . import org_readers, org_sessions
        lead=store.member(db,decision.get("lead_id"))
        if (lead["rank"]!="staff" or lead["parent_id"]!=who["id"] or lead["reading_project"] is not None
                or not org_readers._neutral(decision.get("body")) or not org_readers._neutral(decision.get("title"))
                or org_readers.prior(db,lead["id"]).get("outcome")=="passed"):
            raise ValueError("Choose an available direct report and a neutral reading question.")
        if org_sessions.policy(db) and db.execute(f"SELECT 1 FROM org_sessions WHERE actor=? AND state IN {org_sessions.OPEN}",
                                                 (lead["id"],)).fetchone():
            raise ValueError("This participant has an active task.")
        key=_apply(db,who,now,dict(decision,action="create",status="active"),work_id,inviting=True)
        db.execute("INSERT INTO org_reading VALUES(?,?)",(lead["id"],key))
        return key
    if isinstance(decision, dict) and decision.get("action") == "update":
        from . import org_coordination
        row = org_coordination.brief(db, decision.get("id"))
        if row:
            return org_coordination.advance(db, who, now, decision, work_id, row, context)
        if context is not None and org_coordination.integrated(db):
            key = store.integer(decision.get("id"),1,2**63-1,"project ID")
            if not any(p["id"]==key for p in context.get("projects",())) and db.execute("""
                   SELECT 1 FROM org_project_updates u JOIN org_brief_links l
                   ON l.family='update' AND l.ref=u.id WHERE u.project_id=? LIMIT 1""",(key,)).fetchone():
                raise ValueError("Review the available project before updating this assignment.")
    project_id = _apply(db, who, now, decision, work_id)
    if project_id and decision["status"]=="done":
        from . import org_storyboard
        org_storyboard.manager_review(db,now,who,project_id,decision,context)
    return project_id


def _apply(db, who, now, decision, work_id=None, *, inviting=False):
    """Only the owning manager directs a project. Its lead may append progress."""
    fields = {"action","id","title","body","status","lead_id"}
    if not isinstance(decision, dict) or set(decision) != fields:
        raise ValueError("Use a complete project decision.")
    action = decision["action"]
    if action == "":
        return None
    if action not in ("create","update") or decision["status"] not in ("", *STATUSES):
        raise ValueError("Choose a valid project action and status.")
    who = store.member(db, who["id"])
    actor = who["id"]
    creating = action == "create"
    if creating and who["rank"] == "staff":
        raise ValueError("Only a manager can start a project.")
    if creating:
        key = store.integer(decision["id"],0,0,"new project ID")
        project = dict(manager_id=actor, lead_id=actor, title="", status="proposed", work_id=None,
                       assignment_id=None, blocker="")
    else:
        key = store.integer(decision["id"],1,2**63-1,"project ID")
        row = db.execute("SELECT * FROM org_projects WHERE id=? AND (manager_id=? OR lead_id=?)",
                         (key,actor,actor)).fetchone()
        if not row:
            raise ValueError("Choose a project you manage or lead.")
        project = dict(row)
        if now < project["updated_at"]:
            raise ValueError("Refresh this project before updating it.")

    manager = project["manager_id"]
    title = store.clean(decision["title"],125,"project title",optional=not creating)
    title = " ".join(title.split()) or project["title"]
    body = store.clean(decision["body"],1200,"milestone, blocker or next outcome")
    lead = store.clean(decision["lead_id"],100,"project lead",optional=True) or project["lead_id"]
    status = decision["status"] or project["status"]
    assigned = creating or lead != project["lead_id"]
    if actor != manager and (assigned or title != project["title"] or status != project["status"]):
        raise ValueError("Only the owning manager can change the project title, lead or status.")
    # An approval covers one snapshot. A later report, even one echoing the
    # previous status, needs a fresh, explicit decision by the owning manager.
    if status == "done" and (actor != manager or decision["status"] != "done"):
        status = "active"
    reopening = project["status"] == "done" and status != "done"
    _lead(db, manager, lead, assigning=assigned or reopening)
    if work_id is not None:
        store.integer(work_id,1,2**63-1,"work ID")
        if not db.execute("SELECT 1 FROM org_work WHERE id=? AND member_id=?", (work_id,actor)).fetchone():
            raise ValueError("Attach your own work to this project.")

    if status == "done":
        evidence = work_id or project["work_id"]
        if ((not work_id and not confirmed(db,key,evidence)) or
                not db.execute("SELECT 1 FROM org_work WHERE id=? AND ok IS NOT 0", (evidence,)).fetchone()):
            raise ValueError("Attach completed work before marking a project done.")
    if title != project["title"]:
        duplicate = db.execute("""SELECT * FROM org_projects
            WHERE manager_id=? AND title=? COLLATE NOCASE AND id!=? LIMIT 1""",
            (manager,title,key)).fetchone()
        if duplicate:
            if (creating and not inviting and duplicate["body"]==body and duplicate["lead_id"]==lead
                    and duplicate["status"]==status and duplicate["work_id"]==work_id):
                return duplicate["id"]
            raise ValueError(f"Update existing project #{duplicate['id']} or choose a distinct title.")
    if creating:
        project["id"] = db.execute("""INSERT INTO org_projects
            (proposer_id,manager_id,lead_id,title,body,status,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?)""", (actor,manager,lead,title,body,status,now,now)).lastrowid
    if status != "blocked":
        project["blocker"] = ""
    elif actor == manager and decision["status"] == "blocked":
        project["blocker"] = body
    project.update(title=title, status=status, lead_id=lead)
    return _record(db, project, now, actor, action, body, work_id, assigned=assigned)


def finish_reading(db,who,now,reaction):
    """Give the invitation back to its manager. Other work stays with its author."""
    row=db.execute("SELECT * FROM org_projects WHERE id=? AND lead_id=?",
                   (who["reading_project"],who["id"])).fetchone()
    if not row:
        raise store.Conflict("The invitation changed.")
    body="Simulated reading · "+reaction["outcome"]+" · "+reaction["why"]
    _record(db,dict(row,lead_id=row["manager_id"],status="paused"),now,None,"reassign",
            body,assigned=True,notify_manager=True)


def decline(db, who, now):
    """Return unfinished invitations when a simulated reader opts out of revisits."""
    reader = store.member(db, who["id"])
    if reader["reading_project"]!=0:
        raise ValueError("Only a simulated reader can decline invitations.")
    items = db.execute("SELECT * FROM org_projects WHERE lead_id=? AND status!='done'",
                       (reader["id"],)).fetchall()
    for row in items:
        project = dict(row,lead_id=row["manager_id"])
        body = "The reader passed. This invitation is back with its manager."
        _record(db,project,now,None,"reassign",body,assigned=True,notify_manager=True)
    return len(items)


def reassign(db, old_id, successor_id, now):
    """Follow a retirement after the roster has moved the outgoing member's reports."""
    old = store.member(db, old_id, active=False)
    successor = store.member(db, successor_id)
    if old["active"] or (successor_id != old["parent_id"] and
            (successor["parent_id"],successor["sector"],successor["rank"]) !=
            (old["parent_id"],old["sector"],old["rank"])):
        raise ValueError("Choose the outgoing member's successor or manager.")
    items = db.execute("SELECT * FROM org_projects WHERE manager_id=? OR lead_id=?", (old_id,old_id)).fetchall()
    for row in items:
        project = dict(row)
        assigned = project["lead_id"] == old_id
        if project["manager_id"] == old_id:
            project["manager_id"] = successor_id
        if assigned:
            project["lead_id"] = successor_id
        _lead(db,project["manager_id"],project["lead_id"],assigning=assigned)
        body = f"{successor['name']} took over {old['name']}’s project responsibilities."
        if assigned:
            from . import org_coordination
            brief = org_coordination.brief(db,project["id"])
            if brief:
                # Only an active delivery belongs to the successor. In review,
                # the notification and original submission stay with Aster.
                assigned = brief["phase"] in org_coordination.HEADS and project["status"]=="active"
        _record(db,project,now,None,"reassign",body,assigned=assigned)
    return len(items)


_BRANCH = """
WITH RECURSIVE branch(id) AS (
 SELECT id FROM org_members WHERE id=:who AND active
 UNION SELECT m.id FROM org_members m JOIN branch b ON m.parent_id=b.id WHERE m.active
)
"""
_VISIBLE = "(p.manager_id IN (SELECT id FROM branch) OR p.lead_id=:who)"
_WORK = "w.title AS work_title, w.version AS work_version, w.ok AS work_ok"


def _item(row):
    item = dict(row)
    if item["work_ok"] is not None:
        item["work_ok"] = bool(item["work_ok"])
    return item


def _history(db, item, before):
    # Use the append-only history, not the mutable card, to find the exact work
    # in scope when the manager signed off. Reviews don't count as new submissions.
    rows = db.execute(f"""SELECT u.id,u.kind,coalesce(u.member_id,'studio') AS member_id,
        coalesce(m.name,'Studio') AS name,u.title,u.body,u.status,u.manager_id,u.lead_id,
        u.created_at,u.work_id,{_WORK},review.id AS reviewed_work_id,
        review.version AS reviewed_work_version,submission.id AS submitted_update,
        u.status!='done' AND (SELECT prior.status FROM org_project_updates prior
            WHERE prior.project_id=u.project_id AND prior.id<u.id ORDER BY prior.id DESC LIMIT 1
        )='done' AS reopened
        FROM org_project_updates u
        LEFT JOIN org_members m ON m.id=u.member_id LEFT JOIN org_work w ON w.id=u.work_id
        LEFT JOIN org_project_updates submission ON submission.id=CASE
            WHEN u.status='done' AND u.member_id=u.manager_id
            THEN (SELECT e.id FROM org_project_updates e WHERE e.project_id=u.project_id
                  AND e.id<=u.id AND e.work_id IS NOT NULL ORDER BY e.id DESC LIMIT 1) END
        LEFT JOIN org_work review ON review.id=submission.work_id
        WHERE u.project_id=? AND u.id<=? ORDER BY u.id DESC LIMIT ?""",
        (item["id"],before-1 if before else 2**63-1,UPDATE_LIMIT+1)).fetchall()
    item["updates"] = [dict(_item(row),reopened=bool(row["reopened"])) for row in rows[:UPDATE_LIMIT]]
    for update in item["updates"]:
        marked = update.pop("submitted_update")
        if marked and not pinned(db,"update",marked,update["reviewed_work_id"]):
            update.update(reviewed_work_id=None,reviewed_work_version=None,unconfirmed_work=True)
    item["next_update_before"] = rows[UPDATE_LIMIT-1]["id"] if len(rows)>UPDATE_LIMIT else None


def board(db, manager_id, *, before=None, project_id=None, status=""):
    """Page this branch by activity ID, or one visible project's history by update ID."""
    store.member(db,manager_id)
    if status not in ("","all",*STATUSES):
        raise ValueError("Choose a project status.")
    if before is not None:
        store.integer(before,1,2**63-1,"activity ID")
    scope = _VISIBLE
    params = {"who":manager_id,"cap":BOARD_LIMIT+1}
    if project_id is not None:
        scope += " AND p.id=:project"
        params["project"] = store.integer(project_id,1,2**63-1,"project ID")
    counts = dict.fromkeys(STATUSES,0)
    counts.update(db.execute(_BRANCH + f"""SELECT p.status,count(*) FROM org_projects p
        WHERE {scope} GROUP BY p.status""",params))
    total = counts.get(status,sum(counts.values()))
    if status in STATUSES:
        scope += " AND p.status=:status"
        params["status"] = status
    if before is not None and project_id is None:
        scope += " AND p.last_update<:before"
        params["before"] = before
    rows = db.execute(_BRANCH + f"""
        SELECT p.id,p.title,p.body,p.status,p.blocker,p.manager_id,m.name AS manager_name,
               p.lead_id,l.name AS lead_name,p.proposer_id,a.name AS proposer_name,p.created_at,p.updated_at,
               p.update_count,p.work_id,{_WORK},p.last_update AS activity_id
        FROM org_projects p JOIN org_members m ON m.id=p.manager_id
        JOIN org_members l ON l.id=p.lead_id JOIN org_members a ON a.id=p.proposer_id
        LEFT JOIN org_work w ON w.id=p.work_id
        WHERE {scope} ORDER BY p.last_update DESC LIMIT :cap""",params).fetchall()
    items = [_item(row) for row in rows[:BOARD_LIMIT]]
    for item in items:
        if item["work_id"] and not confirmed(db,item["id"],item["work_id"]):
            item["unconfirmed_work"] = True
        _history(db,item,before if project_id is not None else None)
    return {"items":items, "total":total, "counts":counts,
            "next_before":items[-1]["activity_id"] if len(rows)>BOARD_LIMIT else None}


def _rotation(db, actor):
    """Reserve one slot only when direct open assignments no longer fit."""
    if not db.execute("""SELECT 1 FROM org_projects WHERE (manager_id=? OR lead_id=?)
            AND status IN ('proposed','active','blocked') LIMIT 1 OFFSET 4""",(actor,actor)).fetchone():
        return []
    previous = None
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_project_cursor'").fetchone():
        previous = db.execute("SELECT shown FROM org_project_cursor WHERE member_id=?",(actor,)).fetchone()
    # Walk backwards by immutable ID. New arrivals and updates to popular cards
    # cannot move ahead of the remainder of this pass. Studio briefs and their
    # dependent work retain their own invitation and permission checks.
    row = db.execute("""SELECT p.id,p.manager_id FROM org_projects p
        WHERE (p.manager_id=:actor OR p.lead_id=:actor)
        AND p.status IN ('proposed','active','blocked')
        AND NOT EXISTS (SELECT 1 FROM org_briefs_workflow WHERE project_id=p.id)
        AND NOT EXISTS (SELECT 1 FROM org_brief_links WHERE family='work' AND ref=p.work_id)
        AND NOT EXISTS (SELECT 1 FROM org_project_updates u JOIN org_brief_links l
            ON l.family='update' AND l.ref=u.id WHERE u.project_id=p.id)
        ORDER BY p.id<:previous DESC,p.id DESC LIMIT 1""",
        dict(actor=actor,previous=previous[0] if previous else 0)).fetchone()
    if not row:
        return []
    if row["manager_id"]==actor:
        # Keep a manager's own assignment ahead of team work, even if
        # delegating to many people or keeping a large personal backlog.
        first = db.execute("""SELECT id FROM org_projects WHERE lead_id=? AND manager_id!=?
            AND status IN ('proposed','active','blocked') ORDER BY last_update DESC LIMIT 1""",
            (actor,actor)).fetchone()
        if first:
            return [first[0],row[0]]
    return [row[0]]


def offered(db, actor, cards):
    """Match the visible card before this turn changes the project list."""
    if len(cards)>4:  # Expanded reference or invitation batch, no rotating slot.
        return
    selection = _rotation(db,actor)
    if selection and any(card["id"]==selection[-1] for card in cards):
        return selection[-1]


def presented(db, actor, key):
    """Advance only on a committed turn. No new invitations, tasks or wakes."""
    db.execute("""CREATE TABLE IF NOT EXISTS org_project_cursor(
        member_id TEXT PRIMARY KEY REFERENCES org_members(id), shown INTEGER NOT NULL
    ) WITHOUT ROWID""")
    db.execute("INSERT OR REPLACE INTO org_project_cursor VALUES(?,?)",(actor,key))


def context(db, who, requested_id=None):
    """Bounded project summaries with no personal notes, source code or inbox text."""
    actor = store.member(db,who["id"])["id"]
    # Retain request order. A reference changes priority only inside the visible branch.
    requested = requested_id if isinstance(requested_id,(list,tuple)) else [requested_id]
    wanted = []
    for key in requested:
        if type(key) is int and 0 < key < 2**63 and key not in wanted:
            wanted.append(key)
            if len(wanted)==6:
                break
    # A recurring check-in or a single new invitation should not keep
    # crowding older work out of the other slots.
    order = wanted + (_rotation(db,actor) if len(wanted)<4 else [])
    params = {f"ref{i}":key for i,key in enumerate(order)}
    priority = "".join(f"(p.id=:{name}) DESC," for name in params)
    params.update(who=actor,cap=max(4,len(wanted)))
    rows = db.execute(_BRANCH + f"""
        SELECT p.id,p.title,p.manager_id,p.lead_id,p.status,p.work_id,p.body,p.blocker,
               u.body AS last_update,u.member_id AS updated_by,p.updated_at,w.ok AS work_ok,
               w.version AS work_version,w.kind AS attached_kind
        FROM org_projects p JOIN org_project_updates u ON u.id=(
            SELECT id FROM org_project_updates WHERE project_id=p.id AND kind!='reassign'
            ORDER BY id DESC LIMIT 1)
        LEFT JOIN org_work w ON w.id=p.work_id
        WHERE {_VISIBLE} ORDER BY {priority}p.status IN ('paused','done'),
            (p.lead_id=:who AND p.manager_id!=:who) DESC,(p.manager_id=:who) DESC,
            p.last_update DESC LIMIT :cap""",params)
    items = []
    for row in rows:
        item = dict(_item(row),can_manage=row["manager_id"]==actor)
        item.pop("attached_kind",None)
        if item["work_id"] and not confirmed(db,item["id"],item["work_id"]):
            item.update(work_id=None,work_version=None,work_ok=None,unconfirmed_work=True)
        elif row["attached_kind"]=="storyboard":
            from . import org_storyboard
            item.update(org_storyboard.review_flags(db,item["work_id"]))
        if item["lead_id"]!=actor and not item["can_manage"] and item["id"] not in wanted:
            item["body"] = item["body"][:300]
            item["blocker"] = item["blocker"][:220]
            item["last_update"] = item["last_update"][:300]
        items.append(item)
    return items[:max(4,sum(item["id"] in wanted for item in items))]
