"""Explicit message amendments. Conversation text never grants fact authority."""
from . import org_store as store


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_chat_corrections'").fetchone()


def add(db, now, actor, event, target):
    """Only an author can amend their earlier, available message in the same thread."""
    from . import org_chat, org_task_threads
    target=store.integer(target,1,event-1,"message")
    row=db.execute("""SELECT l.thread FROM org_events e JOIN org_chat_log l ON l.event_id=e.id
        JOIN org_chat_log n ON n.event_id=? AND n.thread=l.thread
        JOIN org_events v ON v.id=n.event_id AND v.member_id=e.member_id
        WHERE e.id=? AND e.member_id=? AND NOT l.inferred AND NOT n.inferred
          AND e.kind IN ('message','group','handoff','progress')
          AND v.kind IN ('message','group','handoff','progress')
          AND e.work_id IS NULL AND v.work_id IS NULL
          AND e.id NOT IN (SELECT id FROM org_simulated_events)
          AND v.id NOT IN (SELECT id FROM org_simulated_events)""",(event,target,actor)).fetchone()
    if not row or org_chat._held(db,now,[target]) or not org_task_threads._messages(db,now,actor,[target],history=True,wire=actor!="owner"):
        raise store.Conflict("Choose your own available message in this conversation.")
    if (db.execute("SELECT 1 FROM sqlite_master WHERE name='org_app_cards'").fetchone()
            and db.execute("SELECT 1 FROM org_app_cards WHERE event=?",(target,)).fetchone()):
        raise store.Conflict("Use the card action to update a structured record.")
    thread=row[0]
    if thread.startswith("group:"):
        # A correction cannot reveal a message from before any current listener joined.
        from . import org_agent_chat, org_replies
        room=int(thread[6:])
        after=db.execute("SELECT coalesce(max(joined_after),0) FROM org_chat_members WHERE group_id=?",(room,)).fetchone()[0]
        if org_agent_chat.native(db,room):
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_people_channels'").fetchone():
                after=max(after,db.execute("SELECT coalesce(max(joined_after),0) FROM org_people_channels WHERE group_id=?",(room,)).fetchone()[0])
        if not org_replies.visible_parent(db,now,room,target,after):
            raise store.Conflict("Choose a message visible to the whole current audience.")
    db.execute("""CREATE TABLE IF NOT EXISTS org_chat_corrections(
        event INTEGER PRIMARY KEY REFERENCES org_events(id),
        target INTEGER NOT NULL UNIQUE REFERENCES org_events(id))""")
    if db.execute("SELECT 1 FROM org_chat_corrections WHERE target=?",(target,)).fetchone():
        raise store.Conflict("Amend the latest message instead.")
    db.execute("INSERT INTO org_chat_corrections VALUES(?,?)",(event,target))


def amendment(db, event):
    return installed(db) and db.execute(
        "SELECT target FROM org_chat_corrections WHERE event=?",(event,)).fetchone()


def replaced(db, ids):
    if not ids or not installed(db):
        return set()
    return {r[0] for r in db.execute("""SELECT target FROM org_chat_corrections
        WHERE target IN (SELECT value FROM json_each(?))""",(store.compact(list(ids)),))}


def annotate(db, now, actor, items, *, task=False):
    """Only expose links between messages the current actor can read."""
    from . import org_task_threads
    if not items or not installed(db):
        return
    ids={i["id"]:i for i in items}
    rows=list(db.execute("""SELECT event,target FROM org_chat_corrections WHERE
        event IN (SELECT value FROM json_each(:ids)) OR target IN (SELECT value FROM json_each(:ids))""",
        dict(ids=store.compact(list(ids)))))
    other={i for pair in rows for i in pair}
    visible=org_task_threads._messages(db,now,actor,other,history=None if task else True,wire=not task and actor!="owner")
    for event,target in rows:
        # A retained original is not current authority even if the replacing
        # message later falls outside this particular reader's source ACL.
        # Never reveal the hidden replacement's identifier or body.
        if target in ids and target in visible and event not in visible:
            ids[target]["superseded"]=True
        if event not in visible or target not in visible:
            continue
        if event in ids:
            ids[event]["supersedes"]=target
        if target in ids:
            ids[target]["superseded_by"]=event
