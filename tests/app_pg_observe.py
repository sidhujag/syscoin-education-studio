"""Native Apps scale assertions using the shared actual-query observer."""
from tests.native_signed_checks import measured


def measured_read(db, read):
    work = []
    with measured(db, work=work):
        result = read()
    return result, sum(work)


def indexes(db):
    return tuple(tuple(row) for row in db.execute(
        "SELECT indexname,indexdef FROM pg_indexes WHERE schemaname=current_schema() ORDER BY indexname"))


def relation_revision(db):
    return db.execute("SELECT revision FROM studio_workspace WHERE id=1").fetchone()[0]


def advance_identity(db, table):
    # Synthetic scale fixtures explicitly assign historical IDs. Preserve
    # ordinary subsequent identity allocation in the tested native store.
    from psycopg import sql
    db.execute(sql.SQL("SELECT setval(pg_get_serial_sequence(%s,'id'),max(id),true) FROM {}").format(
        sql.Identifier(table)), (table,))
