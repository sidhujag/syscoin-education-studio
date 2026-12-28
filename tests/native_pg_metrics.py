"""Native PostgreSQL work/trace assertions for read-only scale fixtures.

EXPLAIN ANALYZE runs only the same pure SELECT statements demonstrated by the
fixtures. Its actual buffer counts are compared, rather than SQLite VM ticks.
Writes, DDL and side-effecting statements are never executed by instrumentation.
"""
from contextlib import contextmanager
import re
from unittest.mock import patch

from psycopg import sql
from studio.pg_org import Database


class Work:
    def __init__(self):
        self.statements=[]
        self.plans=[]

    @property
    def blocks(self):
        return sum(plan_blocks(plan) for plan in self.plans)


def plan_blocks(plan):
    return sum(plan.get(key,0) for key in (
        "Shared Hit Blocks","Shared Read Blocks","Local Hit Blocks","Local Read Blocks",
        "Temp Read Blocks","Temp Written Blocks"))



# Trusted fixture SQL only: this is not an arbitrary SQL security boundary.
# Remove literals and bind names before testing command/function tokens; e.g.
# a chat kind 'update' or thread ceiling 'group;' is still a pure read.
_TOKEN = re.compile(r"""'(?:''|[^'])*'|"(?:""|[^"])*"|%\([a-z_][a-z_0-9]*\)s|--|/\*|[a-z_][a-z_0-9$]*|[;'$"]""", re.I)
_NON_READ = {
    "insert", "update", "delete", "merge", "create", "alter", "drop",
    "truncate", "grant", "revoke", "copy", "do", "set", "reset",
    "into", "lock", "listen", "unlisten", "notify", "vacuum", "analyze",
    "refresh", "reindex", "cluster", "discard", "commit", "rollback",
    "savepoint", "release", "prepare", "execute", "deallocate",
}
_SIDE_EFFECT = {
    "set_config", "setval", "nextval", "pg_notify", "pg_reload_conf",
    "pg_cancel_backend", "pg_terminate_backend", "pg_switch_wal",
    "lo_create", "lo_creat", "lo_unlink", "lo_import", "lo_export",
    "lo_put", "lowrite",
}


def is_pure_read(query):
    if not isinstance(query,str) or not re.match(r"\s*(?:SELECT|WITH)\b",query,re.I):
        return False
    tokens=[]
    for match in _TOKEN.finditer(query):
        token=match.group().lower()
        if token.startswith("'") and len(token)>1 or token.startswith("%("):
            continue
        quoted=token.startswith('"') and len(token)>1
        if quoted:
            token=token[1:-1].replace('""','"')
        if token in ("--","/*",";","'","$",'"'):
            return False
        if ((not quoted and token in _NON_READ) or token in _SIDE_EFFECT
                or token.startswith(("pg_advisory_","pg_try_advisory_"))
                or token in ("studio_app_form_ranges_apply",)):
            return False
        tokens.append(token if not quoted else "")
    return not any(a=="for" and b in ("share","key","no") for a,b in zip(tokens,tokens[1:]))


@contextmanager
def measure_reads():
    result=Work()
    execute=Database.execute
    def observed(db, query, params=None):
        if isinstance(query,str):
            result.statements.append(query)
            if is_pure_read(query):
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
