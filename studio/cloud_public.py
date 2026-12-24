"""Existing project account records and manual handoffs. No central provider calls."""
import time

from . import org_public as ledger, org_public_media as media, cloud_service_authority as authority, org_store as store


TIMEOUT=150
ACCOUNT={"provider","revision","action"}


def _disconnect(service,provider,revision):
    """Revoke the exact existing connection; never accept another provider token."""
    from . import cloud_resources as resources
    slot="project:"+provider
    with resources._database(service) as (db,cipher):
        row=resources._locked(db,slot)
        if row[1]!=revision:
            raise store.Conflict("Refresh the project connection.")
        resources._open(cipher,row)
        now=int(time.time())
        sealed=resources._seal(cipher,slot,revision+1,now,b"")
        db.execute("""UPDATE studio_resources SET revision=revision+1,updated_at=%s,nonce=%s,sealed=%s
                      WHERE slot=%s""",(now,*sealed,slot))
        with store.database(service.swarm.db_path,write=True) as org:
            ledger.configure(org,now,provider,revision+1,None)


def edit(service,data):
    """Fresh-owner historical account actions. No new connection or provider operation."""
    op=data.get("action")
    keys=set(data)
    path=service.swarm.db_path
    if op=="remove" and keys==ACCOUNT:
        if data["provider"] not in ledger.PROVIDERS:
            raise ValueError("Choose X or Reddit.")
        revision=store.integer(data["revision"],0,2**53-1,"connection revision")
        _disconnect(service,data["provider"],revision)
    elif op=="questions" and keys=={"action","provider","page"}:
        with store.database(path) as db:
            if not ledger.installed(db) or data["provider"] not in ledger.PROVIDERS:
                raise ValueError("Select a project account.")
            return ledger.questions(db,provider=data["provider"],
                                    page=store.integer(data["page"],1,2**40,"question page"))
    elif op in ("media_export","media_file","media_confirm","media_withdraw"):
        with store.database(path,write=True) as db:
            now=int(time.time())
            packet=media.owner(db,now,data,not authority.shutdown(service.swarm))
            return packet if packet else ledger.view(db,now)
    elif op=="cancel" and keys=={"action","post_id","digest","approved","remote"}:
        with store.database(path,write=True) as db:
            if not ledger.installed(db) or data["approved"] is not True or not isinstance(data["digest"],str):
                raise ValueError("Confirm the exact post.")
            p=db.execute("SELECT * FROM org_public_posts WHERE id=? AND digest=?",
                (store.integer(data["post_id"],1,2**53-1,"post"),data["digest"])).fetchone()
            if not p:
                raise store.Conflict("Refresh the reviewed draft.")
            if p["state"] in ("review","queued","checking") and not media.get(db,p["id"]):
                db.execute("UPDATE org_public_posts SET state='declined' WHERE id=?",(p["id"],))
            else:
                raise store.Conflict("This post already changed.")
    elif op in ("confirm","draft_answer","verify_answer"):
        with store.database(path,write=True) as db:
            if not ledger.installed(db):
                raise ValueError("No linked public cases.")
            now=int(time.time())
            ledger.human(db,now,data)
            return ledger.view(db,now,focus=data["case_id"])
    else:
        raise ValueError("Project accounts are managed by independent agents. Historical records can be reviewed or disconnected here.")
    with store.database(path) as db:
        return ledger.view(db,int(time.time()))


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
