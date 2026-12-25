"""Retained historical recall tables and withdrawal trigger. Cognition is actor-local."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS org_recalled (
 member_id TEXT NOT NULL REFERENCES org_members(id), family TEXT NOT NULL, ref INTEGER NOT NULL,
 uses INTEGER NOT NULL, last_at INTEGER NOT NULL, last_turn INTEGER NOT NULL REFERENCES org_turns(id),
 PRIMARY KEY(member_id,family,ref)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS org_context (
 turn_id INTEGER PRIMARY KEY REFERENCES org_turns(id), peer TEXT, project INTEGER,
 reflection INTEGER REFERENCES org_notes(id)
);
CREATE INDEX IF NOT EXISTS org_context_notes ON org_context(reflection);
CREATE TABLE IF NOT EXISTS org_latest_recall (
 member_id TEXT NOT NULL REFERENCES org_members(id), position INTEGER NOT NULL,
 family TEXT NOT NULL, ref INTEGER NOT NULL, detail TEXT NOT NULL,
 excerpt TEXT NOT NULL, reason TEXT NOT NULL, PRIMARY KEY(member_id,position)
) WITHOUT ROWID;
CREATE TRIGGER IF NOT EXISTS org_recall_withdrawn AFTER UPDATE OF withdrawn_at,superseded_by ON org_notes
 BEGIN
   DELETE FROM org_latest_recall WHERE family='note' AND ref=NEW.id;
   DELETE FROM org_recalled WHERE family='note' AND ref=NEW.id;
 END;
"""
