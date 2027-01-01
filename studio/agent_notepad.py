"""The actor's optional editable notepad is an ordinary personal memory."""
import json

from . import agent_memory, agent_recall
from .agent_store import digest, encode, text

ID = "working-notepad"
NAME = "write_notepad"
MAX_BYTES = 12000
_UNSET = object()
INITIAL = digest([0, None])
GUIDE = (
    "Private note (12,000 UTF-8 bytes) for plans or preferences. If offered, read via "
    "local_recall(query='',cursor='',open=['working-notepad']) and follow its cursor. "
    "Replace in full or clear with ''."
)


def contract(db, actor):
    if (db.execute("SELECT actor FROM person").fetchone()[0] != actor
            or not agent_memory.settings(db)):
        return ()
    from .agent_decisions import native_function
    return (native_function(NAME, GUIDE, {"text": dict(type="string")}),)


def _body(db,actor,value):
    if not contract(db, actor):
        raise ValueError("The private notepad is unavailable.")
    if type(value) is not dict or set(value) != {"text"}:
        raise ValueError("Choose the whole working note or an empty string.")
    body=text(value["text"],MAX_BYTES,empty=True)
    if not agent_recall._safe(ID,body):
        raise ValueError("Keep credentials out of the working note.")
    return body


class Changed(ValueError):
    """The working note changed after this edit began."""


def write(db, actor, value, *, now, expected=_UNSET):
    """Replace or clear exactly the private pad under its current local scope."""
    body=_body(db,actor,value)
    old = db.execute("SELECT text,provenance FROM memories WHERE id=?", (ID,)).fetchone()
    # The pad is an ordinary personal note, never an operator-supplied goal
    # input or a shared or active explicitly selected source. A reflection
    # using its old body keeps its original source pin, not the rewritten text.
    if (old and old["provenance"] != "personal"
            or db.execute("SELECT 1 FROM selected WHERE kind='memory' AND ref=? LIMIT 1", (ID,)).fetchone()
            or db.execute("""SELECT 1 FROM goals g WHERE g.state NOT IN ('completed','failed')
                AND EXISTS(SELECT 1 FROM json_each(g.memories) WHERE value=?) LIMIT 1""", (ID,)).fetchone()):
        raise ValueError("The working note is an explicitly bound source.")
    if expected is not _UNSET and expected != _stamp(db,old):
        raise Changed("The working note changed. Read it again before editing.")
    if old and old["text"] == body:
        return {"id": ID, "updated": False}
    if body.strip():
        db.execute("""INSERT INTO memories(id,text,provenance,created) VALUES(?,?,'personal',?)
            ON CONFLICT(id) DO UPDATE SET text=excluded.text,created=excluded.created""", (ID, body, now))
    elif old:
        mind = agent_memory.settings(db)
        core = json.loads(mind["core"])
        if ID in core:
            # Clearing the actor's own scratch note retires only that
            # mutable core entry, not the approval of unrelated sources.
            db.execute("UPDATE agent_mind SET core=?", (encode([k for k in core if k != ID]),))
        db.execute("DELETE FROM memories WHERE id=?", (ID,))
    else:
        return {"id": ID, "updated": False}
    # A later clear or exact restoration is still a new edit. Keep the
    # counter beside the pad, without invalidating unrelated private work.
    db.execute("UPDATE agent_mind SET note_revision=note_revision+1")
    return {"id": ID, "updated": True}


def _stamp(db,row):
    return digest([agent_memory.note_revision(db),list(row) if row else None])


def empty_stamp(db):
    """Permit creation only if the note is still empty and has not changed."""
    return _stamp(db,None)


def stamp(db,*,empty_only=False):
    row=db.execute("SELECT text,provenance FROM memories WHERE id=?",(ID,)).fetchone()
    if not (empty_only and row):
        return _stamp(db,row)


def stage_edit(db,actor,request,call,*,at,before):
    """Keep the actual chosen edit private until the original step commits."""
    _body(db,actor,call["arguments"])
    row=db.execute("SELECT proposed FROM agent_model_runs WHERE actor=? AND request_id=? AND state='completed'",
                   (actor,request)).fetchone()
    if not row:
        raise ValueError("Check the original native local edit.")
    proposal=json.loads(row["proposed"] or "{}")
    proposal["own_pending_effect"]=dict(call=call["id"],name=NAME,arguments=call["arguments"],before=before,at=at)
    db.execute("UPDATE agent_model_runs SET proposed=? WHERE actor=? AND request_id=?",
               (encode(proposal),actor,request))


def settle_edit(db,actor,request):
    """Called in the existing work checkpoint writer after original source checks."""
    from . import agent_local, agent_local_effects
    import sqlite3
    row=db.execute("SELECT proposed FROM agent_model_runs WHERE actor=? AND request_id=? AND state='completed'",
                   (actor,request)).fetchone()
    proposal=json.loads(row["proposed"] or "{}") if row else {}
    if not isinstance(proposal,dict):
        return
    chosen=proposal.pop("own_pending_effect",None)
    if not chosen:
        return
    # A checkpoint can resume after intervening edits and a clock tick.
    at=agent_local.now()
    # No active edit remains in the historical receipt, regardless of outcome.
    db.execute("UPDATE agent_model_runs SET proposed=? WHERE actor=? AND request_id=?",
               (encode(proposal) if proposal else None,actor,request))
    db.execute("SAVEPOINT settle_notepad")
    try:
        if chosen["name"]!=NAME:
            raise ValueError("The working note changed.")
        result=write(db,actor,chosen["arguments"],now=at,expected=chosen["before"])
        agent_local_effects.record(db,actor,request,chosen["call"],NAME,result,at=at,source="work",origins={},deferred=True)
    except (ValueError,TypeError,KeyError,sqlite3.IntegrityError):
        db.execute("ROLLBACK TO settle_notepad")
        agent_local_effects.settle_position(db,proposal,chosen["call"],at)
        db.execute("UPDATE agent_model_runs SET proposed=? WHERE actor=? AND request_id=?",
                   (encode(proposal) if proposal else None,actor,request))
    finally:
        db.execute("RELEASE settle_notepad")
