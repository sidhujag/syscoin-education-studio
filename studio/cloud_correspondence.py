"""One authorized AgentMail operation per worker tick. Never retry a possible write."""
from hashlib import sha256
import time

from . import org_outbound, org_worker_mail
from . import cloud_mail, org_correspondence as mail, org_grants, cloud_service_authority as authority, org_store as store

_LEASE = 90
# The scheduler and the claim transaction must skip a busy inbox alike.
# Let an active read settle before rechecking a queued item, without delaying
# other members, Stop, the original expiry or recovery after a possible POST.
_NEXT = """SELECT o.* FROM org_mail_outbox o
    WHERE ((o.status='queued' AND (o.deadline<=?1 OR NOT EXISTS(
        SELECT 1 FROM org_accounts a JOIN org_control c ON (c.enabled AND c.epoch=o.epoch OR o.epoch<0)
        WHERE a.member_id=o.actor AND a.channel='email' AND a.lease IS NOT NULL AND a.deadline>?1)))
    OR (o.status IN ('checking','sending') AND o.deadline<=?1))
    AND (o.epoch<0 OR NOT (SELECT enabled FROM org_control WHERE id=1)
         OR o.epoch!=(SELECT epoch FROM org_control WHERE id=1))
    ORDER BY o.status='queued',o.id LIMIT 1"""
_CHANGED = "Email not submitted. The inquiry, supporting evidence, permission or verified account changed."
_UNKNOWN = "Email submission unconfirmed. Check the provider before taking further action. No automatic retry."


def _eligible(db,swarm,row,now):
    worker=org_worker_mail.delivery(db,swarm,now,row)
    if not worker:
        # The hosted sender is retired. Only the separately verified worker
        # approval can authorize a new email submission.
        return
    if (swarm.org_shutdown.is_set() or not row["created"]<=now<row["deadline"] or not org_grants.current(db,now,row["claim"])
            or mail._hash(row["choice"],row["subject"],row["body"])!=row["proof"]
            or not mail.evidence_current(db,row)):
        return
    a=mail._account(db,row["actor"],now)
    if a:
        for option in mail._options(db,a,now,job=row,worker=worker):
            g=option["grant"]
            if db.execute("""SELECT 1 FROM org_grant_claims WHERE id=? AND grant_id=?
                AND revision=? AND actor=? AND max_micros=? AND request_id=? AND evidence=?""",
                (row["claim"],g["id"],g["revision"],row["actor"],row["max_micros"],
                 org_grants._digest(row["origin"]),org_grants._digest(row["proof"]))).fetchone():
                return a,option["source"]


def _current(db,ident):
    return db.execute("SELECT * FROM org_mail_outbox WHERE id=?",(ident,)).fetchone()


def tick(service,clock=time.time):
    """Reserve before accessing a credential and commit the send boundary before any POST."""
    swarm=service.swarm
    with store.database(swarm.db_path) as db:
        if (swarm.org_shutdown.is_set() or not mail.installed(db)
                or not db.execute(_NEXT,(int(clock()),)).fetchone()):
            return False
    with store.database(swarm.db_path,write=True) as db:
        now=int(clock())
        row=db.execute(_NEXT,(now,)).fetchone()
        # While running, only the pinned worker can touch the queue. After
        # Stop, a replacement worker may settle it even if the old build is gone.
        if (not row or authority.shutdown(swarm) or
                (row["epoch"]>=0 and not authority.maintenance_allowed(db,swarm,epoch=row["epoch"]))):
            return False
        if row["status"]=="sending":
            mail.settle(db,now,row,"unknown",_UNKNOWN)
            return True
        ready=_eligible(db,swarm,row,now)
        if not ready:
            mail.settle(db,now,row,"cancelled",_CHANGED)
            return True
        a,source=ready
        ident=row["id"]
        db.execute("UPDATE org_mail_outbox SET status='checking',deadline=? WHERE id=?",
                   (min(row["deadline"],now+_LEASE),ident))

    sent=False
    local=True
    receipt=""

    def before_send():
        nonlocal sent
        # The adapter already checked the provider identity and recipient. Recheck
        # local consent and the key revision after those reads, at the write edge.
        if sent or cloud_mail._key(service,a["provider"],a["revision"])!=credential:
            raise store.Conflict(_CHANGED)
        with store.database(swarm.db_path,write=True) as db:
            latest=_current(db,ident)
            now=int(clock())
            if latest["status"]!="checking" or not _eligible(db,swarm,latest,now):
                raise store.Conflict(_CHANGED)
            # The queued reservation now becomes an attempt. Keep its original
            # creation time on the outbox and start both rolling limits here.
            if not db.execute("""UPDATE org_grant_claims SET started=?
                    WHERE id=? AND outcome='pending' AND started=?""",
                    (now,latest["claim"],latest["created"])).rowcount:
                raise store.Conflict(_CHANGED)
            db.execute("UPDATE org_mail_outbox SET status='sending' WHERE id=?",(ident,))
        sent=True
        return True

    try:
        credential=cloud_mail._key(service,a["provider"],a["revision"])
        with store.database(swarm.db_path) as db:
            current=_current(db,ident)
            if current["status"]!="checking" or not _eligible(db,swarm,current,int(clock())):
                raise store.Conflict(_CHANGED)
        routing={}
        if row["action"]!="meeting":
            routing["message_id" if row["action"]=="email_reply" else "consent_id"]=source["message_id"]
            routing["binding"]=source["binding"]
        local=False
        remote=org_outbound.send(credential,a["account"],expected=a["handle"],to=source["sender"],
                                 subject=row["subject"],text=row["body"],before_send=before_send,**routing)
        if not sent or not isinstance(remote,str) or not remote.strip():
            raise ValueError
        receipt=sha256(remote.encode()).hexdigest()
        status,issue="accepted","Provider accepted the email. Delivery is unconfirmed."
    except org_outbound.Refused:
        status,issue=(("failed","Provider declined the email. Check the inbox and permission.")
                      if sent else ("cancelled",_CHANGED))
    except Exception:
        status,issue=("unknown",_UNKNOWN) if sent else ("cancelled",_CHANGED)
    with store.database(swarm.db_path,write=True) as db:
        mail.settle(db,int(clock()),_current(db,ident),status,issue,receipt=receipt,local=local)
    return True
