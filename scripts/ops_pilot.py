"""Run the Studio testnet maintenance rehearsal in a fresh, offline workspace."""
import argparse
from contextlib import contextmanager
from dataclasses import asdict
import json
import os
from pathlib import Path
import socket
from socketserver import StreamRequestHandler, UnixStreamServer
import sqlite3
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time
from types import SimpleNamespace

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import ops_node, ops_probe
from studio import cloud_operations, cloud_rpc_runner, org_fleet, org_grants, org_operations
from studio import org_rpc_runbook as rpc, org_store as store, organization

OBJECTIVE = "Increase the number of developers who successfully build and return to a zkSYS sample."
PRIMARY, STANDBY = "server-"+"a"*16, "server-"+"b"*16
ACTOR = "operations"


def _require(test, message):
    if not test:
        raise RuntimeError(message)


class Node:
    """One service process. Only this parent holds its control socket."""
    def __init__(self, slot):
        self.slot = slot
        self.port = 0
        self.process = self.channel = self.control = None

    def start(self, version="baseline", *, serving=True):
        _require(self.process is None, "The fixture is already running.")
        try:
            self.control, peer = socket.socketpair()
            self.control.settimeout(3)
            with peer:
                self.process = subprocess.Popen(
                    [sys.executable, "-IBS", ops_node.__file__, str(ops_probe.CHAIN),
                     str(ops_probe.HEIGHT), str(self.port)], env={}, stdin=peer,
                    stdout=subprocess.DEVNULL, close_fds=True)
            self.channel = self.control.makefile("rb")
            self.port = int(self.channel.readline(16))
            self.command({"baseline":b"B","indexed":b"I","stale":b"F"}[version])
            if serving:
                self.command(b"S")
        except BaseException:
            self.stop()
            raise

    def command(self, op):
        self.control.sendall(op)
        _require(self.channel.readline(16) == b"ok\n", "Service refused the control operation.")

    def stop(self):
        if self.channel:
            self.channel.close()
        if self.control:
            self.control.close()
        process, self.process = self.process, None
        if process is None:
            return
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise
        _require(process.returncode == 0, "Local fixture exited unexpectedly.")

    def read(self):
        observation = ops_probe.probe(self.port, self.slot)
        if observation["serving"]:
            self.last_serving = observation
        return observation

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()


def _healthy(node, version, serving):
    return (node["ready"] and node["serving"] == serving and node["spare_capacity"]
            and node["version"] == version and node["genesis"] == ops_probe.expected(0)
            and node["requests"] == len(ops_probe.SAMPLE) and not node["mismatches"]
            and node["tip_age_s"] <= 300 and node["p95_ms"] <= 1000)


def _rehearse_ddl():
    """A prior release must still read the same rows after each proposed migration."""
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE TABLE blocks(height INTEGER, digest TEXT)")
        db.execute("INSERT INTO blocks VALUES(1, 'known')")
        for release in ("stale", "indexed"):
            ops_node.install(db, release)
            old = ops_node.install(db, "baseline")
            _require(db.execute(old, (1,)).fetchone() == ("known",), "Failed rollback rehearsal.")
    finally:
        db.close()


class Controller:
    """Only the fixed pilot helper can address this private, per-run socket."""
    def __init__(self, swarm, primary, standby, path):
        self.swarm, self.primary, self.standby = swarm, primary, standby
        self.path = path
        self.receipts = {}
        self.offset = 0

    def now(self):
        return int(time.time()) + self.offset

    def prepare(self, release):
        self.release = release
        self.drained = False
        self.plan = rpc.Plan("pilot-"+release, PRIMARY, STANDBY, 1, ops_probe.expected(0),
                             ops_node.digest("baseline"), ops_node.digest(release),
                             self.now()+120, 0, True, True)
        self.sequence, self.observed, self.next = 0, 0, "preflight"
        os.environ["STUDIO_RPC_ROLLOUTS"] = json.dumps(dict(enabled=True, plans=[asdict(self.plan)]))

    def _current(self, now):
        with store.database(self.swarm.db_path) as db:
            row = db.execute("SELECT * FROM org_operations WHERE job_id=?", (self.plan.job_id,)).fetchone()
            return (row and row["actor"] == ACTOR and row["state"] == "dispatch" and row["deadline"] > now
                    and json.loads(row["plan"]) == asdict(self.plan)
                    and cloud_operations._allowed(db, self.swarm, row, self.plan, now,
                                                  drained=self.drained))

    def _observe(self, step):
        restart = step == "preflight" and isinstance(self.plan, rpc.Restart)
        main = self._stopped() if restart else self.primary.read()
        spare = self.standby.read()
        old = self.plan.previous
        peer_version = self.plan.standby if isinstance(self.plan, rpc.Restart) else old
        self.sequence += 1
        self.observed = self.now()
        self.next = None
        if _healthy(spare, peer_version, True):
            if restart:
                self.next = "restart"
            elif step == "preflight" and _healthy(main, old, True):
                self.next = "drain"
            elif step == "drained" and _healthy(main, old, False):
                self.next = "apply"
            elif step == "candidate" and not main["serving"] and main["version"] == self.plan.candidate:
                self.next = "restore" if _healthy(main, self.plan.candidate, False) else "rollback"
            elif step == "reverted" and _healthy(main, old, False):
                self.next = "recover"
        return dict(at=self.observed, sequence=self.sequence, revision=self.plan.revision,
                    rollback_ready=True, data_compatible=True, target=main, peer=spare)

    def _stopped(self):
        _require(self.primary.process is None, "The managed process is still present.")
        try:
            self.primary.read()
        except ConnectionRefusedError:
            last = self.primary.last_serving
            _require(_healthy(last,self.plan.previous,True), "No matching last serving version.")
            return dict(slot=PRIMARY, domain=PRIMARY, network="testnet", role="rpc", stopped=True, serving=False,
                        incident=self.plan.incident, in_flight=0, version=last["version"], genesis=last["genesis"])
        raise RuntimeError("The service has not stopped.")

    def exchange(self, request):
        key, step = request["request_id"], request["step"]
        if key in self.receipts:
            original, reply = self.receipts[key]
            _require(original == request, "Conflicting replay.")
            return reply
        now = self.now()
        reply = dict(request_id=key, cost_micros=0, status="declined")
        if (step != self.next or request != rpc.Request(self.plan, step, self.sequence, 0).payload()
                or now >= self.plan.expires_at or not self._current(now)):
            return reply
        if request["action"] == "observe":
            reply["observation"] = self._observe(step)
        else:
            if not self.observed <= now <= self.observed+15:
                return reply
            if step == "restart":
                self.primary.start(self.release, serving=False)
                self.next = "reverted"
            else:
                command, self.next = {
                    "drain": (b"D", "drained"),
                    "apply": (b"F" if self.release == "stale" else b"I", "candidate"),
                    "rollback": (b"B", "reverted"),
                    "recover": (b"S", "recovered"),
                    "restore": (b"S", "served"),
                }[step]
                self.primary.command(command)
            if step in ("drain","restart"):
                self.drained = True
        reply["status"] = "ok"
        with self.path.open("a", encoding="utf-8") as journal:
            journal.write(json.dumps(dict(request=request, reply=reply))+"\n")
            journal.flush()
            os.fsync(journal.fileno())
        self.receipts[key] = request, reply
        return reply


class _Request(StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(3)
        request = json.loads(self.rfile.readline(8193))
        self.wfile.write(json.dumps(self.server.controller.exchange(request)).encode())


@contextmanager
def _bridge(controller):
    # This function runs only in the isolated child. Exercise the real fixed,
    # empty-environment, zero-argument process bridge without writing to /opt.
    with tempfile.TemporaryDirectory(prefix="studio-ops-", dir="/tmp") as tmp:
        endpoint = str(Path(tmp)/"controller")
        # Keep the interpreter path short and free of whitespace for the shebang.
        python = Path(tmp)/"python"
        python.symlink_to(sys.executable)
        helper = Path(tmp)/"testnet-rpc-runner"
        helper.write_text(f"""#!{python} -IBS
import socket, sys
with socket.socket(socket.AF_UNIX) as client:
    client.settimeout(12)
    client.connect({endpoint!r})
    client.sendall(sys.stdin.buffer.read(8193))
    sys.stdout.buffer.write(client.makefile("rb").read(8193))
""", encoding="utf-8")
        helper.chmod(0o500)
        with UnixStreamServer(endpoint, _Request) as server:
            server.controller = controller
            worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
            worker.start()
            original = cloud_rpc_runner._EXECUTABLE
            cloud_rpc_runner._EXECUTABLE = str(helper)
            try:
                yield
            finally:
                cloud_rpc_runner._EXECUTABLE = original
                server.shutdown()
                worker.join()


def _sample(controller, node, status):
    with store.database(controller.swarm.db_path, write=True) as db:
        org_fleet.sample(db, node.slot, 1, "Local "+("primary" if node.slot == PRIMARY else "standby"),
                         controller.now(), {}, service=status)


def _outage(controller, old):
    """Terminate the listener and verify the serving standby and fleet incident."""
    primary, standby = controller.primary, controller.standby
    baseline = primary.read()
    _require(_healthy(baseline, old, True) and _healthy(standby.read(), ops_node.digest("baseline"), True),
             "Baseline unavailable.")
    for node in (primary, standby):
        _sample(controller, node, "active")
    primary.stop()
    try:
        primary.read()
    except ConnectionRefusedError:
        _sample(controller, primary, "failed")
    else:
        raise RuntimeError("The old listener was still reachable.")
    spare = standby.read()
    _require(_healthy(spare, ops_node.digest("baseline"), True), "No standby capacity during recovery.")
    # Advance only Studio's incident clock, never an HTTP timeout or a benchmark.
    controller.offset += 26
    with store.database(controller.swarm.db_path, write=True) as db:
        org_fleet.watch(db, controller.now())
        incident = db.execute("SELECT notice FROM org_servers WHERE slot=?", (PRIMARY,)).fetchone()[0]
        _require(incident and not org_operations.targets(db, controller.now()), "Unhealthy slot was eligible.")
    return baseline, incident, spare


def _restored(controller, old, incident, spare):
    primary = controller.primary
    recovered = primary.read()
    _require(_healthy(recovered, old, True), "Restart did not restore the previous version.")
    _sample(controller, primary, "active")
    with store.database(controller.swarm.db_path) as db:
        resolved = db.execute("SELECT resolved_at FROM org_events WHERE id=?", (incident,)).fetchone()[0]
        _require(resolved, "Recovery unverified.")
    return dict(incident=incident, failure="connection refused", standby=spare, restored=recovered,
                verified=True, incident_clock_advance_s=26)


def _recovery(controller):
    old = controller.plan.previous
    baseline, incident, spare = _outage(controller, old)
    controller.primary.start()
    return baseline, _restored(controller, old, incident, spare)


def _attempt(controller):
    path, now, plan = controller.swarm.db_path, controller.now(), controller.plan
    with store.database(path, write=True) as db:
        member = store.member(db, ACTOR)
        schema = dict(properties={}, required=[])
        _require(not org_operations.offer(db, member, {}, schema, now), "Missing grant should block the plan.")
        targets = org_operations.targets(db, now)
        target, = targets
        approval = dict(action="grant", operation="rpc_rollout", actor=ACTOR, team=False,
                        target=target["target"], day_limit=1, expires_at=now+3600,
                        max_micros=0, limit_micros=0, evidence="Independent block checks and a serving standby",
                        remedy="Reinstall and check the prior lookup before restoring traffic.", confirm=True)
        grant = org_grants.manage(db, now, approval, targets)
        context = {}
        org_operations.offer(db, member, context, schema, now)
        choice, = context["rpc_rollouts"]
        decision = {"rpc_rollout": choice["reference"]}
        queued = org_operations.apply(db, member, context, decision, now)
        _require("queued" in queued, "The authorized choice did not queue.")
        _require(isinstance(org_operations.apply(db, member, context, decision, now), store.Held),
                 "Duplicate choice was accepted.")

    service = SimpleNamespace(swarm=controller.swarm)
    _require(cloud_operations.tick(service, clock=controller.now), "No dispatch.")
    store.init(path, controller.now())
    _require(not cloud_operations.tick(service, clock=controller.now), "Second dispatch after reopening.")
    return _receipt(controller, grant)


def _receipt(controller, grant):
    plan = controller.plan
    with store.database(controller.swarm.db_path) as db:
        job = db.execute("SELECT * FROM org_operations WHERE job_id=?", (plan.job_id,)).fetchone()
        claim = db.execute("SELECT * FROM org_grant_claims WHERE id=?", (job["claim"],)).fetchone()
    receipt = json.loads(job["receipt"])
    state, outcome = ("rolled_back", "failed") if controller.release == "stale" else ("verified", "succeeded")
    _require(job["state"] == state and claim["outcome"] == outcome and claim["grant_id"] == grant["id"]
             and claim["spent_micros"] == 0 and not receipt["cost_unconfirmed"],
             f"Unexpected {plan.job_id} receipt: {job['state']} {job['reason']}")
    by_step = {r["step"]: controller.receipts[r["request_id"]] for r in receipt["stages"]}
    # A duplicate *confirmed* step returns the same receipt after settlement.
    # Applying it again now would attempt to change a node serving traffic.
    command, ack = by_step["apply"]
    duplicate = rpc.Request(plan, "apply", command["sequence"], 0)
    _require(cloud_rpc_runner.LocalRunner(enabled=True).exchange(duplicate) == ack, "Duplicate step changed.")
    # Use new HTTP connections after settlement. No trust in the command ACK.
    final, peer = controller.primary.read(), controller.standby.read()
    version = plan.previous if state == "rolled_back" else plan.candidate
    _require(_healthy(final, version, True) and _healthy(peer, plan.previous, True)
             and final["results_sha256"] == peer["results_sha256"], "End-to-end answers disagree.")
    return dict(job=plan.job_id, actor=job["actor"], grant=grant["id"], claim=job["claim"],
                state=job["state"], reason=job["reason"], cost_micros=claim["spent_micros"],
                stages=list(by_step), canary=by_step["candidate"][1]["observation"]["target"],
                primary=final, standby=peer)


def _disabled(*args, **kwargs):
    raise RuntimeError("This rehearsal has no model route.")


def _manual(controller):
    controller.prepare("stale")
    baseline, recovery = _recovery(controller)
    first = _attempt(controller)
    _require(first["reason"] == "errors", "Expected the semantic canary to fail.")
    controller.prepare("indexed")
    second = _attempt(controller)
    return baseline, recovery, first, second, dict(
        simulated_admin_actions=["Start", "Provision stale canary plan", "Restart baseline service",
                                 "Approve stale canary plan", "Provision indexed retry plan",
                                 "Approve indexed retry plan", "Stop"])


def _execute(directory, autonomous=False, objective=OBJECTIVE):
    start = time.monotonic()
    directory = Path(directory)
    workspace, journal = directory/"workspace.db", directory/"controller.jsonl"
    _require(sys.flags.isolated and not any(directory.iterdir()), "Use run() with an empty pilot workspace.")
    _rehearse_ddl()
    swarm = SimpleNamespace(db_path=workspace, org_shutdown=Event(), model_provider="api",
                            org_api_model="local-ops-pilot", org_api_request=_disabled)
    store.init(workspace)
    organization.act(swarm, dict(action="start", goal=objective, version=1, request_id="pilot-start",
                                 budget=1, staffing=False, testnet=True))
    controller_class, exercise = Controller, _manual
    if autonomous:
        from scripts.ops_auto import StandingController, maintain
        controller_class, exercise = StandingController, maintain
    with Node(PRIMARY) as main, Node(STANDBY) as peer:
        controller = controller_class(swarm, main, peer, journal)
        with _bridge(controller):
            baseline, recovery, first, second, extra = exercise(controller)
            organization.act(swarm, dict(action="stop", version=2, request_id="pilot-stop"), now=controller.now())
    before, after = baseline["sqlite_vm_steps"], second["primary"]["sqlite_vm_steps"]
    _require(0 < after < before and baseline["results_sha256"] == second["primary"]["results_sha256"],
             "No verified resource saving.")
    optimization = dict(metric="SQLite VM instructions", requests=baseline["requests"], before=before, after=after,
                        reduction_percent=round((before-after)*100/before, 3),
                        additional_db_bytes=second["primary"]["active_db_bytes"]-baseline["active_db_bytes"])
    report = dict(state=second["state"], objective=objective, cost_micros=first["cost_micros"]+second["cost_micros"],
                  elapsed_ms=round((time.monotonic()-start)*1000), human_interventions=0,
                  outcome="Rejected stale block lookups, verified rollback, then verified the indexed retry.",
                  verified="Loopback RPC, standby, restart, independent block checks and SQLite work.",
                  limits="Synthetic zkSYS chain, tip and peers. Separate local processes on one host. No live RPC.",
                  baseline=baseline, recovery=recovery, attempts=[first, second], optimization=optimization,
                  evidence=dict(workspace=str(workspace), journal=str(journal), report=str(directory/"report.json")))
    report.update(extra)
    (directory/"report.json").write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf-8")


def _launch(directory, autonomous, objective):
    """Return JSON-compatible evidence. Never read an existing workspace or inherit service configuration."""
    root = Path(directory).resolve()
    root.mkdir(parents=True, exist_ok=True)
    evidence = Path(tempfile.mkdtemp(prefix="operations-", dir=root))
    # The trusted manifest and the pilot helper are scoped to this child alone.
    child = ("import sys; sys.path.insert(0,'.'); from scripts.ops_pilot import _execute; "
             "_execute(sys.argv[1],sys.argv[2]=='auto',sys.argv[3])")
    subprocess.run([sys.executable, "-IBS", "-c", child, str(evidence), "auto" if autonomous else "manual",
                    objective], env={},
                   cwd=Path(__file__).resolve().parents[1], check=True, timeout=60)
    return json.loads((evidence/"report.json").read_text(encoding="utf-8"))


def run(directory):
    return _launch(directory, False, OBJECTIVE)


def run_autonomous(directory, *, objective=OBJECTIVE):
    """Exercise one bounded standing mandate in an isolated local workspace."""
    return _launch(directory, True, store.clean(objective,1200,"direction"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--autonomous", action="store_true")
    args = parser.parse_args()
    print(json.dumps((run_autonomous if args.autonomous else run)(args.directory), indent=2, allow_nan=False))
