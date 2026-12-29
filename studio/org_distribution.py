"""Read-only historical project publication receipts; no hosted publication engine."""
import json


_SCHEMA=(
    """CREATE TABLE IF NOT EXISTS org_channels(
        binding TEXT PRIMARY KEY, account TEXT NOT NULL, provider TEXT NOT NULL, handle TEXT NOT NULL,
        destination TEXT NOT NULL, uid TEXT NOT NULL,
        operator TEXT NOT NULL REFERENCES org_members(id), responder TEXT REFERENCES org_members(id),
        revision BIGINT NOT NULL, custodian TEXT, fee BIGINT, modes TEXT, state TEXT NOT NULL,
        provision_claim BIGINT,
        UNIQUE(account,revision))""",
    """CREATE TABLE IF NOT EXISTS org_channel_consent(
        binding TEXT REFERENCES org_channels(binding), parent TEXT, proof TEXT NOT NULL, expires BIGINT NOT NULL,
        PRIMARY KEY(binding,parent))""",
    """CREATE TABLE IF NOT EXISTS org_channel_jobs(
        id BIGINT PRIMARY KEY, binding TEXT NOT NULL REFERENCES org_channels(binding),
        account TEXT NOT NULL, mode TEXT NOT NULL, author TEXT NOT NULL REFERENCES org_members(id),
        reviewer TEXT NOT NULL REFERENCES org_members(id), grant_id BIGINT NOT NULL REFERENCES org_grants(id),
        grant_revision BIGINT NOT NULL, epoch BIGINT NOT NULL, created BIGINT NOT NULL, reviewed BIGINT,
        data TEXT NOT NULL, digest TEXT NOT NULL UNIQUE, operation TEXT NOT NULL,
        state TEXT NOT NULL, claim BIGINT UNIQUE REFERENCES org_grant_claims(id),
        remote TEXT, media TEXT, polls INTEGER DEFAULT 0, attempted BIGINT, sent BIGINT, verified BIGINT,
        counters TEXT, closure TEXT, transfer TEXT UNIQUE,
        UNIQUE(account,remote))""",
    """CREATE UNIQUE INDEX IF NOT EXISTS org_channel_once ON org_channel_jobs(operation)
        WHERE state NOT IN ('declined','held')""",
)


def installed(db):
    return db.table_exists("org_channels")


def view(db):
    if not installed(db):
        return []
    return [dict(r,counters=json.loads(r["counters"]) if r["counters"] else None)
            for r in db.execute("""SELECT a.binding,a.provider,a.handle,a.uid AS account_id,a.destination,a.operator,
              a.revision,a.state AS account_state,j.id,
              j.mode,j.state,j.author,j.reviewer,j.reviewed,j.attempted,j.sent,j.verified,j.counters,j.remote,j.media
              FROM org_channels a LEFT JOIN org_channel_jobs j ON a.binding=j.binding
              ORDER BY j.state IN ('unknown','sending','uploading','processing','checking') DESC NULLS LAST,j.id DESC NULLS LAST LIMIT 16""")]
