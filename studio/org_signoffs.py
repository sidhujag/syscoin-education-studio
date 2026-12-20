"""Receipts for accepting work and reviewing it. All writes use the caller's transaction.

A work revision can be submitted to more than one project. The submission and
the manager's decision are two different immutable updates. Neither the current
project card nor words in a review can identify that pair.
"""

_SCHEMA = """
CREATE TABLE IF NOT EXISTS org_project_signoffs(
    milestone INTEGER PRIMARY KEY REFERENCES org_milestones(id),
    method TEXT NOT NULL CHECK(method IN ('turn','migration','held','reconfirmation')),
    recorded_at INTEGER NOT NULL, through_update INTEGER NOT NULL, issue TEXT NOT NULL,
    project INTEGER REFERENCES org_projects(id),
    submission INTEGER REFERENCES org_project_updates(id),
    decision INTEGER REFERENCES org_project_updates(id),
    work INTEGER REFERENCES org_work(id), root INTEGER REFERENCES org_work(id),
    version INTEGER, author TEXT REFERENCES org_members(id), reviewer TEXT REFERENCES org_members(id),
    replaces INTEGER UNIQUE REFERENCES org_milestones(id),
    CHECK((method='held')=(decision IS NULL)),
    CHECK((method='reconfirmation')=(replaces IS NOT NULL))
)"""

# The most recent submission *as of that approval*, including unpinned rows.
# Applying the pin filter inside the MAX would silently skip a replacement.
_PAIR = """
    JOIN org_project_updates s ON s.id=(
        SELECT max(u.id) FROM org_project_updates u
        WHERE u.project_id=d.project_id AND u.id<d.id AND u.work_id IS NOT NULL)
    JOIN org_work w ON w.id=s.work_id AND w.member_id=s.member_id
    JOIN org_work root ON root.id=w.root AND root.root=root.id
        AND root.member_id=w.member_id AND root.version=1"""
_VALID = """
    d.kind='update' AND d.status='done' AND d.member_id=d.manager_id AND d.work_id IS NULL
    AND s.member_id=s.lead_id AND w.member_id!=d.member_id
    AND w.version>0 AND (w.ok IS NULL OR w.ok=1)
    AND EXISTS(SELECT 1 FROM org_projects WHERE id=d.project_id)
    AND w.created_at<=s.created_at AND s.created_at<=d.created_at
    AND NOT EXISTS(SELECT 1 FROM org_simulated_work WHERE id=w.id)"""
_FIELDS = """d.project_id AS project,s.id AS submission,d.id AS decision,w.id AS work,
             w.root,w.version,w.member_id AS author,d.member_id AS reviewer"""
_PIN = """EXISTS(SELECT 1 FROM org_attachment_pins a WHERE a.kind='update' AND a.ref=s.id
                 AND a.work_id=w.id AND a.version=w.version)"""
_KINDS = "('accepted','review')"


def _tables(db):
    return {r[0] for r in db.execute("""SELECT name FROM sqlite_master WHERE type='table'
        AND name IN ('org_project_signoffs','org_attachment_pins','org_review_events',
                     'org_project_sources','org_brief_links','org_advances','org_advance_history')""")}


def _sources(db, tables):
    """Respect the same withdrawn task and archived brief receipts as ordinary delivery."""
    from . import org_review_links
    clauses = []
    if "org_review_events" in tables:
        clauses.append(f"""NOT EXISTS(SELECT 1 FROM org_events e WHERE e.kind='work' AND e.work_id=w.id
            AND {org_review_links.unavailable(db,installed_here=True)})""")
    if "org_project_sources" in tables:
        # The printed milestone inherits the title as it stood at signoff.
        # Its source may be an older creation or rename, even after another rename.
        clauses.append(f"""NOT EXISTS(SELECT 1 FROM org_project_updates u
            JOIN org_project_sources l ON l.entry=u.id
            WHERE u.project_id=d.project_id AND u.id<=d.id AND (
                u.id IN (s.id,d.id) OR (l.part='title' AND u.title=d.title AND NOT EXISTS(
                    SELECT 1 FROM org_project_updates change WHERE change.project_id=d.project_id
                    AND change.id>u.id AND change.id<=d.id AND change.title!=u.title)))
            AND {org_review_links.source_missing(db)})""")
    if "org_brief_links" in tables:
        clauses.append("""NOT EXISTS(SELECT 1 FROM org_brief_links l
            JOIN org_briefs_workflow b ON b.project_id=l.project_id
            WHERE ((l.family='work' AND l.ref=w.id)
                   OR (l.family='update' AND l.ref IN (s.id,d.id))
                   OR (l.family='milestone' AND l.ref=org_milestones.id))
              AND (b.phase='archived' OR b.source_id IS NOT NULL))""")
    return " AND ".join(clauses) or "1"


def current(db):
    """SQL predicate on org_milestones. Safe on old, read-only hosted snapshots."""
    from . import org_repairs
    tables = _tables(db)
    other = f"org_milestones.kind NOT IN {_KINDS}"
    if not {"org_project_signoffs","org_attachment_pins"} <= tables:
        return other
    return f"""({other} OR EXISTS(
        SELECT 1 FROM org_project_signoffs c
        JOIN org_project_updates d ON d.id=c.decision {_PAIR}
        WHERE c.milestone=org_milestones.id AND {_VALID} AND {_PIN}
          AND c.project=d.project_id AND c.submission=s.id AND c.work=w.id
          AND c.version=w.version AND c.root=w.root AND c.author=w.member_id AND c.reviewer=d.member_id
          AND org_milestones.work_id=w.id AND org_milestones.created_at=d.created_at
          AND org_milestones.member_id=CASE org_milestones.kind WHEN 'accepted' THEN c.author ELSE c.reviewer END
          AND org_milestones.reference=CASE WHEN c.replaces IS NULL THEN cast(c.root AS TEXT)
              ELSE c.root||'/review/'||c.decision END
          AND NOT EXISTS(SELECT 1 FROM org_project_signoffs r WHERE r.replaces=c.milestone)
          AND {org_repairs.supported_work(db)} AND {_sources(db,tables)}))"""


def _candidate(db, row, tables):
    """An older ledger stored only actor, root, revision and approval time. Require a unique match."""
    matches = db.execute(f"""SELECT {_FIELDS} FROM org_project_updates d {_PAIR}
        WHERE {_VALID} AND d.created_at=? AND w.id=? AND cast(w.root AS TEXT)=?
          AND CASE ? WHEN 'accepted' THEN w.member_id ELSE d.member_id END=? LIMIT 2""",
        (row["created_at"],row["work_id"],row["reference"],row["kind"],row["member_id"])).fetchall()
    if len(matches)!=1:
        return None,"Ambiguous signoff" if matches else "Missing matching signoff"
    from . import org_projects
    candidate = matches[0]
    if ("org_attachment_pins" not in tables
            or not org_projects.pinned(db,"update",candidate["submission"],candidate["work"])):
        return None,"Missing exact submission pin"
    return candidate,""


def _bind(db, milestone, now, method, through, pair=None, issue="", replaces=None):
    db.execute("""INSERT INTO org_project_signoffs
        (milestone,method,recorded_at,through_update,issue,project,submission,decision,
         work,root,version,author,reviewer,replaces) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (milestone,method,now,through,issue,*(tuple(pair) if pair else (None,)*8),replaces))


def upgrade(db, now):
    """Run inside a writer transaction. Never infer a missing pin or edit an old receipt."""
    db.execute(_SCHEMA)
    tables = _tables(db)
    pending = db.execute(f"""SELECT m.* FROM org_milestones m WHERE m.kind IN {_KINDS}
        AND NOT EXISTS(SELECT 1 FROM org_project_signoffs c WHERE c.milestone=m.id)""").fetchall()
    if pending:
        db.execute("""CREATE INDEX IF NOT EXISTS org_project_decisions
            ON org_project_updates(created_at) WHERE kind='update' AND status='done'
            AND member_id=manager_id AND work_id IS NULL""")
        through = db.execute("SELECT coalesce(max(id),0) FROM org_project_updates").fetchone()[0]
        for row in pending:
            pair,issue = _candidate(db,row,tables)
            if pair:
                _bind(db,row["id"],now,"migration",pair["decision"],pair)
            else:
                _bind(db,row["id"],now,"held",through,issue=issue)
    return len(pending)


def capture(db, who, now, project):
    """Credit each role once per root. A replacement needs another explicit submission AND review."""
    from . import org_growth
    if "org_project_signoffs" not in _tables(db):
        upgrade(db,now)
    row = db.execute(f"""SELECT {_FIELDS} FROM org_project_updates d {_PAIR}
        WHERE d.id=(SELECT max(id) FROM org_project_updates WHERE project_id=? AND kind!='reassign')
          AND d.member_id=? AND d.created_at=? AND {_VALID}""",(project,who["id"],now)).fetchone()
    if not row:
        return
    from . import org_projects
    if not org_projects.pinned(db,"update",row["submission"],row["work"]):
        return
    title = db.execute("SELECT title FROM org_project_updates WHERE id=?",(row["decision"],)).fetchone()[0]
    suffix = f"off on version {row['version']} for {title.rstrip('.')}."
    eligible = current(db)
    for member,kind,label,detail in (
            (row["author"],"accepted","Work accepted",who["name"]+" signed "+suffix),
            (row["reviewer"],"review","Reviewed a colleague’s work","Signed "+suffix)):
        prior = db.execute(f"""SELECT id,c.through_update,{eligible} AS usable
            FROM org_milestones LEFT JOIN org_project_signoffs c ON c.milestone=org_milestones.id
            WHERE member_id=? AND kind=? AND (reference=? OR c.root=?) ORDER BY id DESC LIMIT 1""",
            (member,kind,str(row["root"]),row["root"])).fetchone()
        if prior and (prior["usable"] or prior["through_update"] is None or
                      row["submission"]<=prior["through_update"]):
            continue
        # Keep the old receipt, even for a reconfirmation of the exact same work.
        # Its promotion and saved model choice cannot follow the replacement.
        ref = str(row["root"])+(f"/review/{row['decision']}" if prior else "")
        key = org_growth._record(db,now,member,kind,ref,label,detail,row["work"])
        if key:
            _bind(db,key,now,"reconfirmation" if prior else "turn",row["decision"],row,
                  replaces=prior["id"] if prior else None)


def receipt(db, milestone, *, tables=None):
    if "org_project_signoffs" in (tables if tables is not None else _tables(db)):
        row = db.execute("""SELECT method,recorded_at,project,submission,decision,work,root,version,
            author,reviewer,replaces,issue FROM org_project_signoffs WHERE milestone=?""",(milestone,)).fetchone()
        if row:
            return dict(row)


def report(db):
    """Read-only audit including projected migrations and unsupported existing awards."""
    from . import org_repairs
    tables = _tables(db)
    awards,replaced = {},{}
    if "org_advances" in tables:
        awards.update(db.execute("SELECT milestone,id FROM org_advances WHERE milestone IS NOT NULL"))
    if "org_advance_history" in tables:
        replaced.update(db.execute("SELECT milestone,advance_id FROM org_advance_history"))
    results = []
    rows = db.execute(f"""SELECT id,kind,member_id,reference,created_at,work_id,
        {current(db)} AS usable FROM org_milestones WHERE kind IN {_KINDS} ORDER BY id""")
    for row in rows:
        item = dict(row)
        key = row["id"]
        item["usable"] = bool(item["usable"])
        pin = receipt(db,key,tables=tables)
        if pin:
            item["receipt"] = pin
            item["status"] = "supported" if row["usable"] else "held"
            if not row["usable"]:
                item["issue"] = pin["issue"] or "Replaced or no longer supported by its pinned evidence"
        else:
            pair,issue = _candidate(db,row,tables)
            item.update(status="would_bind" if pair else "would_hold",issue=issue)
            if pair:
                item["candidate"] = dict(pair)
                valid = db.execute(f"""SELECT {_sources(db,tables)}, {org_repairs.supported_work(db)}
                    FROM org_milestones
                    JOIN org_project_updates d ON d.id=? {_PAIR} WHERE org_milestones.id=?""",
                    (pair["decision"],key)).fetchone()
                if not valid or not valid[0]:
                    item.update(status="would_hold",issue="Source no longer available")
                elif not valid[1]:
                    item.update(status="would_hold",issue="Calculation repair still needs checks")
        if key in awards:
            item["award"] = awards[key]
        if key in replaced:
            item["reassessed_award"] = replaced[key]
        results.append(item)
    return {"reassessment":[item["award"] for item in results if "award" in item and
                            item["status"] in ("held","would_hold")],
            "counts":{state:sum(item["status"]==state for item in results)
                      for state in ("supported","held","would_bind","would_hold")},
            "milestones":results}


def next_action(db, card, work):
    """Offer editable directions only. Never create a retrospective permission or pin."""
    if card.get("held_fields") or not work:
        return
    key,lead,manager = card["id"],card["lead_id"],card["manager_id"]
    row = db.execute("""SELECT w.member_id,w.root,NOT EXISTS(
        SELECT 1 FROM org_work n WHERE n.root=w.root AND n.version>w.version) AS latest
        FROM org_work w WHERE w.id=?""",(work["id"],)).fetchone()
    if not row:
        return
    submit = card.get("unconfirmed_work")
    # A completed manager decision can be ambiguous even for a confirmed submission.
    if not submit:
        # The author can submit a corrected version of the same work. Keep
        # this request on the actual project and ignore replaced milestones.
        floor = "(SELECT max(id) FROM org_project_updates)"
        if "org_project_signoffs" in _tables(db):
            floor = f"""coalesce((SELECT through_update FROM org_project_signoffs
                        WHERE milestone=org_milestones.id),{floor})"""
        held = db.execute(f"""SELECT max({floor}) FROM org_milestones
            WHERE ((kind='accepted' AND member_id=?) OR (kind='review' AND member_id=?))
            AND NOT {current(db)}
            AND EXISTS (SELECT 1 FROM org_project_updates old JOIN org_work w ON w.id=old.work_id
                WHERE old.project_id=? AND old.id<={floor} AND w.root=? AND w.id=org_milestones.work_id)
            AND NOT EXISTS (SELECT 1 FROM org_milestones newer JOIN org_work w ON w.id=newer.work_id
                WHERE newer.kind=org_milestones.kind AND newer.member_id=org_milestones.member_id
                AND newer.id>org_milestones.id AND w.root=?)""",
            (lead,manager,key,row["root"],row["root"])).fetchone()[0]
        if held is None:
            return
        last = db.execute("""SELECT max(id) FROM org_project_updates
            WHERE project_id=? AND work_id=?""",(key,work["id"])).fetchone()[0]
        submit = not last or last<=held
    if (row["member_id"]!=lead or manager==lead or not row["latest"] or work["ok"]==0
            or work.get("media",{}).get("review")=="held"):
        return dict(stage="blocked",notice="Ask the lead for a fresh, current submission and an independent review.")
    from . import org_repairs
    if not db.execute(f"SELECT {org_repairs.supported_work(db)} FROM org_work w WHERE w.id=?",
                      (work["id"],)).fetchone()[0]:
        return dict(stage="blocked",notice="Check the calculation in the member profile or ask for a new revision.")
    target = f"Work #{work['id']} (v{work['version']})"
    project = f"Project #{key}"
    if submit or card["status"]=="done":
        return dict(stage="submit",actor=lead,
            notice="Credit needs an explicit submission and a separate manager review.",
            draft=f"Check whether {target} belongs to {project}. If it does and is still current, "
                  "explicitly attach that exact revision in a new project update. Otherwise explain what changed.")
    return dict(stage="review",actor=manager,
        notice="The new submission needs a manager review.",
        draft=f"Independently review {target} as submitted for {project}. "
              "Mark the project done only if that exact submission meets the brief.")


def main(argv=None):
    """Offline tool for an existing Studio workspace. Dry runs open the file read-only."""
    import argparse
    from contextlib import closing
    import json
    from pathlib import Path
    import sqlite3
    import time

    parser = argparse.ArgumentParser(description="Audit project milestones and migrate unambiguous signoffs.")
    parser.add_argument("workspace",type=Path,help="Existing local Studio SQLite file")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run",action="store_true",help="Preview without writing (default)")
    mode.add_argument("--apply",action="store_true",help="Add missing receipts inside one transaction")
    args = parser.parse_args(argv)
    path = args.workspace.resolve()
    if not path.is_file():
        parser.error("Choose an existing local Studio workspace.")
    uri = path.as_uri()+("?mode=rw" if args.apply else "?mode=ro")
    with closing(sqlite3.connect(uri,uri=True)) as db, db:
        db.row_factory = sqlite3.Row
        schema = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"org_milestones","org_project_updates","org_work","org_simulated_work"} <= schema:
            parser.error("Open a Studio workspace with project history first.")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if args.apply else "BEGIN")
        added = upgrade(db,int(time.time())) if args.apply else 0
        result = dict(report(db),mode="apply" if args.apply else "dry-run",added=added)
    print(json.dumps(result,indent=2))


if __name__=="__main__":
    main()
