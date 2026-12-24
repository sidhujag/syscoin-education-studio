"""Read retained historical hosted-member context and quarantine stale stores."""
from . import org_affect, org_lineage, org_personality, org_perspective, org_store as store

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
