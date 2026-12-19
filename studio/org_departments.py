"""Relax the two original department checks in an existing SQLite workspace."""
from collections import Counter


# Only the two shipped definitions. Preserve all other columns and constraints
# from the installed tables, including additions made after the original seed.
_OLD = {
    "org_members": "sector TEXT NOT NULL CHECK(sector IN ('studio','engineering','marketing','community','developers'))",
    "org_notes": "sector TEXT NOT NULL CHECK (sector IN ('studio','engineering','developers','marketing','community'))",
}
_NEW = "sector TEXT NOT NULL CHECK(length(sector) BETWEEN 1 AND 60)"


def _rebuild(db, table, definition):
    objects = db.execute("""SELECT sql FROM sqlite_master WHERE tbl_name=?
        AND type IN ('index','trigger') AND sql IS NOT NULL ORDER BY rowid""", (table,)).fetchall()
    replacement = f"{table}_department_upgrade"
    # Self references point at the final name. Do not rename the old table,
    # which could redirect other tables' foreign keys to a disposable copy.
    db.execute(f"CREATE TABLE {replacement} " + definition[definition.index("("):])
    fields = ",".join('"' + col[1].replace('"', '""') + '"'
                      for col in db.execute(f"PRAGMA table_info({table})"))
    if table == "org_members":  # org_notes.id is already its rowid.
        fields = "rowid," + fields
    db.execute(f"INSERT INTO {replacement}({fields}) SELECT {fields} FROM {table}")
    db.execute(f"DROP TABLE {table}")
    db.execute(f"ALTER TABLE {replacement} RENAME TO {table}")
    for sql, in objects:
        db.execute(sql)


def upgrade(db):
    """Caller owns the workspace write lock and must disable FKs before BEGIN."""
    changes = [(table, sql.replace(_OLD[table], _NEW, 1))
               for table, sql in db.execute("""SELECT name,sql FROM sqlite_master
                   WHERE type='table' AND name IN ('org_members','org_notes')""")
               if _OLD[table] in sql]
    if not changes:
        return
    if db.execute("PRAGMA foreign_keys").fetchone()[0]:
        raise RuntimeError("Disable foreign keys before upgrading department tables.")
    legacy = db.execute("PRAGMA legacy_alter_table").fetchone()[0]
    nested = db.in_transaction
    db.execute("SAVEPOINT department_upgrade")
    try:
        # Some old images have unrelated dangling references. Never introduce
        # or discard one. WITHOUT ROWID violations can repeat the same tuple.
        before = Counter(map(tuple, db.execute("PRAGMA foreign_key_check")))
        # External views and triggers refer to the final names throughout.
        db.execute("PRAGMA legacy_alter_table=ON")
        for table, definition in changes:
            _rebuild(db, table, definition)
        if Counter(map(tuple, db.execute("PRAGMA foreign_key_check"))) != before:
            raise RuntimeError("Department upgrade changed workspace references.")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK TO department_upgrade" if nested else "ROLLBACK")
        raise
    finally:
        db.execute(f"PRAGMA legacy_alter_table={legacy}")
        if db.in_transaction:
            db.execute("RELEASE department_upgrade")
