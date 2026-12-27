"""Postgres transactions shared by the portal and background organization."""
from contextlib import ExitStack, contextmanager
from threading import local

from psycopg import IsolationLevel
from psycopg_pool import ConnectionPool

from . import pg_tls


@contextmanager
def controls(pool):
    """Serialize owner controls with starts and key changes in this workspace."""
    with pool.connection() as pg:
        pg.execute("SELECT pg_advisory_xact_lock(hashtext(current_schema()),hashtext('studio_controls'))")
        yield pg


class Pool:
    """Reuse connections per process. Nested store calls join the outer transaction."""
    def __init__(self, dsn, *, schema=None, shared=False):
        if type(shared) is not bool:
            raise ValueError("Choose the shared coordination pool explicitly.")
        self._shared_coordination = shared
        kwargs = {"connect_timeout": 8, "prepare_threshold": None}
        if schema is not None:
            # Per-test search path, on a local PostgreSQL server.
            import re
            if not re.fullmatch(r"test_[0-9a-f]{32}", schema):
                raise ValueError("Invalid test schema")
            kwargs["options"] = "-csearch_path=" + schema
        with ExitStack() as resources:
            url = resources.enter_context(pg_tls.connection_string(dsn))
            self._connections = ConnectionPool(url, kwargs=kwargs, open=False,
                min_size=0, max_size=5, max_idle=60, timeout=12, num_workers=1,
                check=ConnectionPool.check_connection)
            resources.callback(self._connections.close)
            self._connections.open()
            # A signed read can hold its ordinary writer connection while a
            # coherent, server-enforced read-only projection uses another.
            # A separate pool avoids nested checkout deadlock; neither lane
            # can wait for a connection held by the other.
            self._snapshots = None
            if shared:
                self._snapshots = ConnectionPool(url, kwargs=kwargs, open=False,
                    min_size=0, max_size=5, max_idle=60, timeout=12, num_workers=1,
                    check=ConnectionPool.check_connection)
                resources.callback(self._snapshots.close)
                self._snapshots.open()
            self._resources = resources.pop_all()
        self.local = local()

    @property
    def shared_coordination(self):
        return self._shared_coordination

    def _shared_checkout(self, db):
        # A transaction waiting on an authority or publication fence must
        # see the winner's committed changes on its next statement. Set the
        # lazy client's default before any SQL, not inside a borrowed scope.
        # Explicit portal/standalone read-only snapshots still select RR.
        if self._shared_coordination and db.isolation_level != IsolationLevel.READ_COMMITTED:
            db.isolation_level = IsolationLevel.READ_COMMITTED
        return db

    @contextmanager
    def connection(self):
        current = getattr(self.local,"connection",None)
        if current is not None:
            yield current
            return
        checkout = getattr(self.local, "portal_read", None)
        if checkout is not None:
            # Wait for the first SQL request. Missing or malformed sessions
            # are rejected locally without waiting for the database.
            self.local.connection = self._shared_checkout(checkout.enter_context(self._connections.connection()))
            checkout.callback(delattr, self.local, "connection")
            # Auth/session SELECTs and the first shared projection share a
            # server-enforced read-only transaction from its first statement.
            self.local.connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            yield self.local.connection
            return
        with self._connections.connection() as db:
            self.local.connection = self._shared_checkout(db)
            try:
                yield db
            finally:
                del self.local.connection

    @contextmanager
    def session_read(self):
        """One session SELECT. Never change the mode of an enclosing transaction."""
        if hasattr(self.local, "connection") or hasattr(self.local, "portal_read"):
            with self.connection() as db:
                yield db
            return
        # Keep the standard pool check. No other store can join this checkout.
        with self._connections.connection() as db:
            if getattr(db, "autocommit", None) is not False:
                yield db
                return
            try:
                db.autocommit = True
                yield db
            finally:
                if not db.closed:
                    try:
                        db.autocommit = False
                    except BaseException:
                        # The next borrower must never inherit autocommit.
                        db.close()
                        raise

    @contextmanager
    def portal_read(self):
        """A fresh checkout can serve both session validation and a read-only view."""
        if hasattr(self.local, "connection") or hasattr(self.local, "portal_read"):
            # An enclosing transaction may contain uncommitted workspace edits.
            yield
            return
        # The first workspace read takes over this checkout so its row lock
        # ends with the read. Denied requests release it here instead.
        with ExitStack() as checkout:
            self.local.portal_read = checkout
            checkout.callback(delattr, self.local, "portal_read")
            yield

    @contextmanager
    def snapshot_connection(self):
        if not self._shared_coordination or self._snapshots is None:
            raise RuntimeError("A shared coordination snapshot is unavailable.")
        with self._snapshots.connection() as pg:
            with pg.transaction(force_rollback=True):
                pg.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                yield pg

    def listener(self):
        """A dedicated autocommit session on the existing TLS / SSH route."""
        import psycopg
        pool = self._connections
        if pool.closed:
            raise ConnectionError("Database pool closed.")
        return psycopg.connect(pool.conninfo, autocommit=True, **pool.kwargs)

    def on_close(self, cleanup):
        self._resources.callback(cleanup)

    def close(self):
        self._resources.close()
