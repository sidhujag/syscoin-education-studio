"""Historical rollout receipt settlement and owner review. Never launch a rollout."""
from dataclasses import asdict
from hashlib import sha256
import json
import re

from . import org_grants, org_store as store


_MAX = 2**53-1
_DETAIL = {"verified": "Candidate serving verified.", "rolled_back": "Previous version serving verified.",
           "recovered": "Service restarted and verified.",
           "held": "No change confirmed.", "attention": "Operator review required. Do not repeat.",
           "unknown": "Outcome unconfirmed. Check the operator journal. Do not repeat."}


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_operations'").fetchone() is not None


def owner_notices(db):
    """Retirement can precede or follow the receipt. Keep the original operator and grant intact."""
    if not installed(db):
        return
    for key, actor, state, updated in db.execute("""
            SELECT o.id,o.actor,o.state,max(o.updated,m.retired_at)
              FROM org_operations o JOIN org_members m ON m.id=o.actor
             WHERE m.active=0 AND o.state IN ('attention','unknown') ORDER BY o.id DESC"""):
        # Show only the rollout number and fixed guidance, never the plan or private receipt.
        title = f"Testnet RPC rollout #{key} · The assigned member left. {_DETAIL[state]}"
        yield dict(category="RPC rollout", id=key, lead_id=actor, title=title, status="blocked", updated_at=updated)


def _install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_operations(
        id INTEGER PRIMARY KEY, job_id TEXT UNIQUE NOT NULL, actor TEXT NOT NULL REFERENCES org_members(id),
        target TEXT NOT NULL, peer TEXT NOT NULL, scope TEXT NOT NULL, plan TEXT NOT NULL,
        reference TEXT UNIQUE NOT NULL, claim INTEGER UNIQUE NOT NULL REFERENCES org_grant_claims(id),
        epoch INTEGER NOT NULL, created INTEGER NOT NULL, deadline INTEGER,
        state TEXT NOT NULL DEFAULT 'queued', reason TEXT NOT NULL DEFAULT '', updated INTEGER NOT NULL,
        receipt TEXT NOT NULL DEFAULT '{}', resolution TEXT NOT NULL DEFAULT '{}')""")


def _digest(value):
    return sha256(store.compact(value).encode()).hexdigest()


def report(db, now, row, receipt):
    """Save even late costs. Uncertain outcomes keep both the pair and budget reserved."""
    state, cost = receipt.state, receipt.known_cost_micros
    if state in ("unknown", "attention"):
        outcome = "unknown"
    else:
        outcome = "succeeded" if state in ("verified","recovered") else "failed"
    proof = asdict(receipt)
    if not db.execute("""UPDATE org_operations SET state=?,reason=?,updated=?,receipt=?
             WHERE claim=? AND (state IN ('queued','dispatch') OR (state='unknown' AND reason='worker_interrupted'))""",
             (state, receipt.reason, now, store.compact(proof), row["claim"])).rowcount:
        return
    org_grants.finish(db, now, row["claim"], outcome, spent_micros=cost if cost or not receipt.cost_unconfirmed else None,
                      receipt=_digest(proof))
    detail = _DETAIL[state]
    if receipt.reason:
        detail += " " + receipt.reason.replace("_", " ").capitalize() + "."
    store.event(db, now, "infrastructure", "infrastructure", f"Testnet RPC rollout #{row['id']} · {state}",
                row["target"]+" · "+detail, peer=row["actor"], notify=True)


def reconcile(db, now, *, claim, reference, serving, spent_micros, journal_digest):
    """Trusted operator attestation only, after checking the journal and actual traffic."""
    if (not installed(db) or serving not in ("previous", "candidate") or type(claim) is not int
            or not isinstance(journal_digest, str) or not re.fullmatch("[a-f0-9]{64}", journal_digest)):
        raise ValueError("Check the operator receipt and confirmed serving version.")
    row = db.execute("""SELECT * FROM org_operations WHERE claim=? AND reference=?
                        AND state IN ('unknown','attention')""", (claim, reference)).fetchone()
    if not row:
        raise store.Conflict("Choose the exact unresolved operation.")
    minimum = json.loads(row["receipt"])["known_cost_micros"]
    store.integer(spent_micros, minimum, _MAX, "confirmed cumulative spend in USD micros")
    result = dict(serving=serving, spent_micros=spent_micros, journal_digest=journal_digest)
    restart = "incident" in json.loads(row["plan"])
    if restart and serving!="previous":
        raise store.Conflict("A service restart can restore only the pinned version.")
    outcome = "succeeded" if serving == "candidate" or restart else "failed"
    if not org_grants.finish(db, now, claim, outcome, spent_micros=spent_micros, receipt=journal_digest):
        raise store.Conflict("The original claim already changed.")
    db.execute("UPDATE org_operations SET state='reconciled',updated=?,resolution=? WHERE claim=?",
               (now, store.compact(result), claim))
    store.event(db, now, "infrastructure", "infrastructure", f"Testnet RPC rollout #{row['id']} reconciled",
                f"The operator confirmed the {serving} version is serving.", peer=row["actor"], notify=True)
