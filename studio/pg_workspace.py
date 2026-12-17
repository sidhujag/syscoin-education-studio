"""Shared organization persistence. SQL runs in RAM, only Postgres commits state.

The existing planner relies on SQLite JSON1, custom triggers, rowid and exact
transaction semantics. Keep that query engine, never a per-container DB file.
Postgres locks a workspace revision for each transaction, stores compressed
blocks, and only ships changed blocks to warm readers. No database transaction
is held over a model request. This is deliberately a single-workspace design.
"""
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
from secrets import token_hex
from tempfile import TemporaryDirectory
import sqlite3
import zlib

from . import org_store

BLOCK = 16384
FORMAT = 3


def _bootstrap(sources):
    # Only ever create the empty seed here. No owner messages, keys or existing
    # state touch the filesystem, even at cold start.
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "empty.sqlite"
        org_store.init(path)
        with closing(sqlite3.connect(path)) as db:
            if db.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                raise RuntimeError("Cannot initialize Studio.")
            return db.serialize()


def _chunks(image):
    return tuple(image[i:i+BLOCK] for i in range(0, len(image), BLOCK))


def _persist(pg, prior, image, revision):
    blocks = _chunks(image)
    if pg.execute("""UPDATE studio_workspace SET revision=%s,nblocks=%s,digest=%s
            WHERE id=1 AND revision=%s""",
            (revision,len(blocks),sha256(image).digest(),revision-1)).rowcount != 1:
        raise RuntimeError("Overlapping workspace edits require a new transaction.")
    changed = [(i, revision, zlib.compress(block, 1)) for i, block in enumerate(blocks)
               if i >= len(prior) or block != prior[i]]
    if len(prior) > len(blocks):
        pg.execute("DELETE FROM studio_block WHERE ordinal >= %s", (len(blocks),))
    if changed:
        indexes, versions, payload = map(list, zip(*changed))
        pg.execute("""INSERT INTO studio_block(ordinal,revision,payload)
            SELECT * FROM unnest(%s::int[],%s::bigint[],%s::bytea[])
            ON CONFLICT (ordinal) DO UPDATE SET revision=excluded.revision,
              payload=excluded.payload""", (indexes,versions,payload))


class Workspace:
    def __init__(self, pool, sources):
        self.pool = pool
        self._cache = None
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
                _persist(pg, (), _bootstrap(sources), 1)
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
                revision, _, blocks, image = self._load(pg, True, False)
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
                    _persist(pg, blocks, db.serialize(), revision+1)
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
        _, revision, count, digest = row
        cached = self._cache
        if cached and cached[:2] == (revision,digest):
            return cached
        since, blocks = (cached[0], list(cached[2][:count])) if cached and cached[0]<revision else (0, [])
        blocks.extend([None]*(count-len(blocks)))
        for i, payload in pg.execute("SELECT ordinal,payload FROM studio_block WHERE revision>%s", (since,)):
            if i < 0 or i >= count:
                raise RuntimeError("Invalid workspace block.")
            blocks[i] = zlib.decompress(payload)
        if not blocks or None in blocks:
            raise RuntimeError("Missing workspace block.")
        image = b"".join(blocks)
        if sha256(image).digest() != digest:
            raise RuntimeError("Workspace integrity check failed.")
        result = revision, digest, tuple(blocks), image
        # Cache only data read from Postgres. Never publish edits before commit.
        if publish:
            self._cache = result
        return result

    @contextmanager
    def org_database(self, write=False):
        # An enclosing control operation may still roll back a prior edit.
        # Never let its uncommitted revision become an incremental-read base.
        publish = getattr(self.pool.local,"connection",None) is None
        with self.pool.connection() as pg, closing(sqlite3.connect(":memory:")) as db:
            revision, digest, blocks, image = self._load(pg, write, publish)
            db.deserialize(image)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA temp_store=MEMORY")
            if not write:
                db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            yield db
            db.commit()
            if write:
                after = db.serialize()
                if sha256(after).digest() != digest:
                    _persist(pg, blocks, after, revision+1)
