"""Direct PostgreSQL persistence of shared Studio coordination.

One workspace advisory lock preserves the current serialized authorization
and mutation boundary. No copied database, cache, runtime SQL translation,
or model/provider call runs under this transaction.
"""
from contextlib import contextmanager, nullcontext
from secrets import token_hex
import logging
import os

from psycopg.pq import TransactionStatus

from . import org_store, org_updates, pg_org, pg_vectors

FORMAT = 7
LOG = logging.getLogger(__name__)
_LOCK = "hashtext(current_schema()),hashtext('studio_workspace')"


def _bootstrap(db):
    # Fresh schema only. There is no conversion of a saved SQLite image.
    from . import org_founder
    org_store.install(db)
    org_founder.install(db)
    org_founder.initial(db)
    org_updates.install(db)


def _lock(pg, write):
    mode = "" if write else "_shared"
    pg.execute(f"SELECT pg_advisory_xact_lock{mode}({_LOCK})")


def _existing_format(pg):
    if pg.execute("SELECT to_regclass('studio_workspace') IS NULL").fetchone()[0]:
        return False
    row = pg.execute("SELECT format FROM studio_workspace WHERE id=1").fetchone()
    if not row or row[0] != FORMAT:
        raise RuntimeError("Studio requires a fresh native PostgreSQL workspace.")
    return True


@contextmanager
def startup(pool):
    """Reject an incompatible workspace before auth, vault or shared schema edits."""
    with pool.connection() as pg, pg.transaction():
        _lock(pg, True)
        if pg.execute("SHOW server_encoding").fetchone()[0] != "UTF8":
            raise RuntimeError("Studio requires a UTF-8 PostgreSQL workspace.")
        yield pg, _existing_format(pg)


class Workspace:
    def __init__(self, pool):
        if not pool.shared_coordination:
            raise ValueError("Use a shared coordination PostgreSQL pool.")
        self.pool = pool
        self.pgvector = os.environ.get("STUDIO_PGVECTOR") == "1"
        with startup(pool) as (pg, existing):
            from . import cloud_media
            cloud_media.install(pg)
            pg.execute("""CREATE TABLE IF NOT EXISTS studio_record_namespace(
                id integer PRIMARY KEY CHECK(id=1), namespace text NOT NULL)""")
            pg.execute("INSERT INTO studio_record_namespace VALUES(1,%s) ON CONFLICT DO NOTHING",
                       (token_hex(24),))
            self.record_namespace = pg.execute(
                "SELECT namespace FROM studio_record_namespace WHERE id=1").fetchone()[0]
            pg.execute("""CREATE TABLE IF NOT EXISTS studio_calendar_check(
                id integer PRIMARY KEY CHECK(id=1), seen timestamptz NOT NULL,
                deployment text NOT NULL, ok boolean NOT NULL)""")
            pg.execute("""CREATE TABLE IF NOT EXISTS studio_meet_host(
                id integer PRIMARY KEY CHECK(id=1), revision bigint NOT NULL,
                slot text NOT NULL, server_revision bigint NOT NULL, binding text NOT NULL,
                state text NOT NULL, worker text NOT NULL DEFAULT '', seen timestamptz)""")
            pg.execute("""CREATE TABLE IF NOT EXISTS studio_invitation_check(
                binding text PRIMARY KEY, claim text NOT NULL,
                started timestamptz NOT NULL, seen timestamptz, state text NOT NULL, matches jsonb NOT NULL)""")
            pg.execute("""CREATE TABLE IF NOT EXISTS studio_presence_workers(
                deployment text NOT NULL, model text NOT NULL, capacity integer NOT NULL,
                seen timestamptz NOT NULL, PRIMARY KEY(deployment,model,capacity))""")
            if not existing:
                pg.execute("""CREATE TABLE studio_workspace(
                    id integer PRIMARY KEY CHECK(id=1), format integer NOT NULL,
                    revision bigint NOT NULL, changed_xact bigint)""")
                pg.execute("INSERT INTO studio_workspace(id,format,revision) VALUES(1,%s,1)", (FORMAT,))
                db = pg_org.Database(pg, write=True)
                try:
                    _bootstrap(db)
                    pg_org.install_revision_triggers(db)
                finally:
                    db.close()
            else:
                # Publish references and add missing read indexes once under
                # the workspace lock. Both preserve the native storage format.
                from . import org_arrivals, org_cases, org_grants, org_groups, org_guide_catalog, org_peer_compute, org_peers, org_service_receipts
                db = pg_org.Database(pg, write=True)
                try:
                    org_guide_catalog.upgrade(db)
                    org_cases.install_work_index(db)
                    org_groups.install_archive_index(db)
                    org_peers.install_work_indexes(db)
                    org_peer_compute.install_report_index(db)
                    org_grants.install_current_index(db)
                    org_service_receipts.install_recent_index(db)
                    org_arrivals.install_status_index(db)
                finally:
                    db.close()

    def revision(self):
        """A wake hint. Every operation still checks its current authorization."""
        with self.pool.connection() as pg:
            return pg.execute("SELECT revision FROM studio_workspace WHERE id=1").fetchone()[0]

    @contextmanager
    def org_database(self, write=False, *, scoped=False, current_media=False):
        local = self.pool.local
        checkout = getattr(local, "portal_read", None)
        borrowed = getattr(local, "connection", None) is not None
        active = getattr(local, "org_scope", None)
        if current_media and (write or checkout is not None or borrowed):
            raise ValueError("Current media read requires its own read-only transaction.")
        if scoped and not write:
            raise ValueError("Scoped admission is a writer capability.")
        if write and (checkout is not None or active is not None):
            raise RuntimeError("Overlapping shared workspace edits are not allowed.")
        # Transfer a portal checkout once, after the shared lock and projection
        # finish. That connection was marked READ ONLY before session validation.
        with self.pool.connection() as pg, (
                checkout.pop_all() if checkout is not None else nullcontext()):
            # A previously borrowed Pool checkout may be idle. Start its
            # implicit outer transaction before transaction() makes a
            # savepoint; never commit a caller-owned transaction at scope exit.
            if borrowed and pg.info.transaction_status == TransactionStatus.IDLE:
                pg.execute("SELECT 1")
            # The server enforces READ ONLY even inside a savepoint after
            # a previous shared write. Rolling the read savepoint back restores
            # the outer transaction's mode and releases its own shared lock.
            # A standalone or portal read is one real MVCC snapshot. A
            # borrowed owner transaction keeps its existing lock/read-after-write
            # semantics; scoped writes cannot join an existing owner transaction.
            scoped = bool(scoped and not borrowed)
            snapshot = not write and not current_media and (not borrowed or checkout is not None)
            with pg.transaction(force_rollback=not write):
                if current_media:
                    # A waiting media/event fence must see the committed
                    # retirement on its next statement, independent of the
                    # database or role's default transaction isolation.
                    pg.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ ONLY")
                elif snapshot and checkout is None:
                    pg.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                elif not write:
                    pg.execute("SET LOCAL transaction_read_only=on")
                if not snapshot:
                    _lock(pg, write and not scoped)
                if current_media:
                    pg_org.fence(pg,"events",shared=True)
                local.org_scope = write
                db = pg_org.Database(pg, write=write, scoped=scoped, repeatable_snapshot=snapshot,
                                     vectors=pg_vectors.Store(pg) if self.pgvector else None)
                watched = None
                try:
                    if write:
                        try:
                            with pg.transaction():
                                watched = org_updates.watch(db)
                        except Exception:
                            LOG.warning("Workspace hints unavailable. Clients can still refresh.")
                    yield db
                    if watched is not None:
                        try:
                            with pg.transaction():
                                owner, members = org_updates.collect(db, watched)
                                if owner or members:
                                    from . import cloud_updates
                                    cloud_updates.publish(pg, self.record_namespace, owner, members)
                        except Exception:
                            LOG.warning("Workspace hint skipped. Clients can still refresh.")
                        finally:
                            try:
                                with pg.transaction():
                                    org_updates.stop(db)
                            except Exception:
                                LOG.warning("Workspace hint cleanup skipped.")
                finally:
                    db.close()
                    if active is None:
                        del local.org_scope
                    else:
                        local.org_scope = active
