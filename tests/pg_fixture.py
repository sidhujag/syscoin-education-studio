"""Opt-in isolated schema on a disposable loopback PostgreSQL server."""
from contextlib import contextmanager
from unittest import SkipTest
from uuid import uuid4
import os

if not os.getenv("STUDIO_TEST_PG_URL"):
    raise SkipTest("Set STUDIO_TEST_PG_URL for temporary local Postgres tests.")

import psycopg
from psycopg import sql
from studio.pg_store import Pool


@contextmanager
def pg_pool():
    dsn = os.environ["STUDIO_TEST_PG_URL"]
    params = psycopg.conninfo.conninfo_to_dict(dsn)
    if params.get("host") not in ("127.0.0.1","::1","localhost") or params.get("hostaddr") or params.get("service"):
        raise ValueError("Use an isolated local database for tests.")
    name = "test_" + uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))
        pool = Pool(dsn, schema=name)
        try:
            yield pool
        finally:
            pool.close()
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(name)))
