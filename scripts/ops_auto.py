"""One owner decision, a fixed two-release operator policy and two real loopback outages."""
from dataclasses import asdict
import json
import os
from types import SimpleNamespace

from scripts import ops_node, ops_probe
from scripts.ops_pilot import ACTOR, PRIMARY, STANDBY, Controller, _healthy, _outage, _receipt, _require
from scripts.ops_pilot import _restored, _sample
from studio import cloud_learning, cloud_operations, org_grants, org_rpc_maintenance as maintenance
from studio import org_rpc_runbook as rpc, org_store as store


class StandingController(Controller):
    """Accept only the releases prepared at startup and an exact restart for a stopped fixture."""
    def __init__(self, swarm, primary, standby, journal):
        super().__init__(swarm, primary, standby, journal)
        options = dict(operator=ACTOR, alternate_id="pilot-retry", alternate_digest=ops_node.digest("indexed"))
        plan = rpc.Plan("pilot-first", PRIMARY, STANDBY, 1, ops_probe.expected(0),
                        ops_node.digest("baseline"), ops_node.digest("stale"), self.now()+180, 0, True, True)
        self.mandate = maintenance.Mandate.parse(plan, **options)
        self.next = self.plan = None
        os.environ["STUDIO_RPC_ROLLOUTS"] = json.dumps(dict(enabled=True, plans=[dict(asdict(plan),maintenance=options)]))

    def exchange(self, request):
        if request["step"]=="preflight" and request["request_id"] not in self.receipts:
            given = request["plan"]
            if "incident" in given:
                with store.database(self.swarm.db_path) as db:
                    scope, primary = self.mandate.binding(db,self.now())
                digest = self.primary.last_serving["version"]
                plan = self.mandate.restart(scope,primary["notice"],digest)
                release = next(r for r in ops_node.RELEASES if ops_node.digest(r)==digest)
            elif given == asdict(self.mandate.initial):
                plan, release = self.mandate.initial, "stale"
            else:
                plan, release = self.mandate.alternate, "indexed"
            _require(given==asdict(plan), "Outside the registered maintenance options.")
            self.plan, self.release = plan, release
            self.sequence, self.observed, self.next, self.drained = 0, 0, "preflight", False
        return super().exchange(request)


def _poll(controller):
    """Let the ordinary scheduler select and revalidate the next permitted action."""
    swarm, now = controller.swarm, controller.now()
    with store.database(swarm.db_path) as db:
        _require(cloud_operations.due(db,swarm,now), "No eligible maintenance.")
    _require(cloud_operations.tick(SimpleNamespace(swarm=swarm), clock=controller.now), "No maintenance dispatch.")
    store.init(swarm.db_path, controller.now())


def _approval(controller):
    for node in (controller.primary,controller.standby):
        _require(_healthy(node.read(),ops_node.digest("baseline"),True), "Pre-approval checks failed.")
        _sample(controller,node,"active")
    swarm, now = controller.swarm, controller.now()
    with store.database(swarm.db_path,write=True) as db:
        board = cloud_learning._scope(db,now)
        option, = board["targets"]
        _require(not cloud_operations.due(db,swarm,now), "A deployment plan cannot grant authority.")
        permission = dict(action="grant", operation="rpc_rollout", request_id="pilot-authorization",
                          scope=board["scope"], actor=ACTOR, team=False, target=option["target"],
                          day_limit=4, expires_at=now+3600, max_micros=0, limit_micros=0, confirm=True,
                          evidence="An independent serving standby and fresh block checks for every change.",
                          remedy="Restore the verified version in isolation. Keep unconfirmed service out of traffic.")
        return cloud_learning.decide(db,now,permission)["result"]


def _restore(controller, version):
    baseline, incident, peer = _outage(controller,version)
    _poll(controller)
    plan = controller.plan
    _require(type(plan) is rpc.Restart and plan.incident==incident, "Restart did not match this incident.")
    with store.database(controller.swarm.db_path) as db:
        row = db.execute("SELECT * FROM org_operations WHERE job_id=?", (plan.job_id,)).fetchone()
        _require(row["state"]=="recovered", "Restart was not verified.")
    proof = _restored(controller,version,incident,peer)
    return baseline, dict(proof, job=plan.job_id, claim=row["claim"],
                          stages=[step["step"] for step in json.loads(row["receipt"])["stages"]])


def maintain(controller):
    grant = _approval(controller)
    baseline, recovery = _restore(controller, controller.mandate.initial.previous)
    _poll(controller)
    first = _receipt(controller,grant)
    _require(first["reason"]=="errors" and first["canary"]["mismatches"], "Expected an incorrect block sample.")
    _poll(controller)
    retry = _receipt(controller,grant)
    _require(controller.plan==controller.mandate.alternate and retry["state"]=="verified", "Retry was not verified.")
    _, second = _restore(controller,controller.plan.candidate)
    _require(second["restored"]["results_sha256"]==retry["primary"]["results_sha256"]
             and second["restored"]["sqlite_vm_steps"]==retry["primary"]["sqlite_vm_steps"],
             "The verified optimization did not survive restart.")
    swarm = controller.swarm
    _require(not cloud_operations.tick(SimpleNamespace(swarm=swarm),clock=controller.now), "Unexpected repeat.")
    with store.database(swarm.db_path) as db:
        saved, = org_grants.view(db, controller.now())
        claims = [dict(row) for row in db.execute("""SELECT id,grant_id,actor,outcome,spent_micros
                   FROM org_grant_claims ORDER BY id""")]
        _require(len(claims)==4 and all(c["grant_id"]==grant["id"] and c["spent_micros"]==0 for c in claims)
                 and [c["outcome"] for c in claims]==["succeeded","failed","succeeded","succeeded"]
                 and not db.execute("SELECT 1 FROM org_turns").fetchone(), "Unexpected permission or usage.")
    return baseline, recovery, first, retry, dict(
        mandate=asdict(controller.mandate), grants=[saved], claims=claims, recoveries=[recovery,second],
        cost_micros=sum(c["spent_micros"] for c in claims), model_calls=0, owner_interventions=0,
        simulated_admin_actions=["Provision both release digests and recovery bounds", "Start",
                                 "Approve standing maintenance once", "Stop"],
        injected_faults=["Baseline process exited", "Indexed process exited"],
        method_change=dict(rejected=first["canary"]["version"], selected=retry["canary"]["version"],
                           reason="Excess block errors followed by verified rollback.", failed_claim=first["claim"],
                           mismatches=first["canary"]["mismatches"], verified_claim=retry["claim"]),
        outcome="Restored the primary, rejected stale answers, verified rollback and preserved the indexed retry "
                "through a second outage.")
