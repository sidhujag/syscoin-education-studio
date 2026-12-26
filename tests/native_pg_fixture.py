"""Native shared organization fixture: isolated loopback schema, never user data."""
from contextlib import contextmanager
from pathlib import Path

from tests.pg_fixture import pg_pool
from studio import pg_workspace

SOURCES = Path(__file__).resolve().parents[1] / "sources"

@contextmanager
def native_workspace():
    """Use the same shared production entry point on a disposable schema.

    pg_pool pins literal loopback addresses, creates a unique schema and
    drops it on exit. No fallback to actor-local SQLite for shared data.
    """
    with pg_pool() as pool:
        workspace = pg_workspace.Workspace(pool, SOURCES)
        with pool.connection() as pg:
            direct, snapshot = pg.execute(
                "SELECT to_regclass('org_members'), to_regclass('studio_block')"
            ).fetchone()
            if not direct or snapshot:
                raise AssertionError("Shared tests require the native PostgreSQL workspace.")
        yield workspace
