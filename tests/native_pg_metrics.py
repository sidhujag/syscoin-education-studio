"""Native PostgreSQL work/trace assertions for read-only scale fixtures.

EXPLAIN ANALYZE runs only the same pure SELECT statements demonstrated by the
fixtures. Its actual buffer counts are compared, rather than SQLite VM ticks.
Writes, DDL and side-effecting statements are never executed by instrumentation.
"""
from contextlib import contextmanager
from unittest.mock import patch

from psycopg import sql
from studio.pg_org import Database


class Work:
    def __init__(self):
        self.statements=[]
        self.plans=[]

    @property
    def blocks(self):
        return sum(
            plan.get(key,0)
            for plan in self.plans
            for key in ("Shared Hit Blocks","Shared Read Blocks","Local Hit Blocks","Local Read Blocks",
                        "Temp Read Blocks","Temp Written Blocks")
        )


@contextmanager
def measure_reads():
    result=Work()
    execute=Database.execute
    def observed(db, query, params=None):
        if isinstance(query,str):
            result.statements.append(query)
            # The fixtures' CTE reads are named roots/outputs, not mutating
            # data statements. Other SQL remains observable without re-running.
            prefix=query.lstrip().lower()
            if prefix.startswith(("select ","select\n","with roots(","with outputs(","with pairs(","with visible as (")):
                report=execute(db,"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "+query,params).fetchone()[0]
                result.plans.append(report[0]["Plan"])
        return execute(db,query,params)
    with patch.object(Database,"execute",observed):
        yield result


@contextmanager
def trace_statements():
    statements=[]
    execute=Database.execute
    def observed(db, query, params=None):
        if isinstance(query,str):
            statements.append(query)
        return execute(db,query,params)
    with patch.object(Database,"execute",observed):
        yield statements


def index_exists(db, name):
    return bool(db.execute("""SELECT 1 FROM pg_catalog.pg_class c
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname=current_schema() AND c.relname=%s AND c.relkind='i'""",(name,)).fetchone())


def advance_fixture_identity(db, table):
    """Explicitly imported synthetic IDs must advance PG's owned identity."""
    maximum=db.execute(sql.SQL("SELECT max(id) FROM {}").format(sql.Identifier(table))).fetchone()[0]
    db.execute("SELECT setval(pg_get_serial_sequence(%s,'id'),%s,true)",(table,maximum))
