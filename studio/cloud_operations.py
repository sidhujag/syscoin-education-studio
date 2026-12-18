"""Worker for an explicitly provisioned redundant testnet pair. Off by default."""
from dataclasses import asdict
import json
import time

from . import cloud_rpc_runner, org_grants, org_operations as operations
from . import org_rpc_runbook as rpc, org_runtime, org_store as store


_LEASE = 420  # The longest rollback sequence has 15-second per-step deadlines.
_NEXT = """SELECT * FROM org_operations WHERE state='queued' OR (state='dispatch' AND deadline<=?)
           ORDER BY state='dispatch' DESC,id LIMIT 1"""


def _allowed(db, swarm, row, plan, now, *, drained=False):
    return (not swarm.org_shutdown.is_set() and org_runtime.api_authorized(db, swarm)
            and store.settings(db)["epoch"] == row["epoch"]
            and org_grants.current(db, now, row["claim"])
            and not db.execute("SELECT 1 FROM org_reading WHERE member_id=?", (row["actor"],)).fetchone()
            and operations.authorized(db,now,row,plan,drained=drained))


class _Job:
    """Checkpoint confirmed steps. The controller journals the underlying changes."""
    def __init__(self, swarm, row, clock):
        self.swarm, self.row, self.clock = swarm, row, clock
        self.runner = cloud_rpc_runner.LocalRunner(enabled=True)
        self.charges, self.steps = 0, []
        self.drained = False

    def authorized(self, plan):
        with store.database(self.swarm.db_path) as db:
            now = int(self.clock())
            active = db.execute("""SELECT 1 FROM org_operations WHERE claim=? AND state='dispatch'
                                   AND reference=? AND deadline>?""",
                                (self.row["claim"], self.row["reference"], now)).fetchone()
            return bool(active and _allowed(db, self.swarm, self.row, plan, now, drained=self.drained))

    def exchange(self, request):
        reply = self.runner.exchange(request)
        request_id = request.payload()["request_id"]
        if type(reply) is dict and reply.get("request_id") == request_id:
            amount = reply.get("cost_micros")
            if type(amount) is int and amount >= 0:
                if self.charges + amount > operations._MAX:
                    raise ValueError("Unconfirmed operation cost.")
                self.charges += amount
                status = reply.get("status")
                # A drained node may legitimately look offline. Never let that
                # block verified recovery. Every authorization check still runs.
                if request.step in ("drain","restart") and status == "ok":
                    self.drained = True
                self.steps.append(dict(request_id=request_id, step=request.step, cost_micros=amount,
                                       status=status if status in ("ok", "declined") else "unknown"))
                # No raw observations or provider diagnostics in recovery data.
                partial = rpc.Receipt("unknown", "worker_interrupted", tuple(self.steps), self.charges, True)
                with store.database(self.swarm.db_path, write=True) as db:
                    db.execute("UPDATE org_operations SET receipt=? WHERE claim=? AND state='dispatch'",
                               (store.compact(asdict(partial)), self.row["claim"]))
        return reply


def _automatic(db, swarm, now):
    choice = operations.automatic(db,now)
    if choice and not swarm.org_shutdown.is_set() and org_runtime.api_authorized(db,swarm):
        return choice


def due(db, swarm, now):
    return bool((operations.installed(db) and db.execute(_NEXT,(now,)).fetchone())
                or _automatic(db,swarm,now))


def tick(service, clock=time.time):
    """Reserve a single execution. Lost leases can only settle, never launch again."""
    swarm = service.swarm
    with store.database(swarm.db_path) as db:
        if not due(db,swarm,int(clock())):
            return False
    with store.database(swarm.db_path, write=True) as db:
        now = int(clock())
        row = db.execute(_NEXT, (now,)).fetchone() if operations.installed(db) else None
        if not row:
            choice = _automatic(db,swarm,now)
            if not choice or not operations.queue(db,now,*choice):
                return False
            row = db.execute(_NEXT,(now,)).fetchone()
        if not row or not org_runtime.maintenance_allowed(db, swarm, epoch=row["epoch"]):
            return False
        if row["state"] == "dispatch":
            saved = json.loads(row["receipt"])
            receipt = rpc.Receipt(**saved) if saved else rpc.Receipt("unknown", "worker_interrupted", (), 0, True)
            operations.report(db, now, row, receipt)
            return True
        payload = json.loads(row["plan"])
        plan = rpc.Restart(**payload) if "incident" in payload else rpc.Plan(**payload)
        if not _allowed(db, swarm, row, plan, now):
            operations.report(db, now, row, rpc.Receipt("held", "authorization", (), 0, False))
            return True
        db.execute("UPDATE org_operations SET state='dispatch',deadline=?,updated=? WHERE claim=?",
                   (now+_LEASE, now, row["claim"]))

    # The lease is durable before launch. No database lock crosses an operator call.
    job = _Job(swarm, row, clock)
    receipt = rpc.execute(plan, job, authorized=job.authorized, clock=clock)
    with store.database(swarm.db_path, write=True) as db:
        operations.report(db, int(clock()), row, receipt)
    return True
