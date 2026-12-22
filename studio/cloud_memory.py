"""One member across conversations, tasks and disposable workspaces.

Index only useful, member-owned workflow and preference notes. Keep the original
OpenAI history in its history store. The same search can retrieve the task result,
reflections and memory notes without downloading whole transcripts on every turn.
"""
from base64 import b64encode
from contextlib import contextmanager
from hashlib import sha256
import logging
import re

from . import org_affect, org_knowledge, org_lineage, org_personality, org_perspective, org_store as store

_PATH = re.compile(r"(workflows|preferences)/[a-zA-Z0-9][a-zA-Z0-9 _.-]{0,73}\.md")
_REMOTE = re.compile(r"[a-zA-Z0-9_-]{1,180}")
_LIMIT = 8


@contextmanager
def refresh(db):
    """A malformed note must never roll back a completion receipt."""
    db.execute("SAVEPOINT refresh_notes")
    try:
        yield
    except ValueError:
        db.execute("ROLLBACK TO refresh_notes")
        logging.getLogger(__name__).warning("Workflow notes did not match the current notebook.")
    finally:
        db.execute("RELEASE refresh_notes")


def identity(db, who, now, *, private=False, query="", managed=False, meeting=False):
    """One current perspective for the member, regardless of channel."""
    from . import org_directory
    fields = ("name","role","region","personality","interests")
    person = {k:who[k] for k in fields if who[k]}
    from . import org_readers
    if org_readers.reading(who):
        person["simulation"]="Simulated reader. Give independent reactions. Don't claim real-world use."
    org_directory.orient(db,who,person,private=private and not meeting)
    if managed:
        from . import cloud_context
        cloud_context.managed(person)
    if private and not meeting:
        person.update(org_directory.private(db,who,now,query))
    org_affect.attach(db,who["id"],now,person)
    person["traits"] = [row["text"] for row in org_personality.active(db,who["id"])]
    # Carry style and the temporary delivery cue into the room. Do not
    # preload the member's private observations or working notebook there.
    if meeting:
        return person
    inputs = org_lineage.Inputs()
    if step := inputs.focus(db,now,who):
        person["focus"] = step
    if who["outlook"]:
        latest=db.execute("SELECT max(id) FROM org_outlooks WHERE member_id=?",(who["id"],)).fetchone()
        if not inputs.filter(db,now,"outlook",latest):
            person["outlook"]=who["outlook"]
    ids = org_perspective.foreground(db,who["id"])
    held = inputs.filter(db,now,"note",ids)
    front = [dict(row) for row in db.execute("""SELECT id,title,body FROM org_notes WHERE
        member_id=? AND id IN (SELECT value FROM json_each(?)) AND superseded_by IS NULL
        AND withdrawn_at IS NULL ORDER BY id DESC""",(who["id"],store.compact(ids)))
        if row["id"] not in held]
    if front:
        person["priorities"] = front
    # Managed assignments already have their own history and memory tools.
    # A member can request the latest Studio preferences using search_studio.
    if not managed and known(db,who["id"]):
        rows = db.execute("""SELECT n.id,n.body FROM org_agent_notes a JOIN org_notes n ON a.note=n.id
            WHERE a.actor=? AND n.member_id=a.actor AND a.path LIKE 'preferences/%'
            AND n.withdrawn_at IS NULL AND n.superseded_by IS NULL ORDER BY n.id DESC LIMIT 4""",
            (who["id"],)).fetchall()
        held = inputs.filter(db,now,"note",[row["id"] for row in rows])
        preferences = [row["body"] for row in rows if row["id"] not in held and len(row["body"])<=650]
        if preferences:
            person["preferences"] = preferences
    return person


def known(db, actor):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_agent_notes'").fetchone():
        return {}
    return {r["path"]:(r["remote"],r["rev"]) for r in db.execute(
        "SELECT * FROM org_agent_notes WHERE actor=?",(actor,))}


def detach(db, actor):
    """Quarantine a store pair that may contain unaccepted writes.

    Keep already verified local lessons. The fresh store's first listing
    cannot be taken as a deletion of those earlier lessons.
    """
    db.execute("DELETE FROM org_member_stores WHERE actor=?",(actor,))
    if known(db,actor):
        db.execute("UPDATE org_agent_notes SET remote='' WHERE actor=?",(actor,))


def check_stores(db, actor, now):
    # History can retain a previous result even for a session which wrote no
    # workflow file. Leave that pair behind after a local withdrawal. Anchor
    # the fresh pair at its first job so an old edit can't detach it twice.
    if db.execute("""SELECT 1 FROM org_member_stores m JOIN org_sessions s
                ON s.actor=m.actor AND s.id>=m.first_job JOIN org_notes n ON n.id=s.note
                WHERE m.actor=? AND (n.withdrawn_at IS NOT NULL OR n.superseded_by IS NOT NULL)
                LIMIT 1""",(actor,)).fetchone():
        detach(db,actor)
        return
    if not known(db,actor):
        return
    rows=list(db.execute("""SELECT a.note,n.withdrawn_at,n.superseded_by FROM org_agent_notes a
        JOIN org_notes n ON n.id=a.note WHERE a.actor=? AND a.remote!=''""",(actor,)))
    if (any(r[1] is not None or r[2] for r in rows) or
            org_lineage.Inputs().filter(db,now,"note",[r[0] for r in rows])):
        detach(db,actor)


def fetch(notes, memory, previous):
    """Read the metadata index before comparing. An incomplete index proves no deletions."""
    from .cloud_agents import pages
    entries,complete=pages(notes,memory,timeout=3)
    seen,changed=set(),{}
    for item in entries:
        path = item.path
        if not _PATH.fullmatch(path) or not _REMOTE.fullmatch(item.id) or type(item.revision)!=int:
            continue
        seen.add(path)
        if previous.get(path)==(item.id,item.revision):
            continue
        if len(changed)>=_LIMIT:
            # A newer revision exists. Never reuse a stale cached version.
            if path in previous:
                seen.discard(path)
            continue
        note = notes.retrieve(item.id,store_id=memory,timeout=3)
        if (note.path,note.id,note.revision)!=(path,item.id,item.revision):
            seen.discard(path)
            continue
        try:
            content=store.clean(note.content,2400,"memory")
        except ValueError:
            seen.discard(path)
        else:
            changed[path] = (note.id,note.revision,content)
    return changed, seen if complete else None


def reconcile(db, who, now, batch, refs):
    """One atomic update with the verified result. Local withdrawal always wins."""
    actor = who["id"]
    db.execute("""CREATE TABLE IF NOT EXISTS org_agent_notes(
        actor TEXT REFERENCES org_members(id), path TEXT, remote TEXT, rev INTEGER,
        note INTEGER REFERENCES org_notes(id), PRIMARY KEY(actor,path)) WITHOUT ROWID""")
    updated, present = batch
    old = {r["path"]:r for r in db.execute("""SELECT a.*,n.withdrawn_at,n.superseded_by FROM
        org_agent_notes a JOIN org_notes n ON n.id=a.note WHERE actor=?""",(actor,))}
    changes, pending, created = {}, {}, []
    for path,prior in old.items():
        if (prior["remote"] and present is not None and path not in present and prior["withdrawn_at"] is None
                and not prior["superseded_by"]):
            org_knowledge.withdraw(db,prior["note"],now=now)
            # The remote removed this path. A future new file may reuse it.
            # Locally withdrawn notes never enter this branch.
            db.execute("DELETE FROM org_agent_notes WHERE actor=? AND path=?",(actor,path))
    for path,(remote,rev,body) in updated.items():
        prior = old.get(path)
        if prior and (prior["withdrawn_at"] is not None or prior["superseded_by"] or
                      prior["remote"]==remote and rev<=prior["rev"]):
            continue
        if prior and db.execute("SELECT withdrawn_at FROM org_notes WHERE id=?",
                                (prior["note"],)).fetchone()[0] is not None:
            # Deleting a source in this listing can also withdraw a derivative.
            continue
        label = path[:-3].replace("/", " · ").replace("_"," ")
        source = f"Agent memory · {sha256(remote.encode()).hexdigest()[:16]} · {rev}"
        if prior:
            changes[prior["note"]] = label,body,source
        pending[path] = remote,rev,label,body,source
    replaced = org_knowledge.supersede_batch(db,changes,now=now) if changes else {}
    for path,(remote,rev,label,body,source) in pending.items():
        if path in old:
            note = replaced[old[path]["note"]]
        else:
            note = store.remember(db,now,actor,"personal",who,"note",label,body,source)
        db.execute("INSERT OR REPLACE INTO org_agent_notes VALUES(?,?,?,?,?)",(actor,path,remote,rev,note))
        created.append(note)
    # A group of simultaneous edits must not form a cycle, or invalidate
    # itself by pointing at the very revisions the author just replaced.
    for note in created:
        org_knowledge.depends_on(db,note,[key for key in refs if key not in replaced])
    if len(replaced)>1 and db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='org_note_inputs'").fetchone():
        # A revised derivative still follows its source's new revision.
        for src,result in list(db.execute("""SELECT source,result FROM org_note_inputs
                WHERE source IN (SELECT value FROM json_each(?))""",(store.compact(list(replaced)),))):
            if result in replaced:
                org_knowledge.depends_on(db,replaced[result],[replaced[src]])
    return replaced


def sync(db, actor, now, batch, job, refs):
    """Link this task to its new workflow revision before filing the answer."""
    with refresh(db):
        replaced=reconcile(db,store.member(db,actor),now,batch,refs)
        if not replaced:
            return
        import json
        for call,raw in list(db.execute("""SELECT call_id,note_ids FROM org_session_lookups
                WHERE job=?""",(job,))):
            ids=[replaced.get(k,k) for k in json.loads(raw)]
            db.execute("UPDATE org_session_lookups SET note_ids=? WHERE job=? AND call_id=?",
                       (store.compact(ids),job,call))


def workspace(db, who, now):
    """The sandbox gets read material, never secrets, chat logs or another member's files."""
    if not known(db,who["id"]):
        return []
    rows = list(db.execute("""SELECT a.path,n.id,n.body FROM org_agent_notes a JOIN org_notes n ON n.id=a.note
        WHERE a.actor=? AND n.member_id=a.actor AND a.path LIKE 'workflows/%' AND n.superseded_by IS NULL
        AND n.withdrawn_at IS NULL ORDER BY n.id DESC LIMIT ?""",(who["id"],_LIMIT)))
    hidden = org_lineage.Inputs().filter(db,now,"note",[r["id"] for r in rows])
    return [(r["id"],dict(type="inline",path="/workspace/memories/"+r["path"],
            data=b64encode(r["body"].encode()).decode())) for r in rows
            if r["id"] not in hidden and _PATH.fullmatch(r["path"])]
