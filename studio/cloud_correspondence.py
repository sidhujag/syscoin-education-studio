"""Settle historical central email reservations locally; never dispatch mail."""
import time

from . import org_correspondence as mail, org_store as store


_NEXT = """SELECT * FROM org_mail_outbox
    WHERE status='queued' OR status IN ('checking','sending') AND deadline<=?
    ORDER BY status='queued',id LIMIT 1"""


def tick(service,clock=time.time):
    """Cancel unsent work; retain uncertain in-flight attempts and their costs."""
    swarm=service.swarm
    with store.database(swarm.db_path,write=True) as db:
        now=int(clock())
        if swarm.org_shutdown.is_set() or not mail.installed(db):
            return False
        row=db.execute(_NEXT,(now,)).fetchone()
        if not row:
            return False
        if row["status"]=="sending":
            mail.settle(db,now,row,"unknown","Email submission unconfirmed. Check the original provider. No automatic retry.")
        else:
            mail.settle(db,now,row,"cancelled","Central mailbox delivery has ended. No email submitted.")
        return True
