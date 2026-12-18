"""Non-destructive, opt-in copy of one member. No authority is exported."""
import json
from uuid import uuid4

from . import agent_store, org_perspective, org_pods, org_store
from .agent_connector import install, workspace_database
from .agent_store import encode, text


def _eligible(db, actor, notes):
    settings = org_pods.preferences(db, actor)
    if settings is None:
        raise ValueError("Choose one current member.")
    name = org_store.member(db, actor)["name"]
    prefs = dict(voice=settings.voice, recall=settings.recall)
    saved = []
    has_inputs = db.execute("SELECT 1 FROM sqlite_master WHERE name='org_note_inputs'").fetchone()
    has_projects = db.execute("SELECT 1 FROM sqlite_master WHERE name='org_brief_links'").fetchone()
    origin = "n.source IN ('Personal reflection', 'Personal note')"
    if org_perspective.installed(db):
        # A numbered reflection names its authoring turn. Verify the actual
        # perspective: an explicit citation can exist without a note input.
        origin += """ OR EXISTS (SELECT 1 FROM org_perspectives p
            JOIN org_turns t ON t.id=p.turn_id AND t.member_id=p.member_id
            WHERE p.note_id=n.id AND p.member_id=n.member_id AND p.evidence=''
            AND t.status='completed' AND n.source='Personal reflection · ' || t.id)"""
    for key in notes:
        if type(key) is not int or key <= 0:
            raise ValueError("Select exact personal note IDs.")
        row = db.execute(f"""SELECT n.title,n.body,n.created_at FROM org_notes n
            JOIN org_authors a ON n.id=a.note_id WHERE n.id=? AND n.member_id=? AND a.author=?
            AND n.group_id='' AND NOT n.shared AND n.kind='note'
            AND n.superseded_by IS NULL AND n.withdrawn_at IS NULL AND ({origin})""",
            (key, actor, actor)).fetchone()
        if (not row
                or has_inputs and db.execute("SELECT 1 FROM org_note_inputs WHERE result=?", (key,)).fetchone()
                or has_projects and db.execute("""SELECT 1 FROM org_brief_links
                    WHERE family='note' AND ref=?""", (key,)).fetchone()):
            raise ValueError("Only current, self-authored personal notes without linked work can move.")
        saved.append((uuid4().hex, text(row["title"] + "\n" + row["body"], 12000),
                      f"personal-note:{key}", int(row["created_at"])))
    return name, prefs, settings.revision, saved


def preview(workspace, actor, *, notes=()):
    """Read only. Never redisplay the body or contents of a team notebook."""
    with workspace_database(workspace) as db:
        name, prefs, revision, saved = _eligible(db, actor, dict.fromkeys(notes))
        return dict(actor=actor, name=name, preferences=prefs, revision=revision,
                    selected=[m[2] for m in saved])


def migrate(path, workspace, actor, notes):
    with workspace_database(workspace, write=True) as db:
        name, prefs, revision, saved = _eligible(db, actor, dict.fromkeys(notes))
        space = install(db)
    origin = dict(space=space, baseline=prefs, revision=revision)
    agent_store.create(path, name, actor, preferences=prefs, migration=origin, memories=saved)


def return_preferences(agent, workspace, *, rollback):
    """Return only voice and recall. The authoritative receipt survives lost acknowledgments."""
    with agent.store() as local:
        source = json.loads(local.execute("SELECT migration FROM device").fetchone()[0] or "null")
        if not source:
            raise ValueError("Only the original migration can return preferences.")
        desired = json.loads(local.execute("SELECT preferences FROM person").fetchone()[0])
    with workspace_database(workspace, write=True) as db:
        if (not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_portable_space'").fetchone()
                or db.execute("SELECT id FROM org_portable_space").fetchone()[0] != source["space"]):
            raise ValueError("Choose the original Studio workspace.")
        db.execute("""CREATE TABLE IF NOT EXISTS org_portable_returns(
            identity TEXT PRIMARY KEY, actor TEXT NOT NULL, desired TEXT NOT NULL,
            revision INTEGER NOT NULL, reverted INTEGER NOT NULL DEFAULT 0)""")
        row = db.execute("SELECT * FROM org_portable_returns WHERE identity=?", (agent.identity,)).fetchone()
        current = org_pods.preferences(db, agent.actor)
        if not current or row and row["actor"] != agent.actor:
            raise ValueError("The member is no longer current.")
        if row and (row["revision"] != current.revision or not rollback and
                    (row["reverted"] or json.loads(row["desired"]) != desired)):
            raise ValueError("A later preference change takes priority.")
        if rollback:
            if not row or row["reverted"]:
                return {"state": "unchanged" if not row else "reverted", "revision": current.revision}
            saved = org_pods.configure(db, agent.actor, revision=row["revision"], **source["baseline"])
            db.execute("UPDATE org_portable_returns SET reverted=1,revision=? WHERE identity=?",
                       (saved.revision, agent.identity))
            return {"state": "reverted", "revision": saved.revision}
        if not row:
            current = org_pods.configure(db, agent.actor, revision=source["revision"], **desired)
            db.execute("INSERT INTO org_portable_returns VALUES(?,?,?,?,0)",
                       (agent.identity, agent.actor, encode(desired), current.revision))
        return {"state": "returned", "revision": current.revision}
