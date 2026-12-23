"""An identity persists across turns. Judgments and habits can change."""

from . import org_readers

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

INSTRUCTIONS = """Your interests and outlook can change. Ground them in your experience here.
When a conversation changes how you work or communicate, put that in your own words as a habit.
Keep the supporting incident in the reason for the change, outside the habit itself.
Let your outlook respond to new evidence. Revise enduring habits and interests when
a pattern of experience warrants it. Keep private incidents out of the traits others see.
Your own identity can persist as your duties change.
Use short text (≤600 characters) for outlook, empty if unchanged. For a lasting habit or interest,
use a nonempty trait (≤140 characters, or empty when dropping it) and a reason (1–240 characters).
Add with ID 0 or change or drop one of your own IDs. Keep up to eight active."""


def schema():
    from .org_brain import _choice, _object
    text = {"type":"string"}
    return {"anyOf":[text,_object(perspective=text,action=_choice("add","change","drop"),
                                 kind=_choice("habit","interest"),id={"type":"integer"},text=text,why=text)]}


def active(db, key):
    return [dict(row) for row in db.execute("""SELECT id,kind,text,why,at FROM org_traits
           WHERE member_id=? AND ended_by IS NULL ORDER BY id DESC""",(key,))]


def changes(db, key):
    rows = db.execute("""SELECT CASE WHEN a.id IS NULL THEN 'drop' WHEN b.id IS NULL THEN 'add'
                    ELSE 'change' END AS action, coalesce(a.kind,b.kind) AS kind,
                    coalesce(a.text,'') AS text, coalesce(b.text,'') AS previous,
                    coalesce(a.why,b.ending_reason) AS why, coalesce(a.at,b.ended_at) AS at
              FROM org_turns t LEFT JOIN org_traits a ON a.id=t.id
              LEFT JOIN org_traits b ON b.ended_by=t.id AND b.member_id=t.member_id
              WHERE t.member_id=? AND (a.id IS NOT NULL OR b.id IS NOT NULL)
              ORDER BY t.id DESC LIMIT 8""",(key,))
    return [dict(row) for row in rows]


def apply(db, who, turn, now, value, *, reader=False):
    from .org_store import clean
    key = who["id"]
    change = value if isinstance(value,dict) else None
    perspective = clean(change["perspective"] if change else value,800,"outlook",optional=True)
    if reader and not org_readers._neutral(perspective):
        perspective = ""
    if perspective and perspective != who["outlook"]:
        db.execute("INSERT INTO org_outlooks(id,member_id,body,created_at) VALUES(?,?,?,?)",
                   (turn,key,perspective,now))
    if change:
        _revise(db,key,turn,now,change,reader)
    return perspective or who["outlook"]


def _revise(db, key, turn, now, change, reader):
    from .org_store import clean
    action, kind, ident = change["action"], change["kind"], change["id"]
    reason = clean(change["why"],280,"reason for change")
    text = clean(change["text"],160,"trait",optional=action=="drop")
    if reader and not (org_readers._neutral(reason) and (action=="drop" or org_readers._neutral(text))):
        return
    current = {row["id"]:row for row in active(db,key)}
    if action=="add":
        if ident or len(current)>=8:
            return
    elif ident not in current or current[ident]["kind"] != kind:
        return
    if action!="drop":
        if any(" ".join(p["text"].split()).casefold()==" ".join(text.split()).casefold()
               for p in current.values()):
            return
        db.execute("""INSERT INTO org_traits(id,member_id,kind,text,why,at)
                      VALUES(?,?,?,?,?,?)""",(turn,key,kind,text,reason,now))
    if action!="add":
        db.execute("""UPDATE org_traits SET ended_by=?,ended_at=?,ending_reason=?
                      WHERE id=? AND member_id=? AND ended_by IS NULL""",(turn,now,reason,ident,key))
