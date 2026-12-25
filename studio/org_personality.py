"""Retained historical trait schema and withdrawal trigger. Personality is actor-owned."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS org_traits (
 id INTEGER PRIMARY KEY REFERENCES org_turns(id),
 member_id TEXT NOT NULL REFERENCES org_members(id),
 kind TEXT NOT NULL CHECK(kind IN ('habit','interest')), text TEXT NOT NULL,
 why TEXT NOT NULL, at INTEGER NOT NULL, ended_by INTEGER REFERENCES org_turns(id),
 ended_at INTEGER, ending_reason TEXT
);
CREATE INDEX IF NOT EXISTS org_my_traits ON org_traits(member_id,ended_by,id DESC);
CREATE TRIGGER IF NOT EXISTS org_end_trait AFTER UPDATE OF ended_by ON org_traits
 BEGIN DELETE FROM org_vectors WHERE family='trait' AND ref=NEW.id; END;
"""
