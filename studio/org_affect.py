"""A member's transient mood and chosen delivery, distinct from lasting beliefs.

Only categorical delivery cues persist. There is no transcript or private rationale
in this table and no attempt to infer a person's emotional state from their voice.
"""

from .client_dialogue import FEELINGS, MOOD_UPDATES, recent_mood


WORK = """
For focus, give a short next step. If a remembered idea shaped the step, use
the object with step and inspired_by set to the note ID you actually used.
Use 0 for no link. Leave feeling empty to let your mood fade naturally.
Update it when it changes, or use neutral to clear it. Keep personal
interpretations separate from the general lesson you choose to share."""


def focus_schema():
    from .org_brain import _choice, _object
    text = {"type":"string"}
    return {"anyOf":[text,_object(step=text,inspired_by={"type":"integer"},feeling=_choice(*MOOD_UPDATES))]}


def save(db, actor, turn, now, feeling):
    if feeling not in FEELINGS:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_delivery_style(
        turn_id INTEGER PRIMARY KEY REFERENCES org_turns(id),
        member_id TEXT NOT NULL REFERENCES org_members(id), at INTEGER NOT NULL,
        feeling TEXT NOT NULL, through_note INTEGER)""")
    if not any(col[1]=="through_note" for col in db.execute("PRAGMA table_info(org_delivery_style)")):
        db.execute("ALTER TABLE org_delivery_style ADD COLUMN through_note INTEGER")
    db.execute("""CREATE INDEX IF NOT EXISTS org_delivery_member
                  ON org_delivery_style(member_id,turn_id DESC)""")
    # A turn and a voice note may commit in the same second. Remember
    # the last note that existed when this decision was first recorded.
    db.execute("""INSERT OR IGNORE INTO org_delivery_style(turn_id,member_id,at,feeling,through_note)
                  SELECT id,member_id,?,?,coalesce((SELECT max(id) FROM org_notes),0)
                  FROM org_turns WHERE id=? AND member_id=?""",
               (now,feeling,turn,actor))


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_delivery_style'").fetchone()


def attach(db, actor, now, context):
    from . import org_spoken
    row = None
    if _installed(db):
        row = db.execute("""SELECT * FROM org_delivery_style
            WHERE member_id=? AND at<=? AND at>? ORDER BY turn_id DESC LIMIT 1""",
            (actor,now,now-4*3600)).fetchone()
    if org_spoken.installed(db):
        recent=db.execute("""SELECT n.id,n.created_at AS at,json_extract(t.result,'$.feeling') AS feeling
            FROM org_voice_tools t JOIN org_notes n ON n.id=json_extract(t.result,'$.note')
            WHERE n.member_id=? AND n.created_at<=? AND n.created_at>? AND n.withdrawn_at IS NULL
            AND n.superseded_by IS NULL AND coalesce(json_extract(t.result,'$.work'),0)=0
            AND json_extract(t.result,'$.feeling')<>'' ORDER BY n.id DESC LIMIT 1""",
            (actor,now,now-4*3600)).fetchone()
        if recent and (not row or row["at"]<recent["at"]):
            row=recent
        elif recent and row["at"]==recent["at"]:
            through=dict(row).get("through_note")
            if through is None and row["feeling"]!=recent["feeling"]:
                return  # The older format cannot establish the order.
            if through is not None and recent["id"]>through:
                row=recent
    if row and (mood := recent_mood(row["feeling"], now-row["at"])):
        context["recent_mood"] = mood
