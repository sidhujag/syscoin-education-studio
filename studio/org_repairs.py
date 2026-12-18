"""Proof of a local calculation repair, tied to two immutable work revisions."""

from dataclasses import dataclass
import json

from . import org_review_links, org_store as store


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
UNPREPARED = object()


def _visible(db, work_ids):
    """Use the creation events of the exact revisions, never a nearby task."""
    if not org_review_links.installed(db):
        return "1"
    return f"""NOT EXISTS(SELECT 1 FROM org_events e WHERE e.kind='work'
        AND e.work_id IN ({work_ids}) AND {org_review_links.unavailable(db,installed_here=True)})"""


def _failure(db, work, actor):
    return db.execute(f"""SELECT f.*, {_visible(db,'f.id')} AS available
        {_PAIR}""",(work,actor)).fetchone()


def _verified(db):
    # This predicate also works on read-only snapshots predating replay receipts.
    # A successful run with the original input is itself the required replay.
    tables = {r[0] for r in db.execute("""SELECT name FROM sqlite_master
                  WHERE name IN ('org_calculation_replays','org_simulated_work')""")}
    if "org_simulated_work" not in tables:
        return "0"
    replay = "0"
    if "org_calculation_replays" in tables:
        replay = """EXISTS(SELECT 1 FROM org_calculation_replays r
                         WHERE r.work=w.id AND r.failed=f.id AND r.passed=1)"""
    return f"""w.ok=1 AND w.kind=f.kind AND w.kind IN ('program','chart')
            AND w.source_code!='' AND f.source_code!='' AND w.source_code!=f.source_code
            AND json_valid(f.input_data) AND json_valid(w.input_data) AND json_valid(w.output)
            AND NOT EXISTS(SELECT 1 FROM org_simulated_work WHERE id IN (w.id,f.id))
            AND {_visible(db,'f.id,w.id')}
            AND (w.input_data=f.input_data OR {replay})"""


def current(db):
    """A label or manager vote alone never establishes a repair."""
    # Other practice entries copy the title of the work they cite too.
    return f"""(CASE WHEN org_milestones.kind IN ('experiment','input_correction','unconfirmed','handoff')
        THEN {_visible(db,'org_milestones.work_id')}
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


@dataclass(frozen=True, repr=False)
class _Replay:
    failed: int
    kind: str
    source: str
    fixture: str
    passed: bool


def _replay(failed, candidate):
    if (not failed or not failed["input_data"] or failed["kind"]!=candidate["kind"]
            or failed["input_data"]==candidate["input_data"]):
        return
    from . import org_work
    kind, code, fixture = candidate["kind"], candidate["source_code"], failed["input_data"]
    try:
        # Exactly the same local runner, output checks and chart validation as
        # the candidate's own run. Never refresh a reading to reconstruct data.
        passed = org_work.calculation(kind,code,json.loads(fixture))["ok"]
    except (ValueError, TypeError, RecursionError, OverflowError):
        passed = False
    return _Replay(failed["id"],kind,code,fixture,passed)


def prepare(path, actor, spec):
    """Run a second local check only for a revised calculation with new data."""
    if spec and spec["ok"] and spec["revision_of"]:
        with store.database(path) as db:
            failed = _failure(db,spec["revision_of"],actor)
            if not failed or not failed["available"]:
                return
            if (prior:=_prior(db,actor,failed["root"])) and prior["supported"]:
                return
        spec["_replay"] = _replay(failed,spec)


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
    prior = _prior(db,actor,root)
    if prior and prior["supported"]:
        return
    # Internal callers that prepared work directly may have no worker preflight.
    # The ordinary worker always supplies its decision, including an empty check.
    if replay is UNPREPARED:
        if (db.execute("SELECT 1 FROM sqlite_master WHERE name='org_calculation_replays'").fetchone()
                and db.execute("SELECT 1 FROM org_calculation_replays WHERE work=?",(ident,)).fetchone()):
            return
        replay = _replay(failed,work)
    if (isinstance(replay,_Replay) and replay.failed==failed["id"] and replay.kind==work["kind"]
            and replay.source==work["source_code"] and replay.fixture==failed["input_data"]):
        db.execute(_SCHEMA)
        db.execute("INSERT OR IGNORE INTO org_calculation_replays VALUES(?,?,?)",
                   (ident,replay.failed,replay.passed))
    if not proof(db,ident,actor):
        corrected = (not failed["input_data"] or
                     (failed["input_data"]!=work["input_data"] and failed["source_code"]==work["source_code"]))
        return _record(db,now,actor,"input_correction" if corrected else "unconfirmed",
                       root,"Ran with revised input" if corrected else "Revised a calculation",
                       label+f" ran locally. A repair of Work #{failed['id']} is unconfirmed.",ident)
    # Keep a held legacy award and its review history intact. A new proof on
    # the same root can restore the level only after independent reassessment.
    reference = f"{root}/repair/{ident}" if prior else root
    return _record(db,now,actor,"repair",reference,"Repaired a calculation",
                   label+f" ran on the failed input from Work #{failed['id']}. Check the result.",ident)
