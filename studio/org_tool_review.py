"""The reporting line signs one frozen release, in order.

The two registries own their evidence and their append-only decision records.
Keep one route per request so even a change above the tester requires a new review.
"""
from . import org_roster, org_store


def path(db, author):
    managers = tuple(r["id"] for r in org_roster._lineage(db, author)[1:])
    if not managers:
        raise ValueError("An author cannot give final approval to their own work.")
    return managers


def start(db, kind, key, version, author, digest):
    managers = path(db, author)
    db.execute("""CREATE TABLE IF NOT EXISTS org_tool_reviews(
        kind TEXT NOT NULL, tool TEXT NOT NULL, version INTEGER NOT NULL, author TEXT NOT NULL,
        digest TEXT NOT NULL, reviewers TEXT NOT NULL, PRIMARY KEY(kind,tool,version))""")
    db.execute("INSERT INTO org_tool_reviews VALUES (?,?,?,?,?,?)",
               (kind, str(key), version, author, digest, org_store.compact(managers)))


def remaining(db, kind, key, version, author, digest, votes):
    """Check the roster, the original request and the ordered prefix of decisions."""
    managers = path(db, author)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_tool_reviews'").fetchone() or not db.execute(
            """SELECT 1 FROM org_tool_reviews WHERE kind=? AND tool=? AND version=?
               AND author=? AND digest=? AND reviewers=?""",
            (kind, str(key), version, author, digest, org_store.compact(managers))).fetchone():
        raise ValueError("A fresh review is required on the current reporting line.")
    signed = tuple(vote[0] for vote in votes)
    if managers[:len(signed)] != signed:
        raise ValueError("Review decisions are out of order.")
    return managers[len(signed):]
