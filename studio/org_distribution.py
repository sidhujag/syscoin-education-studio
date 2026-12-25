"""Read-only historical project publication receipts; no hosted publication engine."""
import json


_SCHEMA=(
    """CREATE TABLE IF NOT EXISTS org_channels(
        binding TEXT PRIMARY KEY, account TEXT NOT NULL, provider TEXT NOT NULL, handle TEXT NOT NULL,
        destination TEXT NOT NULL, uid TEXT NOT NULL,
        operator TEXT NOT NULL REFERENCES org_members(id), responder TEXT REFERENCES org_members(id),
        revision INTEGER NOT NULL, custodian TEXT, fee INTEGER, modes TEXT, state TEXT NOT NULL,
        provision_claim INTEGER,
        UNIQUE(account,revision))""",
    """CREATE TABLE IF NOT EXISTS org_channel_consent(
        binding TEXT REFERENCES org_channels(binding), parent TEXT, proof TEXT NOT NULL, expires INTEGER NOT NULL,
        PRIMARY KEY(binding,parent)) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS org_channel_jobs(
        id INTEGER PRIMARY KEY, binding TEXT NOT NULL REFERENCES org_channels(binding),
        account TEXT NOT NULL, mode TEXT NOT NULL, author TEXT NOT NULL REFERENCES org_members(id),
        reviewer TEXT NOT NULL REFERENCES org_members(id), grant_id INTEGER NOT NULL REFERENCES org_grants(id),
        grant_revision INTEGER NOT NULL, epoch INTEGER NOT NULL, created INTEGER NOT NULL, reviewed INTEGER,
        data TEXT NOT NULL, digest TEXT NOT NULL UNIQUE, operation TEXT NOT NULL,
        state TEXT NOT NULL, claim INTEGER UNIQUE REFERENCES org_grant_claims(id),
        remote TEXT, media TEXT, polls INTEGER DEFAULT 0, attempted INTEGER, sent INTEGER, verified INTEGER,
        counters TEXT, closure TEXT, transfer TEXT UNIQUE,
        UNIQUE(account,remote))""",
    """CREATE UNIQUE INDEX IF NOT EXISTS org_channel_once ON org_channel_jobs(operation)
        WHERE state NOT IN ('declined','held')""",
)


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_channels'").fetchone())


def view(db):
    if not installed(db):
        return []
    return [dict(r,counters=json.loads(r["counters"]) if r["counters"] else None)
            for r in db.execute("""SELECT a.provider,a.handle,a.uid AS account_id,a.destination,a.operator,
              a.revision,a.state AS account_state,j.id,
              j.mode,j.state,j.author,j.reviewer,j.reviewed,j.attempted,j.sent,j.verified,j.counters,j.remote,j.media
              FROM org_channels a LEFT JOIN org_channel_jobs j ON a.binding=j.binding
              ORDER BY j.state IN ('unknown','sending','uploading','processing','checking') DESC,j.id DESC LIMIT 16""")]
