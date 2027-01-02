"""Synthetic seeding of exact recorded historical Work receipts in tests only.

These helpers reproduce the retired hosted writer to make lawful archive
fixtures. Current Studio runtime does not infer or create this older evidence.
"""
from studio import org_projects, org_signoffs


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
