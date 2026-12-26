"""Deployment-owned public references. Member notes and their pins live separately."""
from hashlib import sha256
import json

from . import guide_sources


# Advance when publishing changes to OFFICIAL. An older worker may read a newer
# catalog during a rolling deploy, but must never put its old links back.
REVISION = 4
_FIELDS = ("title", "url", "summary", "example", "version", "checked")


def _manifest():
    rows = tuple(tuple(card.get(k, "") for k in _FIELDS) for card in guide_sources.OFFICIAL)
    encoded = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()
    return sha256(encoded).hexdigest(), rows


def _head(db):
    if db.table_exists("org_guide_catalog_meta"):
        return db.execute("SELECT revision,fingerprint FROM org_guide_catalog_meta WHERE id=1").fetchone()


def upgrade(db):
    """Install at workspace initialization under the caller's transaction."""
    head = _head(db)
    # The hosted workspace runs this hook under its lock on every write.
    # A published revision is immutable. Avoid scanning its contents again.
    if head and head[0] >= REVISION:
        return
    fingerprint, rows = _manifest()
    db.execute("""CREATE TABLE IF NOT EXISTS org_guide_catalog_meta(
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, fingerprint TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_guide_catalog(
        position BIGINT PRIMARY KEY, title TEXT, url TEXT, summary TEXT, example TEXT, version TEXT, checked TEXT)""")
    if not head or head[1] != fingerprint:
        db.execute("DELETE FROM org_guide_catalog")
        db.executemany("INSERT INTO org_guide_catalog VALUES(%s,%s,%s,%s,%s,%s,%s)",
                       ((i, *row) for i, row in enumerate(rows)))
    db.execute("INSERT INTO org_guide_catalog_meta VALUES(1,%s,%s) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,fingerprint=excluded.fingerprint", (REVISION, fingerprint))


def install(db):
    """Install the deployment-owned catalog under the workspace bootstrap lock."""
    upgrade(db)


def sources(db):
    """Read only. A hot source change must invalidate old pins even mid-turn."""
    head = _head(db) if db is not None else None
    if not head or head[0] < REVISION or (head[0] == REVISION and head[1] != _manifest()[0]):
        return guide_sources.OFFICIAL
    # Only persisted rows can refer to an embedding. An in-memory hot fix has
    # no such position until its catalog revision is published.
    rows = db.execute("SELECT position,title,url,summary,example,version,checked FROM org_guide_catalog ORDER BY position")
    return (dict(zip(("position", *_FIELDS), row)) for row in rows)
