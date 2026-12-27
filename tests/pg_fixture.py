"""Opt-in isolated schema on a disposable loopback PostgreSQL server."""
from contextlib import contextmanager
from unittest import SkipTest
from uuid import uuid4
import os

if not os.getenv("STUDIO_TEST_PG_URL"):
    raise SkipTest("Set STUDIO_TEST_PG_URL for temporary local Postgres tests.")

import psycopg
from psycopg import pq, sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from studio.pg_store import Pool


@contextmanager
def pg_pool(*, shared=False):
    dsn = os.environ["STUDIO_TEST_PG_URL"]
    params = conninfo_to_dict(dsn)
    # libpq can fill an omitted hostaddr from the environment or a service
    # definition, bypassing the explicit host check (even with host=localhost).
    if (params.get("host") not in ("127.0.0.1","::1","localhost")
            or params.get("hostaddr") or params.get("service")
            or os.getenv("PGHOSTADDR") or os.getenv("PGSERVICE")):
        raise ValueError("Use an isolated local database for tests.")
    host = params["host"]
    addresses = ("127.0.0.1", "::1") if host == "localhost" else (host,)
    # Snapshot libpq's connection identity defaults before any connection.
    # Explicit identity parameters override a service file or PG* defaults
    # introduced later, including when a lazy pool opens another connection.
    defaults = {opt.keyword.decode(): opt.val.decode() for opt in pq.Conninfo.get_defaults()
                if opt.val is not None}
    port = params.get("port") or defaults.get("port")
    user = params.get("user") or defaults.get("user")
    dbname = params.get("dbname") or defaults.get("dbname") or user
    if not port or not port.isdecimal() or not 1 <= int(port) <= 65535 or not user or not dbname:
        raise ValueError("Use an isolated local database for tests.")
    # Keep the original hostname for TLS verification. For localhost, both
    # literal loopback addresses are safe fallbacks without DNS resolution.
    identity = dict(host=",".join([host]*len(addresses)), hostaddr=",".join(addresses),
                    port=port, user=user, dbname=dbname)
    for option in ("sslmode", "sslrootcert", "sslcert", "sslkey", "sslcrl", "sslcrldir",
                   "ssl_min_protocol_version", "ssl_max_protocol_version", "gssencmode"):
        if option not in params and option in defaults:
            identity[option] = defaults[option]
    local_dsn = make_conninfo(dsn, **identity)
    name = "test_" + uuid4().hex
    with psycopg.connect(local_dsn, autocommit=True) as conn:
        address = conn.info.hostaddr
        if address not in addresses:
            raise ValueError("Use an isolated local database for tests.")
        # Pin the actual loopback server chosen for schema creation, rather
        # than allowing a reconnect to fail over to a different local server.
        pool_dsn = make_conninfo(local_dsn, host=host, hostaddr=address)
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))
        try:
            pool = Pool(pool_dsn, schema=name, shared=shared)
            # Fresh test processes and sibling pools must inherit the exact
            # endpoint that created this schema, not the raw environment DSN.
            pool.fixture_dsn = pool_dsn
            try:
                yield pool
            finally:
                pool.close()
        finally:
            # Drop the schema even if opening or closing the pool fails.
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(name)))
