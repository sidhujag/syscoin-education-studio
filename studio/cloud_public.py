"""Retired central publication route and historical receipt guard. No provider calls."""
import time

from . import org_public as ledger, cloud_service_authority as authority, org_store as store


TIMEOUT=150
def edit(service,data):
    """The old central publication actions cannot exist in a fresh Studio."""
    raise ValueError("Project accounts are managed by independent agents.")

def due(db,swarm,now):
    if not ledger.installed(db) or authority.shutdown(swarm):
        return False
    return bool(db.execute("""SELECT 1 FROM org_public_attempts WHERE ended IS NULL AND
        ((status!='waiting' AND started<=?) OR
         (status='waiting' AND (NOT (SELECT enabled FROM org_control WHERE id=1)
              OR epoch!=(SELECT epoch FROM org_control WHERE id=1)))) LIMIT 1""",(now-TIMEOUT,)).fetchone())


def tick(service,clock=time.time):
    """Recover prior attempts from durable state only, without external reads or writes."""
    from . import org_grants
    swarm=service.swarm
    with store.database(swarm.db_path) as db:
        if not due(db,swarm,int(clock())):
            return False
    with store.database(swarm.db_path,write=True) as db:
        now=int(clock())
        if not due(db,swarm,now):
            return False
        for op in list(db.execute("""SELECT * FROM org_public_attempts WHERE ended IS NULL AND
             (status='waiting' OR started<=?)""",(now-TIMEOUT,))):
            if op["status"]=="waiting":
                if not authority.maintenance_allowed(db,swarm,epoch=op["epoch"]):
                    continue
                proof="cancelled-before-dispatch"
                org_grants.finish(db,now,op["claim"],"failed",spent_micros=None if op["receipt"] else 0,receipt=proof)
                db.execute("UPDATE org_public_attempts SET status='failed',ended=?,receipt=? WHERE id=?",
                           (now,proof,op["id"]))
                if op["operation"]=="write":
                    db.execute("""UPDATE org_public_posts SET state='held',issue='Check approval and permission.'
                        WHERE id=? AND state='queued'""",(op["job"],))
                continue
            org_grants.finish(db,now,op["claim"],"unknown",receipt="lease-expired")
            db.execute("UPDATE org_public_attempts SET status='unknown',ended=? WHERE id=?",(now,op["id"]))
            if op["operation"]=="write":
                db.execute("""UPDATE org_public_posts SET state=CASE state WHEN 'sending' THEN 'unknown' ELSE 'held' END,
                    issue='Interrupted. Verify the native account before further action.'
                    WHERE id=? AND state IN ('checking','sending')""",(op["job"],))
            elif op["operation"]=="reconcile":
                db.execute("UPDATE org_public_posts SET candidate='',next_at=NULL WHERE id=?",(op["job"],))
            elif op["operation"]=="sample":
                db.execute("""UPDATE org_public_posts SET issue='Interrupted public observation.',next_at=NULL
                    WHERE id=? AND state='sent'""",(op["job"],))
        return True
