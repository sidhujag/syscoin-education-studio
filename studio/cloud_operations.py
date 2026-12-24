"""Settle old hosted testnet operation receipts without launching changes."""
import json
import time

from . import cloud_service_authority as authority, org_operations as operations
from . import org_rpc_runbook as rpc, org_store as store


_NEXT = """SELECT * FROM org_operations WHERE (state='queued' OR (state='dispatch' AND deadline<=?))
           AND (NOT (SELECT enabled FROM org_control WHERE id=1)
                OR epoch!=(SELECT epoch FROM org_control WHERE id=1))
           ORDER BY state='dispatch' DESC,id LIMIT 1"""


def due(db,swarm,now):
    return bool(not authority.shutdown(swarm) and operations.installed(db)
                and db.execute(_NEXT,(now,)).fetchone())


def tick(service, clock=time.time):
    """Keep existing claims and receipts; never execute or recreate a plan."""
    swarm=service.swarm
    with store.database(swarm.db_path) as db:
        if not due(db,swarm,int(clock())):
            return False
    with store.database(swarm.db_path,write=True) as db:
        now=int(clock())
        row=db.execute(_NEXT,(now,)).fetchone()
        if not row or not authority.maintenance_allowed(db,swarm,epoch=row["epoch"]):
            return False
        if row["state"]=="dispatch":
            saved=json.loads(row["receipt"])
            receipt=rpc.Receipt(**saved) if saved else rpc.Receipt("unknown","worker_interrupted",(),0,True)
        else:
            receipt=rpc.Receipt("held","authorization",(),0,False)
        operations.report(db,now,row,receipt)
        return True
