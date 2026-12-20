"""Shared organization persistence. SQL runs in RAM, only Postgres commits state.

The existing planner relies on SQLite JSON1, custom triggers, rowid and exact
transaction semantics. Keep that query engine, never a per-container DB file.
Postgres locks a workspace revision for each transaction, stores compressed
blocks, and only ships changed blocks to warm readers. No database transaction
is held over a model request. This is deliberately a single-workspace design.
"""
from contextlib import closing, contextmanager, nullcontext
from hashlib import sha256
from pathlib import Path
from secrets import token_hex
from tempfile import TemporaryDirectory
from threading import Lock
import logging
import os
import sqlite3
import zlib

from . import org_departments, org_guide_catalog, org_store, org_updates, pg_vectors

BLOCK = 16384
FORMAT = 3
LOG = logging.getLogger(__name__)


def _initial_image(sources):
    # Only the first creation under the workspace lock reads this setting.
    # Team formation also uses _bootstrap for its empty schema.
    roster = os.getenv("STUDIO_INITIAL_ROSTER", "").strip().lower()
    if roster in ("", "independent"):
        from . import org_founder
        return org_founder.initial(sources)
    if roster not in ("demo", "founder"):
        raise ValueError("Choose demo, founder or independent for STUDIO_INITIAL_ROSTER.")
    return _bootstrap(sources, founder_only=roster=="founder")


def _bootstrap(sources, *, founder_only=False, pending_founder=False):
    # Only ever create the empty seed here. No owner messages, keys or existing
    # state touch the filesystem, even at cold start.
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "empty.sqlite"
        org_store.init(path, founder_only=founder_only, pending_founder=pending_founder)
        with closing(sqlite3.connect(path)) as db:
            if db.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                raise RuntimeError("Cannot initialize Studio.")
            return db.serialize()


def _persist(pg, prior, image, revision, *, prior_digest=None):
    if prior_digest is not None and image == prior:
        return None
    digest = sha256(image).digest()
    count = (len(image)+BLOCK-1)//BLOCK
    if pg.execute("""UPDATE studio_workspace SET revision=%s,nblocks=%s,digest=%s
            WHERE id=1 AND revision=%s""",
            (revision,count,digest,revision-1)).rowcount != 1:
        raise RuntimeError("Overlapping workspace edits require a new transaction.")
    # A shortened last block must be written even if its prefix is unchanged.
    view = memoryview(image)
    changed = []
    for pos in range(0,len(image),BLOCK):
        block = view[pos:pos+BLOCK]
        if pos+len(block) != min(pos+BLOCK,len(prior)) or not prior.startswith(block,pos):
            changed.append((pos//BLOCK, revision, zlib.compress(block, 1)))
    if len(prior) > count*BLOCK:
        pg.execute("DELETE FROM studio_block WHERE ordinal >= %s", (count,))
    if changed:
        indexes, versions, payload = map(list, zip(*changed))
        pg.execute("""INSERT INTO studio_block(ordinal,revision,payload)
            SELECT * FROM unnest(%s::int[],%s::bigint[],%s::bytea[])
            ON CONFLICT (ordinal) DO UPDATE SET revision=excluded.revision,
              payload=excluded.payload""", (indexes,versions,payload))
    return digest


class Workspace:
    _written = None
    pgvector = False  # Offline block adapters have no PostgreSQL vector store.

    def __init__(self, pool, sources):
        self.pool = pool
        self.pgvector = os.environ.get("STUDIO_PGVECTOR") == "1"
        self._cache = None
        self._loading = Lock()
        with pool.connection() as pg:
            pg.execute("SELECT pg_advisory_xact_lock(hashtext(current_schema()),hashtext('studio_workspace'))")
            from . import cloud_media
            cloud_media.install(pg)
            # Authenticated personal records must survive a new build or
            # hostname, but must never move silently to another workspace.
            pg.execute("""CREATE TABLE IF NOT EXISTS studio_record_namespace(
                id integer PRIMARY KEY CHECK(id=1), namespace text NOT NULL)""")
            pg.execute("INSERT INTO studio_record_namespace VALUES(1,%s) ON CONFLICT DO NOTHING",
                       (token_hex(24),))
            self.record_namespace=pg.execute(
                "SELECT namespace FROM studio_record_namespace WHERE id=1").fetchone()[0]
            # Calendar polling happens independently of worker scaling. This
            # single receipt contains no event links or invited addresses.
            pg.execute("""CREATE TABLE IF NOT EXISTS studio_calendar_check(
                id integer PRIMARY KEY CHECK(id=1), seen timestamptz NOT NULL,
                deployment text NOT NULL, ok boolean NOT NULL)""")
            # One explicit owner choice, never inherited from CPU permission.
            pg.execute("""CREATE TABLE IF NOT EXISTS studio_meet_host(
                id integer PRIMARY KEY CHECK(id=1), revision bigint NOT NULL,
                slot text NOT NULL, server_revision bigint NOT NULL, binding text NOT NULL,
                state text NOT NULL, worker text NOT NULL DEFAULT '', seen timestamptz)""")
            # Independent of the Meet watch. One short-lived display snapshot
            # cannot select a participant or confer permission to contact guests.
            pg.execute("""CREATE TABLE IF NOT EXISTS studio_invitation_check(
                binding text PRIMARY KEY, claim text NOT NULL,
                started timestamptz NOT NULL, seen timestamptz, state text NOT NULL, matches jsonb NOT NULL)""")
            if pg.execute("SELECT to_regclass('studio_workspace') IS NULL").fetchone()[0]:
                pg.execute("""CREATE TABLE studio_workspace (
                    id integer PRIMARY KEY CHECK(id=1), format integer NOT NULL,
                    revision bigint NOT NULL, nblocks integer NOT NULL, digest bytea NOT NULL)""")
                pg.execute("""CREATE TABLE studio_block (
                    ordinal integer PRIMARY KEY, revision bigint NOT NULL, payload bytea NOT NULL)""")
                pg.execute("""CREATE TABLE studio_presence (
                    id integer PRIMARY KEY CHECK(id=1), seen timestamptz NOT NULL, model text NOT NULL,
                    deployment text NOT NULL, capacity integer NOT NULL)""")
                pg.execute("INSERT INTO studio_workspace VALUES (1,%s,0,0,''::bytea)",(FORMAT,))
                _persist(pg, b"", _initial_image(sources), 1)
            # Keep the singleton available to older daemons during a rollout.
            # Import its actual heartbeat once, without renewing it on API startup.
            if pg.execute("SELECT to_regclass('studio_presence_workers') IS NULL").fetchone()[0]:
                pg.execute("""CREATE TABLE studio_presence_workers (
                    deployment text NOT NULL, model text NOT NULL, capacity integer NOT NULL,
                    seen timestamptz NOT NULL, PRIMARY KEY(deployment,model,capacity))""")
                pg.execute("""INSERT INTO studio_presence_workers(deployment,model,capacity,seen)
                              SELECT deployment,model,capacity,seen FROM studio_presence WHERE id=1""")
            row = pg.execute("SELECT format FROM studio_workspace WHERE id=1").fetchone()
            if row and row[0] in (1,2):
                # Upgrade the serialized workspace under the same transaction
                # and advisory lock as first start. No writer can use a partial schema.
                from . import org_inboxes, org_spoken
                pg.execute("UPDATE studio_workspace SET format=%s WHERE id=1", (FORMAT,))
                revision, _, image = self._load(pg, True, False)
                with closing(sqlite3.connect(":memory:")) as db:
                    db.deserialize(image)
                    from . import org_readers
                    db.executescript(org_inboxes.SCHEMA + org_readers.SCHEMA + org_readers.ASSIGNMENTS)
                    # Previously every Community staff contribution was a simulated reading.
                    # Keep those labels on old material while freeing everyone for ordinary work.
                    for table,target in (("org_events","org_simulated_events"),("org_work","org_simulated_work")):
                        db.execute(f"""INSERT OR IGNORE INTO {target} SELECT id FROM {table} WHERE member_id IN
                            (SELECT id FROM org_members WHERE sector='community' AND rank='staff')""")
                    db.commit()
                    if org_spoken.installed(db) and not any(
                            col[1]=="after_event" for col in db.execute("PRAGMA table_info(org_spoken)")):
                        db.execute("ALTER TABLE org_spoken ADD COLUMN after_event INTEGER NOT NULL DEFAULT 0")
                    _persist(pg, image, db.serialize(), revision+1)
            elif not row or row[0] != FORMAT:
                raise RuntimeError("Unsupported or missing Studio workspace. Restore before starting.")

    def revision(self):
        """A wake hint only. Dispatch always reads and checks the committed workspace."""
        with self.pool.connection() as pg:
            return pg.execute("SELECT revision FROM studio_workspace WHERE id=1").fetchone()[0]

    def _load(self, pg, write, publish):
        row = pg.execute("SELECT format,revision,nblocks,digest FROM studio_workspace WHERE id=1 " +
                         ("FOR UPDATE" if write else "FOR SHARE")).fetchone()
        if not row or row[0] != FORMAT:
            raise RuntimeError("Workspace is unavailable.")
        # Always acquire the PostgreSQL row lock first. Concurrent readers
        # can share a cold load, then use independent SQLite connections.
        # Release the local lock before any caller code runs.
        with self._loading:
            return self._snapshot(pg,row,publish)

    def _snapshot(self, pg, row, publish):
        _, revision, count, digest = row
        # Writes may belong to an outer transaction or a savepoint. Reuse
        # those bytes only on an exact PostgreSQL header match. Only a fresh
        # transaction can promote them to a base for later block deltas.
        written = self._written
        if publish:
            self._written = None
        if written and written[:2] == (revision, digest):
            if publish:
                self._cache = written
            return written
        cached = self._cache
        if cached and cached[:2] == (revision,digest):
            return cached
        since, blocks = 0, [None]*count
        if cached and cached[0]<revision:
            since = cached[0]
            prior = memoryview(cached[2])
            for pos in range(0,min(len(prior),count*BLOCK),BLOCK):
                blocks[pos//BLOCK] = prior[pos:pos+BLOCK]
        for i, payload in pg.execute("SELECT ordinal,payload FROM studio_block WHERE revision>%s", (since,)):
            if i < 0 or i >= count:
                raise RuntimeError("Invalid workspace block.")
            blocks[i] = zlib.decompress(payload)
        if not blocks or None in blocks:
            raise RuntimeError("Missing workspace block.")
        image = b"".join(blocks)
        if sha256(image).digest() != digest:
            raise RuntimeError("Workspace integrity check failed.")
        result = revision, digest, image
        # Cache only data read from Postgres. Never publish edits before commit.
        if publish:
            self._cache = result
        return result

    @contextmanager
    def org_database(self, write=False):
        # An enclosing control operation may still roll back a prior edit.
        # Never let its uncommitted revision become an incremental-read base.
        checkout = getattr(self.pool.local, "portal_read", None)
        if checkout is not None and write:
            raise RuntimeError("A portal read cannot edit the workspace.")
        publish = checkout is not None or getattr(self.pool.local,"connection",None) is None
        # A fresh portal checkout has done only session reads. Transfer it
        # once, releasing the lock here even if the caller has more work.
        with (self.pool.connection() as pg,
              checkout.pop_all() if checkout is not None else nullcontext(),
              closing(sqlite3.connect(":memory:", factory=pg_vectors.Snapshot)) as db):
            revision, digest, image = self._load(pg, write, publish)
            db.deserialize(image)
            if self.pgvector:
                db.vectors = pg_vectors.Store(pg)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA temp_store=MEMORY")
            if write:
                # Upgrade the private copy under the workspace lock. A failed
                # caller discards both its edit and the entire schema change.
                db.execute("PRAGMA foreign_keys=OFF")
                org_departments.upgrade(db)
            db.execute("PRAGMA foreign_keys=ON")
            if not write:
                db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            if write:
                org_guide_catalog.upgrade(db)
                from . import org_discussions, org_repairs
                org_discussions.upgrade(db)
                # Qualify legacy repair receipts once on the first committed
                # writer. The serialized read-only path remains untouched.
                if not org_repairs.installed(db):
                    import time
                    org_repairs.upgrade(db, int(time.time()))
                try:
                    watched = org_updates.watch(db)
                except Exception:
                    watched = None
                    LOG.warning("Workspace hints unavailable. Clients can still refresh.")
            yield db
            if write and db.vectors:
                db.vectors.flush(db)
            db.commit()
            if not write:
                return
            updated = db.serialize()
            checksum = _persist(pg, image, updated, revision+1, prior_digest=digest)
            if not checksum:
                return
            with self._loading:
                self._written = (revision+1, checksum, updated)
            if watched:
                try:
                    owner, members = org_updates.collect(db, watched)
                    if owner or members:
                        # The notifier uses a PG savepoint. Delivery belongs to
                        # this transaction, including an enclosing owner action.
                        from . import cloud_updates
                        cloud_updates.publish(pg, self.record_namespace, owner, members)
                except Exception:
                    LOG.warning("Workspace hint skipped. Clients can still refresh.")
