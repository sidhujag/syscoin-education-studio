"""Explicit withdrawal of historical central mailbox approvals. No admission."""
from . import org_peer_access as seats, org_store as store


CHANGED = "The retired inbox approval changed. Refresh its status."


def stop_read(c, ident):
    if (c.owner and seats.installed(c.db, "org_worker_mail_reads")
            and c.db.execute("UPDATE org_worker_mail_reads SET closed=? WHERE id=? AND closed IS NULL",
                             (c.now, ident)).rowcount):
        return dict(id=ident, status="stopped")
    raise store.Conflict(CHANGED)


def stop(c, ident):
    if (c.owner and seats.installed(c.db, "org_worker_inboxes")
            and c.db.execute("UPDATE org_worker_inboxes SET closed=? WHERE id=? AND closed IS NULL",
                             (c.now, ident)).rowcount):
        return dict(id=ident, status="stopped")
    raise store.Conflict(CHANGED)
