"""Native shared organization fixture: isolated loopback schema, never user data."""
from contextlib import contextmanager

from tests.pg_fixture import pg_pool
from studio import pg_workspace


@contextmanager
def native_workspace(mode="independent", *, now=None):
    """Use the same shared production entry point on a disposable schema.

    pg_pool pins literal loopback addresses, creates a unique schema and
    drops it on exit. No fallback to actor-local SQLite for shared data.
    """
    from tests import seeded_roster
    with pg_pool(shared=True) as pool:
        with seeded_roster.workspace(mode, now=now):
            workspace = pg_workspace.Workspace(pool)
        with pool.connection() as pg:
            direct, snapshot = pg.execute(
                "SELECT to_regclass('org_members'), to_regclass('studio_block')"
            ).fetchone()
            if not direct or snapshot:
                raise AssertionError("Shared tests require the native PostgreSQL workspace.")
        yield workspace


@contextmanager
def without_index(workspace, name):
    """Run the negative control on the disposable schema across real pool checkouts."""
    from psycopg import sql
    with workspace.pool.connection() as pg:
        ddl, = pg.execute("SELECT pg_get_indexdef(%s::regclass)", (name,)).fetchone()
        pg.execute(sql.SQL("DROP INDEX {}").format(sql.Identifier(name)))
    try:
        yield
    finally:
        with workspace.pool.connection() as pg:
            pg.execute(ddl)


def interrupt_write():
    """Inject a rollback after domain edits but before native writer commit."""
    from unittest.mock import patch
    original = pg_workspace.Workspace.org_database

    @contextmanager
    def failed(workspace, write=False, **options):
        with original(workspace, write=write, **options) as db:
            yield db
            if write:
                raise InterruptedError("Synthetic native transaction interruption")

    return patch.object(pg_workspace.Workspace, "org_database", failed)


def native_pool(testcase):
    """Temporary PostgreSQL connection pool for Studio fixtures."""
    return testcase.enterContext(pg_pool())


def reopen_workspace(testcase, workspace):
    """Cold native worker, sharing only the same authoritative PG schema."""
    from studio.pg_store import Pool
    with workspace.pool.connection() as pg:
        schema, = pg.execute("SELECT current_schema()").fetchone()
    pool = Pool(workspace.pool.fixture_dsn, schema=schema, shared=True)
    testcase.addCleanup(pool.close)
    from tests.activity_fixture import register_activity_drains
    register_activity_drains(testcase)
    pool.fixture_dsn = workspace.pool.fixture_dsn
    return pg_workspace.Workspace(pool)


def restart_community(testcase, fixture):
    """Cold current test actor/owner service, replacing its own previous pool."""
    previous=fixture.path
    fixture.path=fixture.s.swarm.db_path=reopen_workspace(testcase,previous)
    if hasattr(fixture.s,"pool"):
        fixture.s.pool=fixture.path.pool
    previous.pool.close()
    return fixture.path


class SyntheticVectorEncoder:
    """Deterministic normalized 384-component vectors, no model files."""
    def __init__(self, tag="fixture-a"):
        self.tag = tag
        self.blocked = True

    def encode(self, texts, *, query=False):
        from struct import pack
        def vector(text):
            if self.blocked and "unsupported" in text:
                return None
            xy = (1,0) if query or "stronghit" in text else (.6,.8) if "weakhit" in text else (0,1)
            return self.tag, pack("=ff",*xy).ljust(1536,b"\0")
        return [vector(text) for text in texts]
