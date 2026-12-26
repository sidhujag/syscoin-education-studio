"""Native PostgreSQL assertions for disposable signed-workspace fixtures."""
from contextlib import contextmanager
import re
from unittest.mock import patch

from studio import pg_workspace
from tests.native_pg_fixture import SOURCES


def reopen(workspace):
    return pg_workspace.Workspace(workspace.pool, SOURCES)


def relations(db, kind=None):
    return tuple(db.execute("""SELECT c.relname,c.relkind FROM pg_class c
        JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=current_schema()
        AND c.relkind IN ('r','i','S') ORDER BY c.relname""")) if kind is None else tuple(
            r[0] for r in db.execute("""SELECT c.relname FROM pg_class c
                JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=current_schema()
                AND c.relkind=%s ORDER BY c.relname""",(kind,)))


def schema(db):
    return tuple((r[0],r[1]) for r in relations(db))


def unvalidated_fks(db):
    return db.execute("""SELECT c.conname FROM pg_constraint c JOIN pg_namespace n ON n.oid=c.connamespace
        WHERE n.nspname=current_schema() AND c.contype='f' AND NOT c.convalidated""").fetchall()


def stored_text(db):
    # Synthetic fixtures only: verify absence from *all* stored fields, including
    # BYTEA (JSON renders its hex bytes), not merely the expected public projection.
    return "\n".join(row[0] for name in relations(db,'r') for row in db.execute(
        'SELECT row_to_json(t)::text FROM "'+name.replace('"','""')+'" t'))


def advance_identity(db, table):
    # Scale fixtures insert historical explicit IDs. Native sequences do not infer
    # their watermark from those inserts; subsequent normal signed writes should
    # append after the seeded archive, as they do with genuine generated records.
    if table not in ('org_events','org_chat_groups'):
        raise ValueError("Unexpected synthetic identity table")
    db.execute(f"SELECT setval(pg_get_serial_sequence(%s,'id'),(SELECT max(id) FROM {table}),true)",(table,))


@contextmanager
def measured(db, *, work=None, sql=None, relation_work=None):
    """Preserve actual queries and measure executor work, not SQLite VM ticks.

    Native EXPLAIN ANALYZE counts scanned rows (including rejected rows) on the
    same transaction; never execute mutations twice. SQL trace is actual native
    dispatch and has no effect on the queries.
    """
    run = db.execute
    def count(query, params=None):
        if sql is not None:
            sql.append(str(query))
        statement = str(query).lstrip().upper()
        if work is not None and statement.startswith(("SELECT","WITH")) and not re.search(r"\b(?:INSERT|UPDATE|DELETE|MERGE|SETVAL|NEXTVAL)\b",statement):
            plan = run("EXPLAIN (ANALYZE, FORMAT JSON) "+query,params).fetchone()[0][0]["Plan"]
            def visited(node):
                scans = 0
                if ("Scan" in node["Node Type"] or "Join" in node["Node Type"]):
                    scans = node.get("Actual Loops",0) * (node.get("Actual Rows",0)
                        + node.get("Rows Removed by Filter",0) + node.get("Rows Removed by Join Filter",0)
                        + node.get("Rows Removed by Index Recheck",0))
                if relation_work is not None and node.get("Relation Name"):
                    name=node["Relation Name"]
                    relation_work[name]=relation_work.get(name,0)+scans
                return scans+sum(visited(child) for child in node.get("Plans",()))
            work.append(visited(plan))
        return run(query,params)
    with patch.object(db,"execute",side_effect=count):
        yield

def assert_read_only(sql):
    assert not any(re.match(r"\s*(?:INSERT|UPDATE|DELETE|MERGE|CREATE|DROP|ALTER|TRUNCATE)\b",q,re.I)
                   for q in sql),sql


def drop_discussion_triggers(db):
    """Remove generated discussion triggers and their native fixture functions."""
    rows=db.execute("""SELECT t.tgname,c.relname FROM pg_trigger t
        JOIN pg_class c ON t.tgrelid=c.oid JOIN pg_namespace n ON c.relnamespace=n.oid
        WHERE n.nspname=current_schema() AND NOT t.tgisinternal
        AND t.tgname LIKE 'org_discussion_%'""").fetchall()
    for trigger,table in rows:
        db.execute('DROP TRIGGER "'+trigger.replace('"','""')+'" ON "'+table.replace('"','""')+'"')

    # PostgreSQL function objects outlive their dropped triggers/tables. This
    # fixture deliberately removes the complete derived projection so explicit
    # reconstruction starts with the same objects as a fresh native installer.
    for name in ("add","link","move","remove","edit","simulate","restore"):
        db.execute(f"DROP FUNCTION IF EXISTS org_discussion_{name}_row()")
