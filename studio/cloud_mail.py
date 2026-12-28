"""Retired central mailbox connections. Explicit owner cleanup only."""
from . import org_inboxes as inbox, org_store as store


def disconnect(path, provider, revision, now):
    """Disable the exact old slot without contacting its provider or deleting history."""
    if not inbox.provider_name(provider):
        raise ValueError("Unknown inbox provider.")
    with store.database(path, write=True) as db:
        db.execute("INSERT INTO org_mail_pool VALUES(%s,%s,0,0) ON CONFLICT(provider) DO UPDATE SET revision=excluded.revision,enabled=0,retry_at=0", (provider, revision))
        if not db.execute("SELECT 1 FROM org_mail_pool WHERE enabled=1").fetchone():
            db.execute("DELETE FROM org_enrollment_policy")
        db.execute("""UPDATE org_accounts SET next_at=greatest(%s,cursor),lease=NULL,deadline=0,
                      issue='Provider disconnected.',key_ref=''
                      WHERE channel='email' AND provider=%s""", (now,provider))
        # Preserve any ambiguous creation attempt and all original receipts;
        # no retry or provider read is permitted by this release.
