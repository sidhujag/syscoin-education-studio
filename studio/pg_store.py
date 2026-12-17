"""Postgres transactions shared by the portal and background organization."""
from contextlib import contextmanager
from threading import local

from psycopg_pool import ConnectionPool


class Pool:
    """Reuse connections per process. Nested store calls join the outer transaction."""
    def __init__(self, dsn, *, schema=None):
        kwargs = {"connect_timeout": 8, "prepare_threshold": None}
        if schema is not None:
            # Per-test search path, on a local PostgreSQL server.
            import re
            if not re.fullmatch(r"test_[0-9a-f]{32}", schema):
                raise ValueError("Invalid test schema")
            kwargs["options"] = "-csearch_path=" + schema
        self._connections = ConnectionPool(dsn, kwargs=kwargs, open=False,
            min_size=0, max_size=5, max_idle=60, timeout=12, num_workers=1,
            check=ConnectionPool.check_connection)
        self._connections.open()
        self.local = local()

    @contextmanager
    def connection(self):
        current = getattr(self.local,"connection",None)
        if current is not None:
            yield current
            return
        with self._connections.connection() as db:
            self.local.connection = db
            try:
                yield db
            finally:
                del self.local.connection

    def close(self):
        self._connections.close()
