"""Declared testnet RPC rollouts. Only the operator can supply a plan.

Owner grants bind the complete operator plan and both server registrations.
Member decisions also bind the actor, permission revision and active epoch.
The caller owns the transaction. Read paths never install or modify tables.
"""
from dataclasses import asdict
from hashlib import sha256
import json
import os
import re

from . import org_fleet, org_grants, org_rpc_maintenance as maintenance, org_rpc_runbook as rpc, org_store as store


_ACTION = "rpc_rollout"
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


def _object(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate plan field.")
    return data


def _manifest():
    # Deployment configuration only. Never interpret a message, URL, upload or file path.
    raw = os.environ.get("STUDIO_RPC_ROLLOUTS", "")
    if not raw or len(raw) > 32768:
        return ()
    try:
        config = json.loads(raw, object_pairs_hook=_object)
        if (type(config) is not dict or set(config) != {"enabled", "plans"} or config["enabled"] is not True
                or type(config["plans"]) is not list or not 1 <= len(config["plans"]) <= 16):
            return ()
        plans, jobs, slots = [], set(), set()
        for item in config["plans"]:
            if type(item) is not dict:
                return ()
            standing = "maintenance" in item
            policy = item.pop("maintenance", None)
            plan = rpc.Plan(**item)
            if (not rpc.valid(plan) or store.clean(plan.job_id, 96) != plan.job_id
                    or plan.max_cost_micros > _MAX or plan.revision > _MAX
                    or plan.expires_at > _MAX or plan.job_id in jobs or slots.intersection((plan.target, plan.peer))):
                return ()
            if standing:
                mandate = maintenance.Mandate.parse(plan, **policy)
                if mandate.alternate.job_id in jobs:
                    return ()
                jobs.add(mandate.alternate.job_id)
                plans.append(mandate)
            else:
                plans.append(plan)
            jobs.add(plan.job_id)
            slots.update((plan.target, plan.peer))
        return plans
    except (TypeError, ValueError, RecursionError):
        return ()


def plans(db, now, *, drained=False):
    """Require fresh fleet health until drain. The controller observes both nodes thereafter."""
    for plan in _manifest():
        if type(plan) is not rpc.Plan or plan.expires_at <= now:
            continue
        pair = []
        for slot in (plan.target, plan.peer):
            revision = None
            if slot.startswith("server-"):
                if not org_fleet.installed(db):
                    break
                row = db.execute("SELECT * FROM org_servers WHERE slot=?", (slot,)).fetchone()
                if not row or type(row["revision"]) is not int or row["revision"] < 1:
                    break
                if not drained and (not row["seen"] or row["issue"] or org_fleet._missing(row, now)):
                    break
                revision = row["revision"]
            pair.append([slot, revision])
        else:
            binding = _digest([pair, asdict(plan)])
            yield f"{plan.target}+{plan.peer}@{plan.revision}:{binding}", plan


def available(db, now):
    return ((scope, plan) for scope, plan in plans(db, now) if not _busy(db, plan))


def targets(db, now):
    legacy = [dict(action=_ACTION, target=scope, minimum_micros=plan.max_cost_micros,
                 label=f"Testnet RPC {plan.target} with standby {plan.peer} · revision {plan.revision}"
                       f" · {plan.previous[:12]} → {plan.candidate[:12]}")
            for scope, plan in available(db, now)]
    for entry in _mandates():
        pair = entry.binding(db, now)
        if (pair and pair[1]["service"]=="active" and not pair[1]["issue"]
                and (not _busy(db,entry.initial) or org_grants.find(db,now,entry.operator,_ACTION,pair[0]))):
            legacy.append(entry.target(pair[0]))
    return legacy


def _mandates():
    return (m for m in _manifest() if type(m) is maintenance.Mandate)


def _reference(scope, plan, grant, epoch, reason):
    return _digest([scope,asdict(plan),grant["id"],grant["revision"],epoch,reason])


def automatic(db, now):
    """Read-only scheduler choice. No model request can select automatic authority."""
    for entry in _mandates():
        pair = entry.binding(db,now)
        if not pair:
            continue
        scope, primary = pair
        grant = org_grants.find(db,now,entry.operator,_ACTION,scope)
        if (not grant or not store.settings(db)["enabled"]
                or db.execute("SELECT 1 FROM org_reading WHERE member_id=?",(entry.operator,)).fetchone()):
            continue
        selected = entry.choose(db,scope,primary,grant,installed(db))
        if not selected or _busy(db,selected[0]):
            continue
        plan, reason = selected
        spent, held, used = org_grants._usage(db,now,grant["id"])
        if (plan.max_cost_micros<=grant["max_micros"] and used<grant["day_limit"]
                and spent+held+plan.max_cost_micros<=grant["limit_micros"]):
            epoch = store.settings(db)["epoch"]
            ref = _reference(scope,plan,grant,epoch,reason)
            return entry.operator, epoch, scope, plan, grant["id"], ref


def authorized(db, now, row, plan, *, drained=False):
    if not row["scope"].startswith(maintenance.PREFIX):
        return (row["scope"],plan) in plans(db,now,drained=drained)
    for entry in _mandates():
        pair = entry.binding(db,now,drained=drained)
        if not pair or pair[0]!=row["scope"] or row["actor"]!=entry.operator:
            continue
        scope, primary = pair
        grant = org_grants.find(db,now,entry.operator,_ACTION,scope)
        pick = grant and entry.choose(db,scope,primary,grant,True,before=row["id"],
                                      isolated=plan if drained else None)
        return bool(pick and plan==pick[0] and row["reference"]==_reference(scope,plan,grant,row["epoch"],pick[1]))
    return False


def _busy(db, plan):
    if not installed(db):
        return False
    # The read-only peer cannot itself be taken down by another operation.
    return db.execute("""SELECT 1 FROM org_operations WHERE job_id=? OR
        (state IN ('queued','dispatch','attention','unknown') AND (target IN (?,?) OR peer IN (?,?)))""",
        (plan.job_id, plan.target, plan.peer, plan.target, plan.peer)).fetchone() is not None


def _choices(db, actor, context, now):
    ctl = store.settings(db)
    if (not ctl["enabled"] or context.get("reading_project") or any(key in context for key in
            ("simulation", "huddle", "group_request", "voice_request", "voice_followup"))
            or db.execute("SELECT 1 FROM org_reading WHERE member_id=?", (actor,)).fetchone()):
        return
    for scope, plan in available(db, now):
        grant = org_grants.find(db, now, actor, _ACTION, scope)
        if not grant or grant["max_micros"] < plan.max_cost_micros:
            continue
        # find() also supports read-only polling on an exhausted grant. This
        # offer is a new change. claim() repeats admission in the write transaction.
        spent, held, used = org_grants._usage(db, now, grant["id"])
        if used >= grant["day_limit"] or spent+held+plan.max_cost_micros > grant["limit_micros"]:
            continue
        ref = _digest([scope, asdict(plan), actor, grant["id"], grant["revision"], ctl["epoch"]])
        item = dict(reference=ref, target=plan.target, peer=plan.peer, revision=plan.revision,
                    previous=plan.previous[:12], candidate=plan.candidate[:12],
                    max_cost_micros=plan.max_cost_micros, expires_at=min(grant["expires_at"], plan.expires_at),
                    evidence=grant["evidence"], remedy=grant["remedy"])
        yield item, scope, plan, grant["id"], ctl["epoch"]


def offer(db, who, context, schema, now):
    actor = who["id"]
    choices = [item for item, *_ in _choices(db, actor, context, now)]
    if not choices:
        return ""
    context["rpc_rollouts"] = choices
    schema["properties"][_ACTION] = {"type": "string", "enum": [""]+[c["reference"] for c in choices]}
    schema["required"].append(_ACTION)
    return """
Leave rpc_rollout empty unless the evidence warrants one pre-approved testnet RPC change.
Choose only the reference in rpc_rollouts. Check the pair, cost ceiling, evidence requirement and
recovery plan. Studio checks the standby, drains traffic and verifies the candidate or rolls back.
A queued change is not a result. Wait for a verified receipt before claiming success."""


def apply(db, who, context, result, now):
    selected = result.get(_ACTION)
    if not selected:
        return None
    actor = who["id"]
    for item, scope, plan, grant_id, epoch in _choices(db, actor, context, now):
        if item["reference"] != selected or item not in context.get("rpc_rollouts", ()):
            continue
        key = queue(db, now, actor, epoch, scope, plan, grant_id, selected)
        if not key:
            return store.Held("RPC rollout held. Check the permission, remaining budget and existing receipts.")
        return f"Testnet RPC rollout #{key} queued for {plan.target}. Verification is pending."
    return store.Held("RPC rollout held. Check both servers, the current plan and the team permission.")


def queue(db, now, actor, epoch, scope, plan, grant_id, selected):
    _install(db)
    claim = org_grants.claim(db, now, actor, _ACTION, scope, "rpc-"+plan.job_id,
                             evidence=selected, grant_id=grant_id, max_micros=plan.max_cost_micros)
    if claim:
        return db.execute("""INSERT INTO org_operations(job_id,actor,target,peer,scope,plan,reference,claim,
                          epoch,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                          (plan.job_id, actor, plan.target, plan.peer, scope, store.compact(asdict(plan)),
                           selected, claim, epoch, now, now)).lastrowid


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
