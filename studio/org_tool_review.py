"""The reporting line signs one frozen release, in order.

The two registries own their evidence and their append-only decision records.
Keep one route per request so even a change above the tester requires a new review.
"""
from . import org_roster, org_store


def path(db, author, *, members=None):
    managers = tuple(r["id"] for r in org_roster._lineage(db, author, members=members)[1:])
    if not managers:
        raise ValueError("An author cannot give final approval to their own work.")
    return managers


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_tool_reviews(
        kind TEXT NOT NULL, tool TEXT NOT NULL, version BIGINT NOT NULL, author TEXT NOT NULL,
        digest TEXT NOT NULL, reviewers TEXT NOT NULL, PRIMARY KEY(kind,tool,version))""")


def start(db, kind, key, version, author, digest):
    managers = path(db, author)
    db.execute("INSERT INTO org_tool_reviews VALUES (%s,%s,%s,%s,%s,%s)",
               (kind, str(key), version, author, digest, org_store.compact(managers)))


def requests(db, kind, keys):
    """Frozen requests for selected tools in the current read."""
    return {tuple(row) for row in db.execute("""SELECT kind,tool,version,author,digest,reviewers
        FROM org_tool_reviews WHERE kind=%s AND tool=ANY(%s::text[])""",
        (kind, [str(key) for key in keys]))}


def remaining(db, kind, key, version, author, digest, votes, *, review_path=None, requests=None):
    """Check the roster, the original request and the ordered prefix of decisions."""
    managers = (review_path or path)(db, author)
    request = (kind, str(key), version, author, digest, org_store.compact(managers))
    matches = request in requests if requests is not None else db.execute(
            """SELECT 1 FROM org_tool_reviews WHERE kind=%s AND tool=%s AND version=%s
               AND author=%s AND digest=%s AND reviewers=%s""",
            request).fetchone()
    if not matches:
        raise ValueError("A fresh review is required on the current reporting line.")
    signed = tuple(vote[0] for vote in votes)
    if managers[:len(signed)] != signed:
        raise ValueError("Review decisions are out of order.")
    return managers[len(signed):]
