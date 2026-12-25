"""Provider-free SQL/roster test fixtures, independent of retired hosted tests."""
from base64 import urlsafe_b64encode
from contextlib import contextmanager, nullcontext
from hashlib import sha256
from pathlib import Path
import sqlite3
from threading import Lock, local

from studio import org_store, pg_workspace
from tests import seeded_roster

ROOT = urlsafe_b64encode(b"w"*32).decode()
NOW = 1_800_000_000


class _SQL:
    """Translate the two encrypted block tables only. The workspace is SQLite."""
    def __init__(self, db):
        self.db = db

    def transaction(self):
        return nullcontext()

    def cursor(self):
        return nullcontext(self)

    def execute(self, sql, args=()):
        if "to_regclass" in sql:
            return self.db.execute("SELECT 1,1")
        if "s.slot=ANY(%s)" in sql:
            # Model the first-revision fingerprint using the encrypted seal.
            # PostgreSQL tests exercise the complete block fingerprint SQL.
            return [(slot, image) for slot, image in self.db.execute(
                "SELECT slot,CASE WHEN revision=1 THEN hex(seal) END FROM agent_snapshots")
                if slot in args[0]]
        if "pg_advisory_xact_lock" in sql:
            return self.db.execute("SELECT 1")  # already under BEGIN IMMEDIATE
        if "agent_snapshot_blocks" in sql and "ordinal=ANY(%s)" in sql:
            positions=args[-1]
            sql=sql.replace("ordinal=ANY(%s)","ordinal IN ("+",".join("%s" for _ in positions)+")")
            args=(*args[:-1],*positions)
        sql = sql.replace(" FOR UPDATE", "").replace(" FOR SHARE NOWAIT", "").replace(" FOR SHARE", "").replace("octet_length", "length")
        return self.db.execute(sql.replace("%s", "?"), args)

    def executemany(self, sql, args):
        return self.db.executemany(sql.replace("%s", "?"), args)


class _Fixture:
    def __init__(self, directory):
        self.local = local()
        self.pool = self
        self.record_namespace = "c"*48
        self.team = Path(directory)/"studio"
        self.personal = Path(directory)/"slots"
        seeded_roster.init(self.team, NOW)
        with org_store.database(self.personal, write=True) as db:
            db.execute("CREATE TABLE agent_snapshots(slot PRIMARY KEY,format,revision,size,seal)")
            db.execute("CREATE TABLE agent_snapshot_blocks(slot,ordinal,revision,payload,PRIMARY KEY(slot,ordinal))")

    @contextmanager
    def _checkout(self, path, write):
        if getattr(self.local, "connection", None) is not None:
            raise AssertionError("Nested personal/workspace transactions")
        self.local.connection = True
        try:
            with org_store.database(path, write=write) as db:
                yield db
        finally:
            del self.local.connection

    @contextmanager
    def connection(self):
        with self._checkout(self.personal, True) as db:
            yield _SQL(db)

    def org_database(self, write=False):
        return self._checkout(self.team, write)


class _Blocks(_SQL):
    def execute(self, sql, args=()):
        if "FROM unnest(" in sql:
            return self.db.executemany("INSERT OR REPLACE INTO studio_block VALUES(?,?,?)", zip(*args))
        return super().execute(sql, args)


class _Pool:
    """One committed block store, shared by independent worker instances.

    Only the PostgreSQL connection and SQL dialect are simulated. Workspace
    images, incremental block reads and writes and personal sealing are real.
    """
    def __init__(self, workspace_image=None):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.create_function("sha256",1,lambda value: sha256(value).digest())
        self.lock = Lock()
        self.local = local()
        self.db.executescript("""
            CREATE TABLE studio_workspace(id PRIMARY KEY,format,revision,nblocks,digest);
            CREATE TABLE studio_block(ordinal PRIMARY KEY,revision,payload);
            CREATE TABLE studio_media(id PRIMARY KEY,event_id,size,preview);
            CREATE TABLE studio_media_chunk(id,part,data);
            CREATE TABLE agent_snapshots(slot PRIMARY KEY,format,revision,size,seal);
            CREATE TABLE agent_snapshot_blocks(slot,ordinal,revision,payload,PRIMARY KEY(slot,ordinal));
        """)
        with self.connection() as pg:
            self.db.execute("INSERT INTO studio_workspace VALUES(1,?,0,0,'')", (pg_workspace.FORMAT,))
            pg_workspace._persist(pg, b"", seeded_roster.image() if workspace_image is None else workspace_image, 1)

    @contextmanager
    def connection(self):
        if getattr(self.local, "connection", None) is not None:
            yield self.local.connection
            return
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.local.connection = _Blocks(self.db)
            try:
                yield self.local.connection
            finally:
                del self.local.connection


class _Workspace(pg_workspace.Workspace):
    def __init__(self, pool):
        self.pool = pool
        self.record_namespace = "e"*48
        self._cache = None
        self._loading = Lock()


class _EmptyStore(_Blocks):
    """Run the real Workspace constructor against the offline block adapter."""
    local = None

    @contextmanager
    def connection(self):
        if self.db.in_transaction:
            yield self
            return
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            yield self

    def execute(self, sql, args=()):
        if "to_regclass" in sql and "IS NULL" in sql:
            return self.db.execute("SELECT NOT EXISTS(SELECT 1 FROM sqlite_master WHERE name=?)",(sql.split("'")[1],))
        if "FROM studio_media" in sql and "event_id=ANY" in sql:
            return []
        return super().execute(sql.replace("''::bytea","X''"),args)



def place(ref, manager="founder", sector="studio", rank="staff", role="Product researcher"):
    return dict(application=ref, manager=manager, sector=sector, rank=rank, role=role)


def defer(ref):
    return place(ref, "", "", "defer", "")


def current(packet):
    return {r["name"]:place(r["application"], role=r["role"], **r["assignment"])
            for r in packet["applications"] if r["current"]}



# Public synthetic reference example; no hosted lookup fixture import.
URL="https://docs.example.invalid/reference/example#parameters"
CARD=dict(title="Word counts",summary="Check the example with the documented arguments.",url=URL,
          example="client.example.create(mode='demo')")
