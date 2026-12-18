"""One approved, reversible testnet RPC change. No discovery, credentials or shell.

The scheduler owns the durable job claim and grant. The local controller must
bind that claim to one plan, check the observation sequence before changing
anything, and deduplicate each step. An unknown receipt requires reconciliation.
"""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import re
import time


@dataclass(frozen=True)
class Plan:
    job_id: str
    target: str
    peer: str
    revision: int
    genesis: str
    previous: str
    candidate: str
    expires_at: int
    max_cost_micros: int
    rollback_tested: bool
    data_compatible: bool


@dataclass(frozen=True)
class Restart:
    """Start only a confirmed stopped primary, isolated, on its last verified version."""
    job_id: str
    target: str
    peer: str
    revision: int
    genesis: str
    previous: str
    expires_at: int
    max_cost_micros: int
    standby: str
    incident: int


@dataclass(frozen=True)
class Receipt:
    state: str
    reason: str
    stages: tuple
    known_cost_micros: int
    cost_unconfirmed: bool


class Unavailable(Exception):
    """The local integration definitely did not launch."""


_ACTIONS = {"drain": "drain", "apply": "apply_candidate", "restore": "restore_candidate",
            "isolate": "drain", "rollback": "apply_previous", "recover": "restore_previous",
            "quarantine": "drain"}
_READS = {"preflight","drained","candidate","served","isolated","reverted","recovered","contained"}
_DIGEST = re.compile(r"[0-9a-f]{64}")
_SLOT = re.compile(r"(?:server-[0-9a-f]{16}|testnet-rpc-[a-z0-9]{1,24})")
_ID = re.compile(r"[A-Za-z0-9_-]{1,96}")
_MAX = 2**63-1


def _matches(pattern, value):
    return type(value) is str and bool(pattern.fullmatch(value))


def _integer(value, minimum=0):
    return type(value) is int and minimum <= value <= _MAX


def _identity(plan):
    return (_matches(_ID,plan.job_id) and _matches(_SLOT,plan.target)
            and _matches(_SLOT,plan.peer) and plan.peer != plan.target
            and all(_matches(_DIGEST,v) for v in (plan.genesis, plan.previous))
            and _integer(plan.revision,1) and _integer(plan.expires_at,1) and _integer(plan.max_cost_micros))


def valid(plan):
    return (type(plan) is Plan and _identity(plan) and _matches(_DIGEST,plan.candidate)
            and plan.previous != plan.candidate
            and plan.rollback_tested is True and plan.data_compatible is True)


def _restart(plan):
    return (type(plan) is Restart and _identity(plan) and _matches(_DIGEST,plan.standby)
            and _integer(plan.incident,1))


def _digest(data):
    return sha256(json.dumps(data,sort_keys=True,separators=(",",":")).encode()).hexdigest()


@dataclass(frozen=True)
class Request:
    plan: Plan | Restart
    step: str
    sequence: int
    remaining_micros: int

    def payload(self):
        restart = _restart(self.plan)
        if (not (valid(self.plan) or restart) or not _integer(self.sequence)
                or not _integer(self.remaining_micros) or self.remaining_micros > self.plan.max_cost_micros
                or (self.step == "preflight") != (self.sequence == 0)):
            raise ValueError("Invalid RPC operation")
        if restart:
            if self.step not in ("preflight","restart","reverted","recover","recovered","quarantine","contained"):
                raise ValueError("Invalid recovery operation")
            scope = "redundant-testnet-restart-v1"
        else:
            scope = "redundant-testnet-rpc-v1"
        action = ("start_previous_isolated" if restart and self.step == "restart" else
                  "observe" if self.step in _READS else _ACTIONS[self.step])
        data = dict(scope=scope, action=action, **asdict(self))
        return dict(request_id=_digest(data), **data)


_METRICS = ("height","tip_age_s","peers","requests","error_bps","p95_ms","in_flight")


def _node(row, slot):
    return (type(row) is dict and row.get("slot") == slot and row.get("network") == "testnet"
            and row.get("role") == "rpc" and _matches(_ID,row.get("domain"))
            and _matches(_DIGEST,row.get("genesis")) and _matches(_DIGEST,row.get("version"))
            and all(type(row.get(k)) is bool for k in ("ready","serving","spare_capacity"))
            and all(_integer(row.get(k)) for k in _METRICS) and row["error_bps"] <= 10000)


def _failure(node, peer, plan):
    if node["genesis"] != plan.genesis:
        return "chain"
    if not node["ready"] or node["requests"] < 100:
        return "readiness"
    if not node["height"] or node["tip_age_s"] > 300 or abs(node["height"] - peer["height"]) > 2:
        return "tip"
    if node["peers"] < 4 or 2 * node["peers"] < peer["peers"]:
        return "peers"
    if node["error_bps"] > min(100, peer["error_bps"] + 25):
        return "errors"
    if not 0 < node["p95_ms"] <= min(1000, max(200, 2 * peer["p95_ms"])):
        return "latency"
    return ""


class _Stop(Exception):
    pass


class _Run:
    def __init__(self, plan, runner, authorized, clock):
        self.plan, self.runner, self.authorized, self.clock = plan,runner,authorized,clock
        self.stages = []
        self.cost = self.sequence = self.observed = 0
        self.changed = self.unconfirmed = False
        self.binding = None

    def receipt(self, state, reason):
        return Receipt(state, reason, tuple(self.stages), self.cost, self.unconfirmed)

    def stop(self, reason):
        raise _Stop(self.receipt("attention" if self.changed else "held", reason))

    def call(self, step):
        try:
            allowed = self.authorized(self.plan) is True
        except Exception:
            allowed = False
        now = self.clock()
        if not allowed or not 0 < now < self.plan.expires_at:
            self.stop("authorization")
        if step not in _READS and not self.observed <= now <= self.observed + 15:
            self.stop("observation")
        request = Request(self.plan, step, self.sequence, self.plan.max_cost_micros-self.cost)
        stage = dict(step=step, request_id=request.payload()["request_id"], status="unknown",cost_micros=None)
        self.stages.append(stage)
        try:
            reply = self.runner.exchange(request)
            if (type(reply) is not dict or reply.get("request_id") != stage["request_id"]
                    or not _integer(reply.get("cost_micros"))):
                raise ValueError("Unconfirmed receipt")
        except Unavailable:
            stage.update(status="unavailable",cost_micros=0)
            self.stop("unavailable")
        except Exception:
            self.unconfirmed = True
            raise _Stop(self.receipt("unknown","unconfirmed_receipt")) from None
        stage["cost_micros"] = reply["cost_micros"]
        self.cost += stage["cost_micros"]
        if reply.get("status") not in ("ok","declined"):
            raise _Stop(self.receipt("unknown","unconfirmed_outcome"))
        stage["status"] = reply["status"]
        if step not in _READS and stage["status"] == "ok":
            self.changed = True
        if self.cost > self.plan.max_cost_micros:
            self.stop("cost_limit")
        return reply

    def observe(self, step, version):
        plan = self.plan
        start = int(self.clock())
        result = self.call(step)
        data = result.get("observation")
        now = int(self.clock())
        if (result["status"] != "ok" or type(data) is not dict or not _integer(data.get("at"))
                or not max(start,now-15) <= data["at"] <= now or not _integer(data.get("sequence"),1)
                or data["sequence"] <= self.sequence):
            self.stop("observation")
        target,peer = data.get("target"),data.get("peer")
        offline = step=="preflight" and type(plan) is Restart
        # A stopped service returns no RPC metrics. The controller must verify
        # its managed process is absent, not infer a crash from a probe timeout.
        valid_target = (type(target) is dict and target.get("slot")==plan.target
            and target.get("network")=="testnet" and target.get("role")=="rpc"
            and _matches(_ID,target.get("domain")) and target.get("stopped") is True
            and target.get("serving") is False
            and _integer(target.get("incident"),1) and target["incident"]==plan.incident
            and _integer(target.get("in_flight")) and target["in_flight"]==0
            and target.get("version")==version and target.get("genesis")==plan.genesis
            if offline else _node(target,plan.target))
        if (not _integer(data.get("revision"),1) or data["revision"] != plan.revision
                or not valid_target or not _node(peer,plan.peer)
                or (type(plan) is Restart and peer["version"]!=plan.standby)
                or target["domain"] == peer["domain"] or target["version"] != version
                or data.get("rollback_ready") is not True or data.get("data_compatible") is not True):
            self.stop("scope")
        binding = (target["domain"],peer["domain"],peer["version"])
        if self.binding and self.binding != binding:
            self.stop("scope")
        self.binding = binding
        self.sequence, self.observed = data["sequence"], data["at"]
        stage = self.stages[-1]
        stage.update(at=data["at"], sequence=self.sequence, version=version)
        for name, node in (("target",target),("peer",peer)):
            if offline and name=="target":
                stage[name]=dict(stopped=True,incident=plan.incident,chain_verified=True)
                continue
            stage[name] = {k:node[k] for k in (*_METRICS,"ready","serving","spare_capacity")}
            stage[name]["chain_verified"] = node["genesis"] == plan.genesis
        if not peer["serving"] or not peer["spare_capacity"] or _failure(peer,peer,plan):
            self.stop("peer")
        return target, "" if offline else _failure(target,peer,plan)

    def command(self, step):
        return self.call(step)["status"] == "ok"

    def isolated(self, step, version):
        node, problem = self.observe(step,version)
        if node["serving"] or node["in_flight"]:
            self.stop("drain_unverified")
        return problem

    def rollback(self, reason, *, applied=True):
        if applied and not self.command("rollback"):
            self.stop("rollback_declined")
        self.restore_previous()
        return self.receipt("rolled_back", reason)

    def restore_previous(self):
        if self.isolated("reverted",self.plan.previous):
            self.stop("rollback_unhealthy")
        if not self.command("recover"):
            self.stop("recovery_declined")
        node, failure = self.observe("recovered",self.plan.previous)
        if failure and node["serving"]:
            if not self.command("quarantine"):
                self.stop("quarantine_declined")
            self.isolated("contained",self.plan.previous)
        if failure or not node["serving"]:
            self.stop("recovery_unverified")

    def run(self):
        if type(self.plan) is Restart:
            self.observe("preflight",self.plan.previous)
            if not self.command("restart"):
                self.stop("restart_declined")
            self.restore_previous()
            return self.receipt("recovered","")
        old, new = self.plan.previous, self.plan.candidate
        node, failure = self.observe("preflight",old)
        if failure or not node["serving"]:
            self.stop(failure or "not_serving")
        if not self.command("drain"):
            self.stop("drain_declined")
        if self.isolated("drained",old):
            self.stop("baseline_changed")
        if not self.command("apply"):
            return self.rollback("apply_declined", applied=False)
        node, failure = self.observe("candidate",new)
        if node["serving"] or node["in_flight"]:
            return self.isolate_and_revert(failure or "unexpected_traffic")
        if failure:
            return self.rollback(failure)
        if not self.command("restore"):
            return self.rollback("restore_declined")
        node, failure = self.observe("served",new)
        if not failure and node["serving"]:
            return self.receipt("verified","")
        if node["serving"] or node["in_flight"]:
            return self.isolate_and_revert(failure or "not_serving")
        return self.rollback(failure or "not_serving")

    def isolate_and_revert(self, reason):
        if not self.command("isolate"):
            self.stop("isolation_declined")
        self.isolated("isolated",self.plan.candidate)
        return self.rollback(reason)


def execute(plan, runner, *, authorized, clock=time.time):
    """Run one claimed job. Only verified and rolled_back confirm final traffic."""
    if not valid(plan) and not _restart(plan):
        return Receipt("held","invalid_plan",(),0,False)
    try:
        return _Run(plan,runner,authorized,clock).run()
    except _Stop as stop:
        return stop.args[0]
