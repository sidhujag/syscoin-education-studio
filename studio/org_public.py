"""Historical publication receipt guards and read-only project distribution."""
from . import org_cases as cases, org_public_support as support


SCHEMA = (
    """CREATE TABLE IF NOT EXISTS org_public_accounts(
        provider TEXT PRIMARY KEY, revision INTEGER NOT NULL, account_id TEXT NOT NULL,
        handle TEXT NOT NULL, subreddit TEXT NOT NULL, member_id TEXT NOT NULL REFERENCES org_members(id),
        custodian TEXT NOT NULL, purpose TEXT NOT NULL, writable INTEGER NOT NULL, fee INTEGER NOT NULL,
        state TEXT NOT NULL, connected INTEGER NOT NULL, checked INTEGER, next_at INTEGER NOT NULL,
        cursor INTEGER NOT NULL, retry_at INTEGER NOT NULL DEFAULT 0, issue TEXT NOT NULL DEFAULT '')""",
    """CREATE TABLE IF NOT EXISTS org_public_posts(
        id INTEGER PRIMARY KEY, provider TEXT NOT NULL, account_id TEXT NOT NULL, revision INTEGER NOT NULL,
        subreddit TEXT NOT NULL DEFAULT '', author TEXT NOT NULL REFERENCES org_members(id),
        reviewer TEXT NOT NULL REFERENCES org_members(id),
        stage TEXT NOT NULL, source TEXT NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL,
        copy TEXT NOT NULL, prior INTEGER REFERENCES org_public_posts(id), digest TEXT NOT NULL UNIQUE,
        state TEXT NOT NULL, created INTEGER NOT NULL, reviewed INTEGER, grant_id INTEGER NOT NULL,
        grant_revision INTEGER NOT NULL, remote TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '',
        sent INTEGER, next_at INTEGER, last_poll INTEGER NOT NULL DEFAULT 0, candidate TEXT NOT NULL DEFAULT '', issue TEXT NOT NULL DEFAULT '')""",
    """CREATE UNIQUE INDEX IF NOT EXISTS org_public_remote ON org_public_posts(provider,remote)
        WHERE remote!=''""",
    """CREATE TABLE IF NOT EXISTS org_public_attempts(
        id INTEGER PRIMARY KEY, provider TEXT NOT NULL, account_id TEXT NOT NULL, revision INTEGER NOT NULL,
        job INTEGER REFERENCES org_public_posts(id), operation TEXT NOT NULL, claim INTEGER NOT NULL UNIQUE,
        epoch INTEGER NOT NULL, started INTEGER NOT NULL, status TEXT NOT NULL, ended INTEGER,
        fee INTEGER NOT NULL, receipt TEXT NOT NULL DEFAULT '')""",
    """CREATE TABLE IF NOT EXISTS org_public_samples(
        post INTEGER NOT NULL REFERENCES org_public_posts(id), at INTEGER NOT NULL, counters TEXT NOT NULL,
        PRIMARY KEY(post,at))""",
    """CREATE TABLE IF NOT EXISTS org_public_questions(
        provider TEXT NOT NULL, account_id TEXT NOT NULL, source TEXT NOT NULL, at INTEGER NOT NULL,
        case_id INTEGER NOT NULL UNIQUE REFERENCES org_cases(id), topic TEXT NOT NULL,
        confirmed INTEGER, evidence TEXT NOT NULL DEFAULT '', PRIMARY KEY(provider,account_id,source))""",
    support.REOPEN,
)
PROVIDERS = ("x","reddit")


def installed(db):
    return db.table_exists("org_public_accounts")


def _native(db,provider,remote):
    return bool(db.execute("""SELECT 1 FROM org_public_posts WHERE provider=?
        AND (remote=? OR (state='unknown' AND candidate=?))""",(provider,remote,remote)).fetchone())


def publication(db,source):
    """X uses the same ID type for posts and replies. A Reddit comment is never a self-post."""
    return source.startswith("x:") and installed(db) and _native(db,"x",source[2:])


def view(db,now,*,focus=None):
    result=dict(accounts=[],posts=[],questions=[])
    from . import org_distribution
    if channels:=org_distribution.view(db):
        result["channels"]=channels
    result["operators"]=[r[0] for r in db.execute(
        "SELECT id FROM org_members WHERE id!=(SELECT id FROM org_members WHERE active=1 AND rank='coordinator') AND "+cases.LEADS+" ORDER BY id")]
    # Central account/post/question authoring is retired. The current
    # distribution projection above remains read-only.
    return result
