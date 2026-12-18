"""Fixed, opt-in RPC maintenance policy. No commands, discovery or model arguments."""
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json

from . import org_fleet, org_rpc_runbook as rpc, org_store as store


PREFIX = "rpc-care-v1:"
RESTART_LIMIT = 2


def _digest(value):
    return sha256(store.compact(value).encode()).hexdigest()


@dataclass(frozen=True)
class Mandate:
    initial: rpc.Plan
    alternate: rpc.Plan
    operator: str

    @classmethod
    def parse(cls, plan, *, operator, alternate_id, alternate_digest):
        retry = replace(plan, job_id=alternate_id, candidate=alternate_digest)
        if (not all(slot.startswith("server-") for slot in (plan.target, plan.peer))
                or not rpc.valid(retry) or retry.candidate == plan.candidate or retry.job_id == plan.job_id
                or store.clean(operator, 100, "RPC operator") != operator):
            raise ValueError("Choose two distinct releases, enrolled servers and a named operator.")
        return cls(plan, retry, operator)

    def binding(self, db, now, *, drained=False):
        """Fleet health can block action. It can never create or extend the permission."""
        plan = self.initial
        if plan.expires_at <= now or not org_fleet.installed(db):
            return
        rows = {r["slot"]:r for r in db.execute("SELECT * FROM org_servers WHERE slot IN (?,?)",
                                               (plan.target, plan.peer))}
        if len(rows)!=2 or any(type(r["revision"]) is not int or r["revision"] < 1 for r in rows.values()):
            return
        primary, peer = rows[plan.target], rows[plan.peer]
        if not drained and (any(not r["seen"] or org_fleet._missing(r,now) for r in rows.values())
                            or peer["service"]!="active" or peer["issue"]):
            return
        digest = _digest([asdict(self), primary["revision"], peer["revision"], RESTART_LIMIT])
        return PREFIX+plan.target+"+"+plan.peer+":"+digest, primary

    def target(self, scope):
        plan = self.initial
        return dict(action="rpc_rollout", target=scope, operator=self.operator,
                    minimum_micros=plan.max_cost_micros,
                    label=f"Automatic testnet RPC maintenance on {plan.target} with standby {plan.peer} · "
                          f"up to {RESTART_LIMIT} incident restarts · {plan.previous[:12]} → {plan.candidate[:12]} "
                          f"· only after verified rollback for excess errors, try {self.alternate.candidate[:12]}")

    def restart(self, scope, incident, release):
        initial = self.initial
        key = "restart-"+_digest([scope,incident,release])
        return rpc.Restart(key,initial.target,initial.peer,initial.revision,initial.genesis,release,
                           initial.expires_at,initial.max_cost_micros,initial.previous,incident)

    def choose(self, db, scope, primary, grant, installed, *, before=None, isolated=None):
        """Only the saved runbook receipt can authorize switching methods."""
        initial, release = self.initial, self.initial.previous
        choice, reason = initial, "initial"
        restarts = 0
        if installed:
            history = db.execute("""SELECT o.*,c.grant_id,c.outcome FROM org_operations o
                JOIN org_grant_claims c ON c.id=o.claim WHERE o.scope=? AND (? IS NULL OR o.id<?)
                ORDER BY o.id""",(scope,before,before))
            for row in history:
                if row["grant_id"]!=grant["id"] or row["actor"]!=self.operator:
                    return
                if row["state"]=="recovered" and row["outcome"]=="succeeded":
                    restarts += 1
                    continue
                if not choice or json.loads(row["plan"])!=asdict(choice):
                    return
                if row["state"]=="verified" and row["outcome"]=="succeeded":
                    release, choice = choice.candidate, None
                elif row["state"]=="rolled_back" and row["outcome"]=="failed":
                    receipt = json.loads(row["receipt"])
                    if choice == initial and _semantic_failure(receipt):
                        choice, reason = self.alternate, "errors_then_verified_rollback"
                    else:
                        choice = None
                else:
                    # Pending, held, ambiguous or manually reconciled. Require a new review.
                    return
        # After drain, do not interpret the expected loss of fleet health as
        # another incident. Still pin the exact choice from prior receipts.
        if isinstance(isolated, rpc.Restart):
            if restarts < RESTART_LIMIT:
                return self.restart(scope,isolated.incident,release), "incident"
        elif isolated or primary["service"]=="active" and not primary["issue"]:
            if choice:
                return choice, reason
        elif (primary["service"]=="failed" and primary["issue"]=="Monitored service failed"
              and primary["notice"] and restarts < RESTART_LIMIT):
            # Each fleet notice covers a single continuous incident, including after reopen.
            return self.restart(scope,primary["notice"],release), "incident"


def _semantic_failure(receipt):
    stages = receipt["stages"]
    return (receipt["state"]=="rolled_back" and receipt["reason"]=="errors"
            and not receipt["cost_unconfirmed"] and len(stages)>=5
            and [s["step"] for s in stages[-5:]]==["candidate","rollback","reverted","recover","recovered"]
            and stages[-5]["target"]["error_bps"]>0 and stages[-1]["target"]["serving"]
            and stages[-1]["peer"]["serving"] and all(s["status"]=="ok" for s in stages))
