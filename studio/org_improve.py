"""Historical Studio improvement receipts and anonymous voice outcomes."""

from . import org_voice_outcomes as voice

SCHEMA = voice.SCHEMA + """
CREATE INDEX IF NOT EXISTS org_improve_failures ON org_turns(finished_at)
 WHERE status='failed' AND charged=1;
CREATE TABLE IF NOT EXISTS org_improve_grant(
 id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, enabled INTEGER NOT NULL,
 registration TEXT NOT NULL, base TEXT NOT NULL, submit_pr INTEGER NOT NULL, updated_at INTEGER NOT NULL,
 continuous INTEGER NOT NULL DEFAULT 0, reconsider INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS org_improve_jobs(
 job_id INTEGER PRIMARY KEY REFERENCES org_coding(id),
 case_id INTEGER UNIQUE NOT NULL REFERENCES org_cases(id),
 grant_revision INTEGER NOT NULL, issue TEXT NOT NULL UNIQUE, created_at INTEGER NOT NULL,
 signal TEXT NOT NULL DEFAULT ''
);
"""
def upgrade(db):
    for table, name, decl in (("org_improve_grant", "continuous", "INTEGER NOT NULL DEFAULT 0"),
                              ("org_improve_grant", "reconsider", "INTEGER NOT NULL DEFAULT 0"),
                              ("org_improve_jobs", "signal", "TEXT NOT NULL DEFAULT ''")):
        if name not in {row[1] for row in db.execute(f"PRAGMA table_info({table})")}:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def voice_outcome(db, now, outcome, seconds=None, *, feedback=""):
    """Record one terminal input, including any tentative feedback, without storing its content."""
    voice.record(db, now, outcome, seconds, feedback=feedback)


def voice_signals(db, now):
    """Anonymous counts only. Safe to call before a Studio checkout is registered."""
    return voice.summarize(db, now)[0]


def closed(db, case):
    """Preserve the recorded archival decision, not retired hosted actions."""
    return bool(db.execute("""SELECT 1 FROM org_cases c JOIN org_case_history h
        ON h.case_id=c.id AND h.revision=c.revision
        WHERE c.id=? AND h.operation='close_improvement'""", (case,)).fetchone())
