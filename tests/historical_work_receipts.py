"""Synthetic seeding of exact recorded historical Work receipts in tests only.

These helpers reproduce the retired hosted writer to make lawful archive
fixtures. Current Studio runtime does not infer or create this older evidence.
"""
from studio import org_projects, org_signoffs, org_store as store


_FIELDS = """d.project_id AS project,s.id AS submission,d.id AS decision,w.id AS work,
             w.root,w.version,w.member_id AS author,d.member_id AS reviewer"""


def record_milestone(db, now, key, kind, reference, title, detail, work_id=None):
    # A private panel is never trained to seek approval or agreement.
    if kind != "inquiry" and db.execute("""SELECT 1 FROM org_reading WHERE member_id=%s""", (key,)).fetchone():
        return
    inserted = db.execute("""INSERT INTO org_milestones(member_id,kind,reference,title,detail,created_at,work_id)
                  VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(member_id,kind,reference) DO NOTHING RETURNING id""",
               (key,kind,str(reference),title,detail,now,work_id))
    if inserted.rowcount:
        return inserted.fetchone()[0]


def _bind(db, milestone, now, method, through, pair=None, issue="", replaces=None):
    db.execute("""INSERT INTO org_project_signoffs
        (milestone,method,recorded_at,through_update,issue,project,submission,decision,
         work,root,version,author,reviewer,replaces) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (milestone,method,now,through,issue,*(tuple(pair) if pair else (None,)*8),replaces))


def seed_project_signoff(db, who, now, project):
    """Credit each role once per root. A replacement needs another explicit submission AND review."""
    row = db.execute(f"""SELECT {_FIELDS} FROM org_project_updates d {org_signoffs._PAIR}
        WHERE d.id=(SELECT max(id) FROM org_project_updates WHERE project_id=%s AND kind!='reassign')
          AND d.member_id=%s AND d.created_at=%s AND {org_signoffs._VALID}""",(project,who["id"],now)).fetchone()
    if not row:
        return
    if not org_projects.pinned(db,"update",row["submission"],row["work"]):
        return
    title = db.execute("SELECT title FROM org_project_updates WHERE id=%s",(row["decision"],)).fetchone()[0]
    suffix = f"off on version {row['version']} for {title.rstrip('.')}."
    eligible = org_signoffs.current(db)
    for member,kind,label,detail in (
            (row["author"],"accepted","Work accepted",who["name"]+" signed "+suffix),
            (row["reviewer"],"review","Reviewed a colleague’s work","Signed "+suffix)):
        prior = db.execute(f"""SELECT id,c.through_update,{eligible} AS usable
            FROM org_milestones LEFT JOIN org_project_signoffs c ON c.milestone=org_milestones.id
            WHERE member_id=%s AND kind=%s AND (reference=%s OR c.root=%s) ORDER BY id DESC LIMIT 1""",
            (member,kind,str(row["root"]),row["root"])).fetchone()
        if prior and (prior["usable"] or prior["through_update"] is None or
                      row["submission"]<=prior["through_update"]):
            continue
        # Keep the old receipt, even for a reconfirmation of the exact same work.
        # Its promotion and saved model choice cannot follow the replacement.
        ref = str(row["root"])+(f"/review/{row['decision']}" if prior else "")
        key = record_milestone(db,now,member,kind,ref,label,detail,row["work"])
        if key:
            _bind(db,key,now,"reconfirmation" if prior else "turn",row["decision"],row,
                  replaces=prior["id"] if prior else None)


def seed_project_update(db, who, now, decision, work_id=None):
    """Only the owning manager directs a project. Its lead may append progress."""
    fields = {"action","id","title","body","status","lead_id"}
    if not isinstance(decision, dict) or set(decision) != fields:
        raise ValueError("Use a complete project decision.")
    action = decision["action"]
    if action == "":
        return None
    if action not in ("create","update") or decision["status"] not in ("", *org_projects.STATUSES):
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
        row = db.execute("SELECT * FROM org_projects WHERE id=%s AND (manager_id=%s OR lead_id=%s)",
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
    org_projects._lead(db, manager, lead, assigning=assigned or reopening)
    if work_id is not None:
        store.integer(work_id,1,2**63-1,"work ID")
        if not db.execute("SELECT 1 FROM org_work WHERE id=%s AND member_id=%s", (work_id,actor)).fetchone():
            raise ValueError("Attach your own work to this project.")

    if status == "done":
        evidence = work_id or project["work_id"]
        if ((not work_id and not org_projects.confirmed(db,key,evidence)) or
                not db.execute("SELECT 1 FROM org_work WHERE id=%s AND ok IS DISTINCT FROM 0", (evidence,)).fetchone()):
            raise ValueError("Attach completed work before marking a project done.")
    if title != project["title"]:
        duplicate = db.execute("""SELECT * FROM org_projects
            WHERE manager_id=%s AND lower(title COLLATE "C")=lower(%s::text COLLATE "C") AND id!=%s LIMIT 1""",
            (manager,title,key)).fetchone()
        if duplicate:
            if (creating and duplicate["body"]==body and duplicate["lead_id"]==lead
                    and duplicate["status"]==status and duplicate["work_id"]==work_id):
                return duplicate["id"]
            raise ValueError(f"Update existing project #{duplicate['id']} or choose a distinct title.")
    if creating:
        project["id"] = db.execute("""INSERT INTO org_projects
            (proposer_id,manager_id,lead_id,title,body,status,created_at,updated_at)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""", (actor,manager,lead,title,body,status,now,now)).fetchone()[0]
    if status != "blocked":
        project["blocker"] = ""
    elif actor == manager and decision["status"] == "blocked":
        project["blocker"] = body
    project.update(title=title, status=status, lead_id=lead)
    return org_projects._record(db, project, now, actor, action, body, work_id, assigned=assigned)
