"""Native PostgreSQL rows and transactions for shared Studio coordination.

SQL belongs to each domain module. This boundary does not translate SQL,
change parameter types, serialize a database, or hide transaction commits.
"""
from collections.abc import Sequence
import json
from contextlib import contextmanager
from uuid import uuid4

from psycopg import sql


def fence(pg, family, *keys, shared=False):
    """Typed transaction-scoped native lock; collisions only add waiting."""
    name = "studio_scope:" + json.dumps([family, *keys], ensure_ascii=True, separators=(",", ":"))
    mode = "_shared" if shared else ""
    pg.execute(f"SELECT pg_advisory_xact_lock{mode}(hashtext(current_schema()),hashtext(%s))", (name,))


def event_audience(pg, *actors, shared=False):
    """The global publication barrier plus ordered participant frontiers.

    A plain independent direct post can allocate out of order with a disjoint
    pair; a participant replay must still wait for every earlier post visible
    to that participant. Broad publishers retain the exclusive global gate.
    """
    fence(pg, "events", shared=True)
    # The bigint advisory namespace cannot collide with the two-int global
    # or pair locks. Order the *physical* keys, not actor names, so even an
    # actual hash collision cannot reverse acquisition order or upgrade the
    # shared global barrier. The existing personal single-slot lock never
    # acquires a shared Studio frontier.
    mode="_shared" if shared else ""
    # PostgreSQL evaluates the volatile SELECT output after ORDER BY when
    # that output is not referenced by DISTINCT/ORDER BY/GROUP BY. Keep
    # physical deduplication in the input, and sort by the numeric input
    # key (not the lock call) in the outer statement.
    pg.execute(f"""SELECT pg_advisory_xact_lock{mode}(key) FROM (
        SELECT DISTINCT hashtextextended(
            json_build_array(current_schema(),'studio-event-actor',actor)::text,0) AS key
        FROM unnest(%s::text[]) AS people(actor)) AS keys
        ORDER BY key""",(list(actors),)).fetchall()


class Row(Sequence):
    """Named/positional immutable record; dict(row) and tuple(row) are supported."""
    __slots__ = ("_values", "_names", "_indexes")

    def __init__(self, values, names, indexes):
        self._values = tuple(values)
        self._names, self._indexes = names, indexes

    def keys(self):
        return self._names

    def __getitem__(self, key):
        if isinstance(key, str):
            return self._values[self._indexes[key.lower()]]
        return self._values[key]

    def __len__(self):
        return len(self._values)

    def __iter__(self):
        return iter(self._values)

    def __eq__(self, other):
        return (isinstance(other, Row) and self._names == other._names
                and self._values == other._values)


def row_factory(cursor):
    names = tuple(column.name for column in cursor.description or ())
    indexes = {}
    for i, name in enumerate(names):
        indexes.setdefault(name.lower(), i)
    return lambda values: Row(values, names, indexes)


class Result:
    __slots__ = ("_db", "_cursor")

    def __init__(self, db, cursor):
        self._db, self._cursor = db, cursor

    @property
    def rowcount(self):
        self._db._check()
        return self._cursor.rowcount

    def fetchone(self):
        self._db._check()
        return self._cursor.fetchone()

    def fetchall(self):
        self._db._check()
        return self._cursor.fetchall()

    def fetchmany(self, size=1):
        self._db._check()
        return self._cursor.fetchmany(size)

    def __iter__(self):
        return self

    def __next__(self):
        self._db._check()
        return next(self._cursor)


def relation_kinds(connection, *names):
    """Resolve tables and indexes in this workspace together, including uncommitted DDL."""
    return {row[0]: row[1] for row in connection.execute("""SELECT relname,relkind FROM pg_catalog.pg_class
        WHERE relnamespace=to_regnamespace(quote_ident(current_schema()))
        AND relname=ANY(%s::name[])""", (list(names),))}


class Database:
    """Scoped connection; statements use psycopg's native SQL and parameters."""
    def __init__(self, pg, *, write=False, vectors=None, scoped=False, repeatable_snapshot=False):
        self._pg, self.write, self.vectors = pg, write, vectors
        self.scoped = scoped
        # Only the workspace entry point that establishes an independent
        # REPEATABLE READ READ ONLY transaction can enable snapshot caches.
        self.repeatable_snapshot = bool(repeatable_snapshot and not write)
        self._valid = True

    def _check(self):
        if not self._valid:
            raise RuntimeError("The shared database scope is closed.")

    def close(self):
        self._valid = False

    @property
    def in_transaction(self):
        self._check()
        return bool(self._pg.info.transaction_status)

    def execute(self, query, params=None):
        self._check()
        cursor = self._pg.cursor(row_factory=row_factory)
        try:
            cursor.execute(query, params or None)
            return Result(self, cursor)
        except BaseException:
            cursor.close()
            raise

    @contextmanager
    def stream(self, query, params=None):
        """Explicit bounded native server cursor in the current transaction."""
        self._check()
        with self._pg.cursor(name="studio_" + uuid4().hex, row_factory=row_factory) as cursor:
            cursor.execute(query, params or None)
            yield Result(self, cursor)

    def executemany(self, query, params):
        self._check()
        if not self.write:
            self.close()
            raise RuntimeError("A shared database projection cannot edit the workspace.")
        cursor = self._pg.cursor(row_factory=row_factory)
        try:
            cursor.executemany(query, params)
            return Result(self, cursor)
        except BaseException:
            cursor.close()
            raise

    def transaction(self, *, force_rollback=False):
        self._check()
        return self._pg.transaction(force_rollback=force_rollback)

    def lock_scope(self, family, *keys, shared=False):
        """Native typed transaction fence within the shared authority admission.

        The family and keys are called by trusted domain code, never SQL or a
        client-supplied lock scope. Hash collisions only cause extra waiting.
        """
        if not self.scoped:
            return
        fence(self._pg, family, *keys, shared=shared)

    def lock_event_audience(self, *actors, shared=False):
        if self.scoped:
            event_audience(self._pg, *actors, shared=shared)

    def table_exists(self, name):
        """Exact relation in this workspace's current schema, never another tenant."""
        return bool(self.execute("""SELECT 1 FROM pg_catalog.pg_class c
            WHERE c.relnamespace=to_regnamespace(quote_ident(current_schema()))
            AND c.relname=%s AND c.relkind IN ('r','p')""",(name,)).fetchone())

    def relation_kinds(self, *names):
        return relation_kinds(self, *names)

    def existing_tables(self, *names):
        return {name for name, kind in self.relation_kinds(*names).items() if kind in ("r", "p")}


# PostgreSQL's durable revision is a wake hint only. A transaction changing
# rows advances it once; an actual no-op UPDATE and a rolled back savepoint
# cannot publish a new revision. Defer the singleton row until outer commit,
# not the first domain statement or an enclosing caller savepoint.
_REVISION_TRIGGER = """
CREATE FUNCTION studio_org_changed() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND OLD IS NOT DISTINCT FROM NEW THEN
        RETURN NULL;
    END IF;
    IF current_setting('studio.revision_published',true)='on' THEN
        RETURN NULL;
    END IF;
    UPDATE studio_workspace SET revision=revision+1, changed_xact=txid_current()
       WHERE id=1 AND changed_xact IS DISTINCT FROM txid_current();
    PERFORM set_config('studio.revision_published','on',true);
    RETURN NULL;
END
$$
"""


def install_revision_triggers(db):
    db.execute(_REVISION_TRIGGER)
    rows = db.execute("""SELECT c.relname FROM pg_catalog.pg_class c
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname=current_schema() AND c.relkind='r'
          AND (left(c.relname,4)='org_' OR c.relname IN
            ('agent_tools','agent_tool_versions','agent_tool_runs','agent_tool_decisions','agent_tool_holdouts',
             'operations_poll','operations_samples','research_activity'))
        ORDER BY c.relname""").fetchall()
    for table, in rows:
        db.execute(sql.SQL("""CREATE CONSTRAINT TRIGGER studio_org_dirty
            AFTER INSERT OR UPDATE OR DELETE ON {} DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
            EXECUTE FUNCTION studio_org_changed()""").format(sql.Identifier(table)))
