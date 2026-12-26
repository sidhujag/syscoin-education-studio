"""Native PostgreSQL accounting for Studio shared receipts, not private actor usage."""
from . import client_expenses
from .client_expenses import (MAX, LEGACY, _OPEN, _OK, _TERMINAL, _NATIVE, _id,
                              _number, objective_id)


_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS org_cost_usage(
        usage_ref TEXT PRIMARY KEY, objective TEXT NOT NULL, kind TEXT NOT NULL, actor TEXT NOT NULL,
        charge_ref TEXT NOT NULL, started BIGINT NOT NULL, state TEXT NOT NULL,
        inputs BIGINT, outputs BIGINT, parent_ref TEXT NOT NULL DEFAULT '')""",
    """CREATE INDEX IF NOT EXISTS org_cost_objective ON org_cost_usage(objective,started)""",
    """CREATE INDEX IF NOT EXISTS org_cost_charge ON org_cost_usage(charge_ref)""",
    """CREATE TABLE IF NOT EXISTS org_cost_receipts(
        charge_ref TEXT PRIMARY KEY, cost_micros BIGINT NOT NULL, reported BIGINT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS org_cost_outcomes(
        evidence_ref TEXT PRIMARY KEY, objective TEXT NOT NULL, verified BIGINT NOT NULL, withdrawn BIGINT)""",
)


def installed(db):
    return db.table_exists("org_cost_usage")


def install(db):
    for sql in _SCHEMA:
        db.execute(sql)


def _price(db, now, charge_ref, amount):
    saved = db.execute("""INSERT INTO org_cost_receipts VALUES(%s,%s,%s)
                         ON CONFLICT(charge_ref) DO NOTHING""", (charge_ref, _number(amount), _number(now)))
    if not saved.rowcount:
        old = db.execute("SELECT cost_micros FROM org_cost_receipts WHERE charge_ref=%s", (charge_ref,)).fetchone()
        if old[0] != amount:
            raise ValueError("A different amount is already recorded for that charge.")
    return bool(saved.rowcount)


def settle(db, now, charge_ref, cost_micros):
    """Attach a delayed final price. Replaying the same receipt cannot bill twice."""
    source = db.execute(
        "SELECT state FROM org_cost_usage WHERE charge_ref=%s", (_id(charge_ref),)).fetchone()
    if not source:
        raise ValueError("No usage is linked to that charge.")
    if source[0] == "native" and charge_ref.startswith(("study:", "session:", "operation:")):
        raise ValueError("Use the original receipt mechanism for this charge.")
    return _price(db, now, charge_ref, cost_micros)


def record(db, now, *, objective, kind, usage_ref, actor="", charge_ref=None,
           cost_micros=None, state="completed", inputs=None, outputs=None):
    """Record one portable execution, even on failure.

    A retry after an actual new send has a new usage_ref. Use the same
    charge_ref only for attempts covered by one receipt on one objective.
    A pending dispatch may acquire a result and/or price in a later transaction.
    """
    charge_ref = usage_ref if charge_ref is None else charge_ref
    for value in (objective, kind, usage_ref, charge_ref):
        _id(value)
    if _NATIVE.fullmatch(usage_ref) or _NATIVE.fullmatch(charge_ref):
        raise ValueError("Use a distinct namespace for portable executions.")
    if actor != "":
        _id(actor)
    for value in (cost_micros, inputs, outputs):
        if value is not None:
            _number(value)
    _number(now)
    if state not in (*_OPEN, *_OK, *_TERMINAL):
        raise ValueError("Choose a usage state.")
    with db.transaction():
        if db.execute("""SELECT 1 FROM org_cost_usage WHERE charge_ref=%s
                      AND (objective!=%s OR state='native') LIMIT 1""", (charge_ref, objective)).fetchone():
            raise ValueError("Another objective or native receipt already owns this charge.")
        identity = (objective, kind, actor, charge_ref)
        old = db.execute("""SELECT objective,kind,actor,charge_ref,state,inputs,outputs
                         FROM org_cost_usage WHERE usage_ref=%s""", (usage_ref,)).fetchone()
        if not old:
            db.execute("""INSERT INTO org_cost_usage(usage_ref,objective,kind,actor,charge_ref,
                          started,state,inputs,outputs) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                       (usage_ref, *identity, now, state, inputs, outputs))
        else:
            if (tuple(old[:4]) != identity or old[4] == "native"
                    or (old[4] not in _OPEN and state not in _OPEN and state != old[4])
                    or any(v is not None and p is not None and v != p
                           for p, v in zip(old[5:], (inputs, outputs)))):
                raise ValueError("A replay cannot replace the original usage.")
            db.execute("""UPDATE org_cost_usage SET state=%s,inputs=coalesce(inputs,%s),
                          outputs=coalesce(outputs,%s) WHERE usage_ref=%s""",
                       (state if old[4] in _OPEN else old[4], inputs, outputs, usage_ref))
        if cost_micros is not None:
            _price(db, now, charge_ref, cost_micros)
    return usage_ref


def outcome(db, now, *, objective, evidence_ref, withdrawn=False):
    """For trusted verifiers only. A withdrawn evidence identity stays retired."""
    _id(objective)
    _id(evidence_ref)
    _number(now)
    if type(withdrawn) is not bool:
        raise ValueError("Choose a verification state.")
    db.execute("""INSERT INTO org_cost_outcomes VALUES(%s,%s,%s,%s)
                  ON CONFLICT(evidence_ref) DO NOTHING""",
               (evidence_ref, objective, now, now if withdrawn else None))
    if db.execute("SELECT objective FROM org_cost_outcomes WHERE evidence_ref=%s",
                  (evidence_ref,)).fetchone()[0] != objective:
        raise ValueError("That evidence already belongs to another objective.")
    if withdrawn:
        db.execute("""UPDATE org_cost_outcomes SET withdrawn=coalesce(withdrawn,%s)
                      WHERE evidence_ref=%s""", (now, evidence_ref))


def portable(db):
    yield from db.execute("""SELECT objective,kind,actor,usage_ref,charge_ref,cost_micros,state,inputs,outputs
            FROM org_cost_usage LEFT JOIN org_cost_receipts USING(charge_ref) WHERE state!='native'""")


def _portable_owners(db, add=None):
    """Fold charge ownership once; objective totals are optional."""
    owners = {}
    for key, kind, actor, ref, charge, price, state, inputs, outputs in portable(db):
        # An invoice can cover several categories. Only a sole member can
        # be assigned its full price, even on a later replay.
        if owners.setdefault(charge, actor) != actor:
            owners[charge] = None
        if add is not None:
            add(key, kind, charge, price, pending=state in _OPEN,
                failed=state in _TERMINAL, inputs=inputs, outputs=outputs,
                missing_usage=kind in ("ordinary", "helper") and (inputs is None or outputs is None))
    return owners


class Ledger(client_expenses.Ledger):
    """Fold attempts from several sources into one objective and one price per charge."""

    def __init__(self, db):
        self.rows = {}
        self.prices = {}
        self.portable_owners = {}
        for key, count in db.execute("""SELECT objective,count(*) FROM org_cost_outcomes
                                         WHERE withdrawn IS NULL GROUP BY objective"""):
            self._row(key)["outcomes"] = count
        self.portable_owners = _portable_owners(db, self.add)


def summary(db, objective):
    return Ledger(db).result(_id(objective))


def current(db):
    return objective_id(db.execute("SELECT goal FROM org_control WHERE id=1").fetchone()[0])


def bind(db, now, usage_ref, kind, actor, *, parent_ref=""):
    """Pin a native source to the direction at authorization, never at receipt.

    Native state and measurements remain in their authoritative source rows.
    Do not create a second copy of a managed session's cumulative reports.
    """
    parent = parent_ref and db.execute(
        "SELECT objective FROM org_cost_usage WHERE usage_ref=%s", (parent_ref,)).fetchone()
    objective = parent[0] if parent else current(db)
    db.execute("""INSERT INTO org_cost_usage(usage_ref,objective,kind,actor,charge_ref,started,state,parent_ref)
                  VALUES(%s,%s,%s,%s,%s,%s,'native',%s) ON CONFLICT(usage_ref) DO NOTHING""",
               (usage_ref, objective, kind, actor, usage_ref, now, parent_ref))


def identities(db):
    """Private lookup for joins to native ledgers. Missing links predate this migration."""
    if not installed(db):
        return {}
    return {ref: (objective, kind, price, started) for ref, objective, kind, price, started in db.execute("""
        SELECT usage_ref,objective,kind,cost_micros,started FROM org_cost_usage
        LEFT JOIN org_cost_receipts USING(charge_ref)
        WHERE state='native' OR (kind='tools' AND usage_ref LIKE 'wasm:%')""")}


def totals(db, now):
    """Portable totals, or the combined projection in a hosted workspace."""
    from . import org_outcome_costs
    rows = []
    org_outcome_costs.snapshot(db, now, objectives=rows)
    return rows
