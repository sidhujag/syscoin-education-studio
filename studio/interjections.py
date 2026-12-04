"""Optional operator notes applied to subsequent stages of an active run."""
from contextlib import closing
import re
import time
from .capabilities import connect
from . import editorial

TABLE = """CREATE TABLE IF NOT EXISTS run_interjections(
 id INTEGER PRIMARY KEY,run_id TEXT NOT NULL REFERENCES runs(id),body TEXT NOT NULL,created_at INTEGER NOT NULL)"""


def init(path):
    with closing(connect(path)) as db, db:
        db.execute(TABLE)
        db.execute("CREATE INDEX IF NOT EXISTS interjection_runs ON run_interjections(run_id,id)")


def for_run(path, ident):
    with closing(connect(path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='run_interjections'").fetchone():
            return []
        rows = db.execute("SELECT body,created_at FROM run_interjections WHERE run_id=? ORDER BY id DESC LIMIT 5",(ident,))
        return [dict(row) for row in rows][::-1]


def add(path, ident, body):
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        record(db, path, ident, body, time.time())


def record(db, path, ident, body, now):
    """Apply steering inside the caller's transaction."""
    if not isinstance(ident,str) or not re.fullmatch(r"[0-9a-f]{32}",ident):
        raise ValueError("Choose a valid run.")
    if not isinstance(body,str) or not 3<=len(body.strip())<=700:
        raise ValueError("Enter a direction of 3–700 characters.")
    row = db.execute("SELECT status FROM runs WHERE id=?", (ident,)).fetchone()
    if not row or row["status"] not in ("running","queued") or ident in editorial._held_ids(path,db):
        raise ValueError("This run is no longer open to steering.")
    db.execute("INSERT INTO run_interjections(run_id,body,created_at) VALUES(?,?,?)", (ident,body.strip(),int(now)))
    db.execute("INSERT INTO events(run_id,message,created_at) VALUES(?,?,?)", (ident,"Operator added direction for the next stage.",now))
