"""Objective and receipt identities shared by personal SQLite stores and Studio.

The caller authenticates the source and owns the transaction. This ledger
contains only opaque IDs, counts and confirmed USD micros. No provider,
credential, prompt, financial operation or runtime import is required.
"""
from hashlib import sha256
import re
import unicodedata

MAX = 2**53 - 1
LEGACY = "unattributed"
_IDS = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,179}")
_NATIVE = re.compile(r"(?:turn|session|study|compute|voice|rental|operation|tool):[0-9]+|bill:.*")
_OPEN = ("pending", "unknown", "running", "working", "starting")
_OK = ("completed", "answered", "succeeded")
_TERMINAL = ("failed", "interrupted", "expired", "cancelled", "rejected", "limit", "unanswered")
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS org_cost_usage(
        usage_ref TEXT PRIMARY KEY, objective TEXT NOT NULL, kind TEXT NOT NULL, actor TEXT NOT NULL,
        charge_ref TEXT NOT NULL, started INTEGER NOT NULL, state TEXT NOT NULL,
        inputs INTEGER, outputs INTEGER, parent_ref TEXT NOT NULL DEFAULT '')""",
    """CREATE INDEX IF NOT EXISTS org_cost_objective ON org_cost_usage(objective,started)""",
    """CREATE INDEX IF NOT EXISTS org_cost_charge ON org_cost_usage(charge_ref)""",
    """CREATE TABLE IF NOT EXISTS org_cost_receipts(
        charge_ref TEXT PRIMARY KEY, cost_micros INTEGER NOT NULL, reported INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS org_cost_outcomes(
        evidence_ref TEXT PRIMARY KEY, objective TEXT NOT NULL, verified INTEGER NOT NULL, withdrawn INTEGER)""",
)


def objective_id(goal):
    """A stable standing objective, independent of worker, lease and Start epoch."""
    text = " ".join(unicodedata.normalize("NFC", goal).split())
    if not text:
        raise ValueError("Choose a nonempty objective.")
    return "goal:" + sha256(text.encode()).hexdigest()[:32]


def current(db):
    return objective_id(db.execute("SELECT goal FROM org_control WHERE id=1").fetchone()[0])


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_cost_usage'").fetchone())


def install(db):
    if not installed(db):
        for sql in _SCHEMA:
            db.execute(sql)


def _id(value):
    if not isinstance(value, str) or not _IDS.fullmatch(value):
        raise ValueError("Use an opaque expense identifier.")
    return value


def _number(value):
    if type(value) is not int or not 0 <= value <= MAX:
        raise ValueError("Use a nonnegative integer within the supported range.")
    return value


def _price(db, now, charge_ref, amount):
    saved = db.execute("""INSERT INTO org_cost_receipts VALUES(?,?,?)
                         ON CONFLICT(charge_ref) DO NOTHING""", (charge_ref, _number(amount), _number(now)))
    if not saved.rowcount:
        old = db.execute("SELECT cost_micros FROM org_cost_receipts WHERE charge_ref=?", (charge_ref,)).fetchone()
        if old[0] != amount:
            raise ValueError("A different amount is already recorded for that charge.")
    return bool(saved.rowcount)


def settle(db, now, charge_ref, cost_micros):
    """Attach a delayed final price. Replaying the same receipt cannot bill twice."""
    source = installed(db) and db.execute(
        "SELECT state FROM org_cost_usage WHERE charge_ref=?", (_id(charge_ref),)).fetchone()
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
    install(db)
    db.execute("SAVEPOINT record_expense")
    try:
        if db.execute("""SELECT 1 FROM org_cost_usage WHERE charge_ref=?
                      AND (objective!=? OR state='native') LIMIT 1""", (charge_ref, objective)).fetchone():
            raise ValueError("Another objective or native receipt already owns this charge.")
        identity = (objective, kind, actor, charge_ref)
        old = db.execute("""SELECT objective,kind,actor,charge_ref,state,inputs,outputs
                         FROM org_cost_usage WHERE usage_ref=?""", (usage_ref,)).fetchone()
        if not old:
            db.execute("""INSERT INTO org_cost_usage(usage_ref,objective,kind,actor,charge_ref,
                          started,state,inputs,outputs) VALUES(?,?,?,?,?,?,?,?,?)""",
                       (usage_ref, *identity, now, state, inputs, outputs))
        else:
            if (tuple(old[:4]) != identity or old[4] == "native"
                    or (old[4] not in _OPEN and state not in _OPEN and state != old[4])
                    or any(v is not None and p is not None and v != p
                           for p, v in zip(old[5:], (inputs, outputs)))):
                raise ValueError("A replay cannot replace the original usage.")
            db.execute("""UPDATE org_cost_usage SET state=?,inputs=coalesce(inputs,?),
                          outputs=coalesce(outputs,?) WHERE usage_ref=?""",
                       (state if old[4] in _OPEN else old[4], inputs, outputs, usage_ref))
        if cost_micros is not None:
            _price(db, now, charge_ref, cost_micros)
    except Exception:
        db.execute("ROLLBACK TO record_expense")
        raise
    finally:
        db.execute("RELEASE record_expense")
    return usage_ref


def outcome(db, now, *, objective, evidence_ref, withdrawn=False):
    """For trusted verifiers only. A withdrawn evidence identity stays retired."""
    _id(objective)
    _id(evidence_ref)
    _number(now)
    if type(withdrawn) is not bool:
        raise ValueError("Choose a verification state.")
    install(db)
    db.execute("""INSERT INTO org_cost_outcomes VALUES(?,?,?,?)
                  ON CONFLICT(evidence_ref) DO NOTHING""",
               (evidence_ref, objective, now, now if withdrawn else None))
    if db.execute("SELECT objective FROM org_cost_outcomes WHERE evidence_ref=?",
                  (evidence_ref,)).fetchone()[0] != objective:
        raise ValueError("That evidence already belongs to another objective.")
    if withdrawn:
        db.execute("""UPDATE org_cost_outcomes SET withdrawn=coalesce(withdrawn,?)
                      WHERE evidence_ref=?""", (now, evidence_ref))


def bind(db, now, usage_ref, kind, actor, *, parent_ref=""):
    """Pin a native source to the direction at authorization, never at receipt.

    Native state and measurements remain in their authoritative source rows.
    Do not create a second copy of a managed session's cumulative reports.
    """
    install(db)
    parent = parent_ref and db.execute(
        "SELECT objective FROM org_cost_usage WHERE usage_ref=?", (parent_ref,)).fetchone()
    objective = parent[0] if parent else current(db)
    db.execute("""INSERT INTO org_cost_usage(usage_ref,objective,kind,actor,charge_ref,started,state,parent_ref)
                  VALUES(?,?,?,?,?,?,'native',?) ON CONFLICT(usage_ref) DO NOTHING""",
               (usage_ref, objective, kind, actor, usage_ref, now, parent_ref))


def identities(db):
    """Private lookup for joins to native ledgers. Missing links predate this migration."""
    if not installed(db):
        return {}
    return {ref: (objective, kind, price, started) for ref, objective, kind, price, started in db.execute("""
        SELECT usage_ref,objective,kind,cost_micros,started FROM org_cost_usage
        LEFT JOIN org_cost_receipts USING(charge_ref)
        WHERE state='native' OR (kind='tools' AND usage_ref LIKE 'wasm:%')""")}


def portable(db):
    if installed(db):
        yield from db.execute("""SELECT objective,kind,actor,usage_ref,charge_ref,cost_micros,state,inputs,outputs
            FROM org_cost_usage LEFT JOIN org_cost_receipts USING(charge_ref) WHERE state!='native'""")


class Ledger:
    """Fold attempts from several sources into one objective and one price per charge."""

    def __init__(self, db):
        self.rows = {}
        self.prices = {}
        self.portable_owners = {}
        if installed(db):
            for key, count in db.execute("""SELECT objective,count(*) FROM org_cost_outcomes
                                         WHERE withdrawn IS NULL GROUP BY objective"""):
                self._row(key)["outcomes"] = count
            for key, kind, actor, ref, charge, price, state, inputs, outputs in portable(db):
                # The same invoice can cover several categories. Only a sole
                # member can be assigned its full price, even on a later replay.
                if self.portable_owners.setdefault(charge, actor) != actor:
                    self.portable_owners[charge] = None
                self.add(key, kind, charge, price, pending=state in _OPEN,
                         failed=state in _TERMINAL, inputs=inputs, outputs=outputs,
                         missing_usage=kind in ("ordinary", "helper") and (inputs is None or outputs is None))

    def _row(self, key):
        return self.rows.setdefault(key, dict(objective=key, attempts=0, failed=0, outcomes=0, pending=0,
            inputs=0, outputs=0, missing_usage=0, seconds=0, held_micros=0, kinds={}))

    def add(self, key, kind, charge, price, *, attempts=1, outcomes=0, failed=False,
            unknown=False, pending=False, inputs=0, outputs=0, held_micros=0, seconds=0, missing_usage=0):
        row = self._row(key)
        row["attempts"] += attempts
        row["kinds"][kind] = row["kinds"].get(kind, 0) + attempts
        row["failed"] += int(failed)
        row["outcomes"] += int(outcomes)
        row["pending"] += int(pending)
        row["inputs"] += inputs or 0
        row["outputs"] += outputs or 0
        row["missing_usage"] += int(missing_usage)
        row["seconds"] += seconds
        row["held_micros"] += held_micros
        if charge is not None:
            charges = self.prices.setdefault(key, {})
            prior = charges.get(charge)
            if prior is not None and prior[0] != price:
                # A contradictory historical receipt cannot establish a price.
                charges[charge] = (None, True)
            else:
                charges[charge] = (price, unknown or price is None or bool(prior and prior[1]))

    def result(self, key):
        row = dict(self._row(key))
        prices = self.prices.get(key, {})
        row["charges"] = len(prices)
        row["unknown"] = sum(unconfirmed for _, unconfirmed in prices.values())
        amounts = [p for p, _ in prices.values() if p is not None]
        cost = row["reported_micros"] = sum(amounts) if amounts else None
        n = row["outcomes"]
        row["per_outcome_micros"] = ((cost + n // 2) // n if n and cost is not None
            and not row["unknown"] and not row["pending"] else None)
        return row


def totals(db, now):
    """Portable totals, or the combined projection in a hosted workspace."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_control'").fetchone():
        from . import org_outcome_costs
        rows = []
        org_outcome_costs.snapshot(db, now, objectives=rows)
        return rows
    ledger = Ledger(db)
    return [ledger.result(key) for key in sorted(ledger.rows)]


def summary(db, objective):
    """Personal-store summary in exact integer USD micros. No workspace is required."""
    return Ledger(db).result(_id(objective))
