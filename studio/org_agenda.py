"""Retained historical reminder rows for archive restore and lineage."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS org_agenda (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 member_id TEXT NOT NULL REFERENCES org_members(id),
 title TEXT NOT NULL, due_at INTEGER NOT NULL, repeat_minutes INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS org_agenda_due ON org_agenda(member_id,due_at,id);
"""
