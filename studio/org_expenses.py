"""Hosted ledger bindings. Portable execution and receipt accounting are shared with agents."""
from .client_expenses import (MAX, LEGACY, Ledger, _OPEN, _TERMINAL, _price, _portable_owners,
                              install, installed, objective_id, outcome, portable,
                              record, settle, summary)


def current(db):
    return objective_id(db.execute("SELECT goal FROM org_control WHERE id=1").fetchone()[0])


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


def totals(db, now):
    """Portable totals, or the combined projection in a hosted workspace."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_control'").fetchone():
        from . import org_outcome_costs
        rows = []
        org_outcome_costs.snapshot(db, now, objectives=rows)
        return rows
    ledger = Ledger(db)
    return [ledger.result(key) for key in sorted(ledger.rows)]
