"""Owner-reviewed empty archive cleanup and exact historical Trash restore.

Preserve original events, accounting, membership boundaries and receipts.
Restoring history never queues another turn.
"""
import json

from . import org_store as store


def installed(db):
    return bool(db.table_exists("org_chat_trash"))


def rooms(db):
    return {r[0] for r in db.execute("SELECT id FROM org_closed_chats")} if installed(db) else set()


def closed(db, room):
    """Check one exact room without materializing the Trash archive."""
    return bool(installed(db) and db.execute("SELECT 1 FROM org_closed_chats WHERE id=%s",(room,)).fetchone())


def exclude_closed(db, key):
    """Fence an exact selected room without loading every deleted room ID."""
    return (f" AND NOT EXISTS (SELECT 1 FROM org_closed_chats z WHERE z.id={key})"
            if installed(db) else "")


def _deleted(db):
    batches=[dict(r) for r in db.execute("""SELECT t.id,t.at,t.rooms,t.posts,coalesce(e.id,((t.originals::jsonb->'archives'->>0)::bigint)) AS first_message,
            e.member_id AS sender,e.peer_id AS recipient FROM org_chat_trash t
            LEFT JOIN org_events e ON e.id=((t.originals::jsonb->'messages'->>0)::bigint)
            ORDER BY t.at DESC,e.id DESC NULLS LAST""")] if installed(db) else []
    return batches


def preview(db,now,*,page=1):
    from . import org_empty_archives, org_groups
    current=org_groups.groups(db,now)
    info=dict(deleted=_deleted(db), quiet=org_groups.quiet(db,now,current=current))
    archives=org_empty_archives.candidates(db,current)
    if archives:
        info["empty_archives"]=org_empty_archives.preview(archives,_stopped(db,now),page)
    return info


def suppressed(db,key):
    if not installed(db):
        return []
    return [r[0] for r in db.execute("""SELECT j.value::bigint FROM org_chat_trash t,
                 jsonb_array_elements_text(t.originals::jsonb->%s) j""",(key,))]


def _stopped(db,now):
    return not store.settings(db)["enabled"] and not db.execute(
            "SELECT 1 FROM org_turns WHERE status IN ('preparing','working') AND deadline>%s",(now,)).fetchone()


def move(db,now,data):
    if not _stopped(db,now):
        raise store.Conflict("Stop work and let current turns finish first.")
    if set(data)=={"restore"}:
        return _restore(db,data["restore"])
    if "archives" in data:
        from . import org_empty_archives
        return org_empty_archives.move(db,now,data)
    raise ValueError("Choose archived groups or a saved Trash batch.")


def install(db):
    """Install current owner Trash receipt and closed room references."""
    db.execute("""CREATE TABLE IF NOT EXISTS org_chat_trash(id TEXT PRIMARY KEY,at BIGINT NOT NULL,
                rooms BIGINT NOT NULL,posts BIGINT NOT NULL,originals TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_closed_chats(id BIGINT PRIMARY KEY REFERENCES org_chat_groups(id),
                batch TEXT NOT NULL REFERENCES org_chat_trash(id))""")


def _trash(db,now,batch,groups,ids,state):
    from . import org_people
    state["messages"]=ids
    state["members"]=[list(row) for row in db.execute("""SELECT group_id,member_id,joined_after,seen
        FROM org_chat_members WHERE group_id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb)) ORDER BY ordinal""",(store.compact(groups),))]
    db.execute("INSERT INTO org_chat_trash VALUES(%s,%s,%s,%s,%s)",(batch,now,len(groups),len(ids),store.compact(state)))
    for group in groups:
        org_people.retire(db, group)
        db.execute("INSERT INTO org_closed_chats VALUES(%s,%s)",(group,batch))
        db.execute("DELETE FROM org_chat_members WHERE group_id=%s",(group,))
        db.execute("UPDATE org_chat_groups SET revision=revision+1 WHERE id=%s",(group,))
    db.executemany("UPDATE org_chat_log SET thread='trash:'||thread WHERE event_id=%s",((k,) for k in ids))
    db.executemany("UPDATE org_events SET unread=0 WHERE id=%s",((k,) for k in ids))
    db.executemany("DELETE FROM org_delivery WHERE event_id=%s",((k,) for k in ids))


def _restore(db,key):
    if not installed(db) or not isinstance(key,str):
        raise ValueError("Choose a deleted conversation batch.")
    row=db.execute("SELECT * FROM org_chat_trash WHERE id=%s",(key,)).fetchone()
    if not row:
        raise store.Conflict("Refresh the deleted conversations.")
    state=json.loads(row["originals"])
    for key_id in state["messages"]:
        db.execute("""UPDATE org_chat_log SET thread=substr(thread,7)
                   WHERE event_id=%s AND starts_with(thread,'trash:')""",(key_id,))
    for group,actor,joined,seen in state["members"]:
        db.execute("""INSERT INTO org_chat_members(group_id,member_id,joined_after,seen) SELECT %s,%s,%s,greatest(%s,coalesce(
             (SELECT max(event_id) FROM org_chat_log WHERE thread='group:'||%s),0))
             WHERE EXISTS(SELECT 1 FROM org_members WHERE id=%s AND active=1)""",(group,actor,joined,seen,group,actor))
    for item in state.get("agenda",()):
        db.execute("""INSERT INTO org_agenda VALUES(%(id)s,%(member_id)s,%(title)s,%(due_at)s,%(repeat_minutes)s) ON CONFLICT(id) DO NOTHING""",item)
    for actor,field,value in state.get("minds",()):
        if field in ("focus","outlook"):
            db.execute(f"UPDATE org_minds SET {field}=%s WHERE id=%s AND {field}=''",(value,actor))
    for ident in state.get("notes",()):
        db.execute("UPDATE org_notes SET withdrawn_at=NULL WHERE id=%s AND withdrawn_at=%s",(ident,row["at"]))
    db.execute("DELETE FROM org_closed_chats WHERE batch=%s",(key,))
    db.execute("DELETE FROM org_chat_trash WHERE id=%s",(key,))
    return {"restored":True}
