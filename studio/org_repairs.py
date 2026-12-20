"""Separate a local execution from a repair supported by checked examples."""

import json

from . import org_repair_cases as checks, org_review_links, org_store as store


# Freeze the first failure with saved input. A parse error has no executable
# fixture and can only document an input correction until a real run fails.
# The anchor w is the parent during preparation and the successful work at commit.
_FIRST = """SELECT id FROM org_work WHERE root=w.root AND ok=0
            AND version<=w.version ORDER BY input_data='',version LIMIT 1"""
_PAIR = f"""FROM org_work w JOIN org_work f ON f.id=({_FIRST})
            WHERE w.id=? AND w.member_id=? AND f.member_id=w.member_id"""
_SCHEMA = """CREATE TABLE IF NOT EXISTS org_calculation_replays(
    work INTEGER PRIMARY KEY REFERENCES org_work(id),
    failed INTEGER NOT NULL REFERENCES org_work(id),
    passed INTEGER NOT NULL CHECK(passed IN (0,1)))"""
_CHECKS = """CREATE TABLE IF NOT EXISTS org_calculation_checks(
    id INTEGER PRIMARY KEY, work INTEGER NOT NULL REFERENCES org_work(id),
    failed INTEGER NOT NULL REFERENCES org_work(id), at INTEGER NOT NULL,
    method TEXT NOT NULL CHECK(method IN ('arithmetic','owner','none')),
    status TEXT NOT NULL CHECK(status IN ('checked','mismatch','unconfirmed')),
    cases TEXT NOT NULL CHECK(json_valid(cases)),
    CHECK(status!='checked' OR (method!='none' AND json_array_length(cases) BETWEEN 3 AND 5)))"""
UNPREPARED = object()


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_calculation_checks'").fetchone())


def _install(db):
    db.execute(_CHECKS)
    db.execute("CREATE INDEX IF NOT EXISTS org_calculation_work ON org_calculation_checks(work,id)")


def _visible(db, work_ids, *, check_briefs=True):
    """Use the creation events of the exact revisions, never a nearby task."""
    clauses = []
    if org_review_links.installed(db):
        # Staffing and review already nest this predicate inside several
        # queries. Join the receipts so SQLite 3.40 can parse the full query.
        clauses.append(f"""NOT EXISTS(SELECT 1 FROM org_events e
            JOIN org_review_events l ON l.event=e.id
            LEFT JOIN org_sessions ON {org_review_links.current_source(db)}
            WHERE e.kind='work' AND e.work_id IN ({work_ids}) AND org_sessions.id IS NULL)""")
    if check_briefs and db.execute("SELECT 1 FROM sqlite_master WHERE name='org_brief_links'").fetchone():
        clauses.append(f"""NOT EXISTS(SELECT 1 FROM org_brief_links l
            JOIN org_briefs_workflow b ON b.project_id=l.project_id
            WHERE l.family='work' AND l.ref IN ({work_ids})
            AND (b.phase='archived' OR b.source_id IS NOT NULL))""")
    return " AND ".join(clauses) or "1"


def _failure(db, work, actor):
    return db.execute(f"""SELECT f.*, {_visible(db,'f.id')} AS available
        {_PAIR}""",(work,actor)).fetchone()


def _eligible(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_simulated_work'").fetchone():
        return "0"
    return f"""w.ok=1 AND w.kind=f.kind AND w.kind IN ('program','chart')
            AND w.member_id=f.member_id AND w.source_code!='' AND f.source_code!=''
            AND w.source_code!=f.source_code AND json_valid(f.input_data)
            AND json_valid(w.input_data) AND json_valid(w.output)
            AND NOT EXISTS(SELECT 1 FROM org_simulated_work WHERE id IN (w.id,f.id))
            AND {_visible(db,'f.id,w.id')}"""


def _executed(db, *, recheck=False):
    replay = "0"
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_calculation_replays'").fetchone():
        # Keep the first execution intact. A checked owner receipt includes
        # a fresh execution of the original failure, even after a timeout.
        passed = "(r.passed=1 OR c.method='owner')" if recheck else "r.passed=1"
        replay = f"""EXISTS(SELECT 1 FROM org_calculation_replays r
                         WHERE r.work=w.id AND r.failed=f.id AND {passed})"""
    return f"({_eligible(db)} AND (w.input_data=f.input_data OR {replay}))"


def _verified(db):
    # Old snapshots may have no check receipts. An execution alone never suffices.
    if not installed(db):
        return "0"
    return f"""EXISTS(SELECT 1 FROM org_calculation_checks c
        WHERE c.id=(SELECT max(id) FROM org_calculation_checks WHERE work=w.id)
          AND c.failed=f.id AND c.status='checked' AND {_executed(db,recheck=True)}
          AND json_extract(c.cases,'$[0].origin')='failure'
          AND NOT EXISTS(SELECT 1 FROM json_each(c.cases) j
                         WHERE json_type(j.value,'$.passed') IS NOT 'true'
                            OR json_type(j.value,'$.actual') IS NULL
                            OR json_type(j.value,'$.expected') IS NULL))"""


def supported_work(db, *, handoff=False):
    """Other awards on w must not turn the same unchecked repair into credit."""
    # Signoff already has w in scope, handoff starts at the milestone.
    source = (f"org_work w JOIN org_work f ON f.id=({_FIRST}) WHERE w.id=org_milestones.work_id"
              if handoff else f"org_work f WHERE f.id=({_FIRST})")
    return f"""NOT EXISTS(SELECT 1 FROM {source}
        AND w.kind IN ('program','chart') AND NOT {_verified(db)})"""


def current(db):
    """A label or manager vote alone never establishes a repair."""
    # Other practice entries copy the title of the work they cite too.
    return f"""(CASE WHEN org_milestones.kind='handoff' THEN
        {_visible(db,'org_milestones.work_id')} AND {supported_work(db,handoff=True)}
        WHEN org_milestones.kind IN ('experiment','input_correction','unconfirmed')
        THEN {_visible(db,'org_milestones.work_id',check_briefs=False)}
        WHEN org_milestones.kind='repair' THEN EXISTS(
        SELECT 1 FROM org_work w JOIN org_work f ON f.id=({_FIRST})
        WHERE w.id=org_milestones.work_id AND w.member_id=org_milestones.member_id
          AND f.member_id=w.member_id AND w.created_at=org_milestones.created_at
          AND org_milestones.reference IN (cast(w.root AS TEXT), w.root||'/repair/'||w.id)
          AND NOT EXISTS(SELECT 1 FROM org_milestones newer
              WHERE newer.member_id=w.member_id AND newer.kind='repair' AND newer.id>org_milestones.id
                AND newer.reference=w.root||'/repair/'||newer.work_id)
          AND {_verified(db)}) ELSE 1 END)"""


def proof(db, work, actor):
    row = db.execute(f"""SELECT f.id AS failed_work, f.version AS failed_version,
            w.version AS repaired_version, w.input_data!=f.input_data AS separate_replay
            {_PAIR} AND {_verified(db)}""", (work, actor)).fetchone()
    return dict(row) if row else None


def _prior(db, actor, root):
    return db.execute(f"""SELECT {current(db)} AS supported FROM org_milestones
        WHERE member_id=? AND kind='repair' AND (reference=? OR reference LIKE ?)
        ORDER BY supported DESC LIMIT 1""",(actor,str(root),f"{root}/repair/%")).fetchone()


def _save(db, work, now, replay):
    if replay.fixture != replay.supplied:
        db.execute(_SCHEMA)
        db.execute("INSERT OR IGNORE INTO org_calculation_replays VALUES(?,?,?)",
                   (work,replay.failed,replay.executed))
    db.execute("""INSERT INTO org_calculation_checks(work,failed,at,method,status,cases)
        VALUES(?,?,?,?,?,?)""",(work,replay.failed,now,replay.method,replay.status,replay.cases))


def upgrade(db, now):
    """Qualify only exact, previously executed arithmetic guards. No subprocess or model."""
    _install(db)
    rows = db.execute(f"""SELECT DISTINCT w.id FROM org_milestones m
        JOIN org_work w ON w.id=m.work_id JOIN org_work f ON f.id=({_FIRST})
        WHERE m.kind='repair' AND w.member_id=m.member_id
        AND NOT EXISTS(SELECT 1 FROM org_calculation_checks c WHERE c.work=w.id)
        AND {_executed(db)}""").fetchall()
    for (ident,) in rows:
        work = db.execute("SELECT * FROM org_work WHERE id=?", (ident,)).fetchone()
        failed = _failure(db, ident, work["member_id"])
        check = checks.evaluate(failed, work, historical=True)
        if check:
            _save(db, ident, now, check)


def prepare(path, actor, spec):
    """Run local controls before taking the workspace writer lock."""
    if spec and spec["ok"] and spec["revision_of"]:
        with store.database(path) as db:
            failed = _failure(db,spec["revision_of"],actor)
            if not failed or not failed["available"]:
                return
        spec["_replay"] = checks.evaluate(failed,spec)


def _credit(db, actor, work, failed):
    from .org_growth import _record
    ident, root = work["id"], work["root"]
    prior = _prior(db,actor,root)
    if prior and prior["supported"]:
        return
    # Reassessment of an unsupported award needs a new proof, never a second
    # raise. A rechecked legacy award on this exact work already has a receipt.
    reference = f"{root}/repair/{ident}" if prior else root
    return _record(db,work["created_at"],actor,"repair",reference,"Repaired a calculation",
                   f"{work['title']} · v{work['version']} matched the checks for Work #{failed['id']}.",ident)


def capture(db, actor, now, work, replay):
    from .org_growth import _record
    ident, root = work["id"], work["root"]
    label = f"{work['title']} · v{work['version']}"
    failed = _failure(db,ident,actor)
    if not failed:
        return _record(db,now,actor,"experiment",root,"Ran a calculation",
                       label+" ran locally. The result still needs interpretation.",ident)
    if not failed["available"]:
        return
    if not installed(db):
        _install(db)
    if db.execute("SELECT 1 FROM org_calculation_checks WHERE work=?",(ident,)).fetchone():
        return
    # Internal callers may have prepared work directly. The ordinary worker
    # always passes its preflight, including an explicit missing check.
    if replay is UNPREPARED:
        replay = checks.evaluate(failed,work)
    if isinstance(replay, checks.Replay) and replay.matches(failed,work):
        _save(db, ident, now, replay)
    if proof(db,ident,actor):
        return _credit(db, actor, work, failed)
    corrected = (not failed["input_data"] or
                 (failed["input_data"]!=work["input_data"] and failed["source_code"]==work["source_code"]))
    return _record(db,now,actor,"input_correction" if corrected else "unconfirmed",
                   root,"Ran with revised input" if corrected else "Revised a calculation",
                   label+f" ran locally. A repair of Work #{failed['id']} is unconfirmed.",ident)


def _latest(db, work):
    if installed(db):
        return db.execute("SELECT * FROM org_calculation_checks WHERE work=? ORDER BY id DESC LIMIT 1",
                          (work,)).fetchone()


def cards(db, actor, *, work=None, limit=6):
    """A bounded review of eligible artifacts only. Never copy source, body or reader data."""
    ready = installed(db)
    rows = db.execute(f"""SELECT w.id AS work,w.version AS repaired_version,
        f.id AS failed_work,f.version AS failed_version,{_verified(db)} AS checked
        FROM org_work w JOIN org_work f ON f.id=({_FIRST})
        WHERE w.member_id=? AND (? IS NULL OR w.id=?) AND {_eligible(db)}
        ORDER BY w.id DESC LIMIT ?""",(actor,work,work,limit))
    result = []
    for ident, version, failed, prior, checked in rows:
        row = _latest(db, ident)
        status = "checked" if checked else "mismatch" if row and row["status"]=="mismatch" else "unconfirmed"
        result.append(dict(work=ident,failed_work=failed,repaired_version=version,failed_version=prior,
            status=status,revision=row["id"] if row else 0,method=row["method"] if row else "none",
            cases=json.loads(row["cases"]) if row else [],can_check=ready and not checked))
    return result


def _selection(db, data):
    if (set(data)!={"action","request_id","version","revision","work","failed_work","expected","controls"}
            or any(type(data[k]) is not int or not low <= data[k] < 2**63
                   for k,low in (("work",1),("failed_work",1),("revision",0),("version",1)))):
        raise ValueError("Choose a calculation and supply the expected result and fresh examples.")
    work = db.execute("""SELECT w.* FROM org_work w JOIN org_members m ON m.id=w.member_id
        WHERE w.id=? AND m.active AND NOT EXISTS(
            SELECT 1 FROM org_reading r WHERE r.member_id=w.member_id)""",(data["work"],)).fetchone()
    if work and store.settings(db)["version"] == data["version"]:
        actor = work["member_id"]
        rows = cards(db, actor, work=work["id"])
        if (rows and rows[0]["can_check"] and rows[0]["revision"] == data["revision"]
                and rows[0]["failed_work"] == data["failed_work"]):
            return work, _failure(db, work["id"], actor)
    raise store.Conflict("Review the current calculation and its checks.")


def prepare_owner(path, data):
    with store.database(path) as db:
        if db.execute("SELECT 1 FROM org_receipts WHERE request_id=?",(data["request_id"],)).fetchone():
            return
        work, failed = _selection(db, data)
    examples = checks.owner_examples(data["expected"], data["controls"], failed, work)
    return checks.evaluate(failed, work, owner=examples)


def owner(db, now, data, replay):
    """Commit only the exact owner's offer while both sources are current."""
    work, failed = _selection(db, data)
    if not replay or not replay.matches(failed, work):
        raise store.Conflict("Review the current calculation.")
    if not installed(db):
        _install(db)
    _save(db, work["id"], now, replay)
    passed = bool(proof(db,work["id"],work["member_id"]))
    if passed:
        _credit(db,work["member_id"],work,failed)
    return dict(work=work["id"],passed=passed)
