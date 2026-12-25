"""Owner-reviewed, reversible removal of internal status polls from the last run.

Move messages out of the active chat index, preserving original events, accounting,
membership boundaries and receipts. Restoring history never queues another turn.
"""
from hashlib import sha256
import json

from . import org_chat, org_inboxes, org_replies, org_store as store


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_chat_trash'").fetchone())


def rooms(db):
    return {r[0] for r in db.execute("SELECT id FROM org_closed_chats")} if installed(db) else set()


def exclude_closed(db, key):
    """Fence an exact selected room without loading every deleted room ID."""
    return (f" AND NOT EXISTS (SELECT 1 FROM org_closed_chats z WHERE z.id={key})"
            if installed(db) else "")


def _cut(db):
    control=store.settings(db)
    start=control["started_at"]
    marker=db.execute("""SELECT max(id) FROM org_events WHERE kind='control' AND member_id='owner'
        AND created_at=? AND title='Organization started'""",(start,)).fetchone()[0]
    return start,marker or 0


def _eligible(db,now,start,boundary):
    """Never include owner conversations, media, or a group with owner participation."""
    if not start:
        return
    groups={}
    for g in db.execute("""SELECT id,title,revision FROM org_chat_groups
            WHERE created_at>=? AND creator!='owner' ORDER BY id""",(start,)):
        groups["group:"+str(g["id"])]=g
    rows=list(db.execute("""SELECT l.thread,e.id,e.created_at,e.member_id,e.peer_id,e.kind,
               e.title,e.body,e.work_id,e.reply_to FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
          WHERE e.created_at>=? AND (l.thread LIKE 'group:%' OR l.thread LIKE 'pair:%')
          ORDER BY e.id""",(start,)))
    hidden=org_chat._held(db,now,[r["id"] for r in rows])
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_mail_support'").fetchone():
        hidden=set(hidden).union(r[0] for r in db.execute(
            "SELECT event_id FROM org_mail_support WHERE event_id>?",(boundary,)))
    items={}
    for r in rows:
        group=groups.get(r["thread"])
        if not group and r["kind"]!="handoff":
            continue
        key=r["thread"] if group else "message:"+str(r["id"])
        if (r["id"]<=boundary or r["member_id"]=="owner" or r["id"] in hidden or r["work_id"]
                or r["peer_id"]=="owner"):
            items[key]=None
            continue
        if key in items and items[key] is None:
            continue
        item=items.setdefault(key,dict(key=key,thread=r["thread"],title=r["title"],
                         revision=group["revision"] if group else None,posts=[]))
        item["posts"].append(dict(id=r["id"],actor=r["member_id"],body=r["body"]))
    linked={}
    for row in rows:
        if row["reply_to"] and row["thread"].startswith("pair:"):
            linked[row["id"]]=row["reply_to"]
    # A user can review a poll and its replies in separate batches.
    chosen=set(db.execute("""SELECT substr(thread,7),event_id FROM org_chat_log
           JOIN org_events ON org_events.id=event_id
           WHERE thread LIKE 'trash:pair:%' AND created_at>=? AND event_id>?""",(start,boundary)))
    chosen={tuple(row) for row in chosen}
    for item in items.values():
        if not item:
            continue
        first=item["posts"][0]
        if ((item["thread"],linked.get(first["id"])) not in chosen and
                not org_inboxes.survey(item["title"]+" "+first["body"])):
            continue
        chosen.add((item["thread"],first["id"]))
        yield item


def _cues(db, start, ids):
    """Find private survey cues from the same turns, including earlier batches."""
    turns={}
    # Only survey batches can supply earlier cues. Keep the same trash:
    # thread format for every batch, including across a deployment rollback.
    earlier = """UNION ALL SELECT m.value FROM org_chat_trash t,
                 json_each(t.originals,'$.messages') m
                 WHERE json_type(t.originals,'$.archives') IS NULL""" if installed(db) else ""
    for actor,at in db.execute(f"""SELECT member_id,created_at FROM org_events
            WHERE created_at>=? AND id IN (SELECT value FROM json_each(?) {earlier})""",
            (start,store.compact(ids))):
        turns.setdefault(actor,set()).add(at)
    state={"agenda":[],"notes":[],"minds":[],"progress":[],"outlooks":[]}
    for actor,times in turns.items():
        # Legacy reminders have no created_at. The worker stores a whole-minute
        # delay, relative to the turn that wrote it. Show each match for review.
        for row in db.execute("SELECT * FROM org_agenda WHERE member_id=?",(actor,)):
            if org_inboxes.survey(row["title"]) and any(
                    row["due_at"]>at and (row["due_at"]-at)%60==0 for at in times):
                state["agenda"].append(dict(row))
        who=store.member(db,actor,active=False)
        outlook=db.execute("""SELECT created_at FROM org_outlooks WHERE member_id=? AND body=?
                                 ORDER BY id DESC LIMIT 1""",(actor,who["outlook"])).fetchone()
        for field,at in (("focus",who["last_at"]),("outlook",outlook and outlook[0])):
            if at in times and org_inboxes.survey(who[field]):
                state["minds"].append([actor,field,who[field]])
        stamps=store.compact(sorted(times))
        for key,sql in (("notes","""SELECT n.id,n.body FROM org_notes n JOIN org_authors a ON n.id=a.note_id
              WHERE a.author=? AND n.shared=0 AND n.kind!='core'
                AND n.withdrawn_at IS NULL AND n.superseded_by IS NULL
                AND n.source IN ('Personal reflection','Team review')
                AND NOT EXISTS(SELECT 1 FROM org_authors o WHERE o.note_id=n.id AND o.author='owner')
                AND n.created_at IN (SELECT value FROM json_each(?))"""),
              ("progress","""SELECT id,title||' '||body FROM org_events WHERE member_id=?
                AND kind IN ('progress','waiting','blocked') AND peer_id IS NULL AND work_id IS NULL
                AND created_at IN (SELECT value FROM json_each(?))"""),
              ("outlooks","""SELECT id,body FROM org_outlooks WHERE member_id=?
                AND created_at IN (SELECT value FROM json_each(?))""")):
            for ident,body in db.execute(sql,(actor,stamps)):
                if org_inboxes.survey(body):
                    state[key].append(ident)
    return state


def _preview(db,now):
    start,boundary=_cut(db)
    items=list(_eligible(db,now,start,boundary))
    cues=_cues(db,start,[post["id"] for item in items for post in item["posts"]]) if items else {}
    digest=sha256(store.compact([start,boundary,items,cues]).encode()).hexdigest()
    batches=[dict(r) for r in db.execute("""SELECT t.id,t.at,t.rooms,t.posts,coalesce(e.id,json_extract(t.originals,'$.archives[0]')) AS first_message,
            e.member_id AS sender,e.peer_id AS recipient FROM org_chat_trash t
            LEFT JOIN org_events e ON e.id=json_extract(t.originals,'$.messages[0]')
            ORDER BY t.at DESC,e.id DESC""")] if installed(db) else []
    return dict(start=start,digest=digest,items=items,deleted=batches,
                reminders=[r["title"] for r in cues.get("agenda",())]),cues


def preview(db,now,*,page=1):
    from . import org_empty_archives, org_groups
    current=org_groups.groups(db,now)
    info=dict(_preview(db,now)[0], quiet=org_groups.quiet(db,now,current=current))
    archives=org_empty_archives.candidates(db,current)
    if archives:
        info["empty_archives"]=org_empty_archives.preview(archives,_stopped(db,now),page)
    return info


def suppressed(db,key):
    if not installed(db):
        return []
    return [r[0] for r in db.execute("""SELECT j.value FROM org_chat_trash t,
                 json_each(t.originals,?) j""",("$."+key,))]


def _wakes(db,ids):
    events=store.compact(ids)
    wakes=set(db.execute("""SELECT peer_id,created_at FROM org_events
            WHERE id IN (SELECT value FROM json_each(?)) AND peer_id IS NOT NULL""",(events,)))
    if org_replies._installed(db):
        wakes.update(db.execute("""SELECT r.member,e.created_at FROM org_chat_routes r
            JOIN org_events e ON r.event=e.id WHERE r.event IN (SELECT value FROM json_each(?))""",(events,)))
        db.execute("""WITH dropped(id) AS (SELECT value FROM json_each(?))
            DELETE FROM org_chat_routes WHERE event IN dropped OR question IN dropped OR answer IN dropped""",
            (events,))
    return [list(row) for row in wakes]


def _rewind(db,now,start):
    """When the last request is removed, look back to the one that changed the due time."""
    from . import org_spoken
    wakes=db.execute("""SELECT DISTINCT json_extract(j.value,'$[0]') AS actor,w.advanced_at
              FROM org_chat_trash t, json_each(t.originals,'$.wakes') j
              JOIN org_brief_wakes w ON w.member_id=json_extract(j.value,'$[0]')
                   AND w.advanced_at=json_extract(j.value,'$[1]')
              WHERE w.advanced_at>=?""",(start,)).fetchall()
    pending=set(org_spoken.requested(db,now))
    pending.update(r["actor"] for r in org_replies.pending(db,now))
    for member,at in wakes:
        if (member in pending or org_inboxes.pending_invite(db,member,now)
                or db.execute("SELECT 1 FROM org_events WHERE peer_id=? AND unread",(member,)).fetchone()):
            continue
        db.execute("""UPDATE org_minds SET next_at=w.prior_due FROM org_brief_wakes w
                      WHERE id=? AND w.member_id=id AND next_at=w.advanced_at AND w.advanced_at=?""",(member,at))
        db.execute("DELETE FROM org_brief_wakes WHERE member_id=? AND advanced_at=?",(member,at))


def _stopped(db,now):
    return not store.settings(db)["enabled"] and not db.execute(
            "SELECT 1 FROM org_turns WHERE status IN ('preparing','working') AND deadline>?",(now,)).fetchone()


def move(db,now,data):
    if not _stopped(db,now):
        raise store.Conflict("Stop work and let current turns finish first.")
    if set(data)=={"restore"}:
        return _restore(db,data["restore"])
    if "archives" in data:
        from . import org_empty_archives
        return org_empty_archives.move(db,now,data)
    if (set(data)!={"digest","selected"} or not isinstance(data["selected"],list)
            or not data["selected"] or not all(isinstance(i,str) for i in data["selected"])):
        raise ValueError("Select the discussions to remove.")
    selected=set(data["selected"])
    batch=sha256(store.compact([data["digest"],sorted(selected)]).encode()).hexdigest()
    if installed(db) and db.execute("SELECT 1 FROM org_chat_trash WHERE id=?",(batch,)).fetchone():
        return {"deleted":batch}
    current,cues=_preview(db,now)
    items=[i for i in current["items"] if i["key"] in selected]
    if current["digest"]!=data["digest"] or len(items)!=len(selected):
        raise store.Conflict("Conversations changed. Review the current list before deleting.")
    groups=[int(i["thread"].split(":")[1]) for i in items if i["revision"]]
    ids=[p["id"] for i in items for p in i["posts"]]
    state=cues if len(items)==len(current["items"]) else {}
    for reminder in state.get("agenda",()):
        db.execute("DELETE FROM org_agenda WHERE id=?",(reminder["id"],))
    for actor,field,_ in state.get("minds",()):
        db.execute(f"UPDATE org_minds SET {field}='' WHERE id=?",(actor,))
    for ident in state.get("notes",()):
        db.execute("UPDATE org_notes SET withdrawn_at=? WHERE id=?",(now,ident))
    state["wakes"]=_wakes(db,ids)
    _trash(db,now,batch,groups,ids,state)
    _rewind(db,now,current["start"])
    return {"deleted":batch}


def _trash(db,now,batch,groups,ids,state):
    from . import org_people
    db.execute("""CREATE TABLE IF NOT EXISTS org_chat_trash(id TEXT PRIMARY KEY,at INTEGER NOT NULL,
                rooms INTEGER NOT NULL,posts INTEGER NOT NULL,originals TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_closed_chats(id INTEGER PRIMARY KEY REFERENCES org_chat_groups(id),
                batch TEXT NOT NULL REFERENCES org_chat_trash(id))""")
    state["messages"]=ids
    state["members"]=[list(row) for row in db.execute("""SELECT group_id,member_id,joined_after,seen
        FROM org_chat_members WHERE group_id IN (SELECT value FROM json_each(?))""",(store.compact(groups),))]
    db.execute("INSERT INTO org_chat_trash VALUES(?,?,?,?,?)",(batch,now,len(groups),len(ids),store.compact(state)))
    for group in groups:
        org_people.retire(db, group)
        db.execute("INSERT INTO org_closed_chats VALUES(?,?)",(group,batch))
        db.execute("DELETE FROM org_chat_members WHERE group_id=?",(group,))
        db.execute("UPDATE org_chat_groups SET revision=revision+1 WHERE id=?",(group,))
    db.executemany("UPDATE org_chat_log SET thread='trash:'||thread WHERE event_id=?",((k,) for k in ids))
    db.executemany("UPDATE org_events SET unread=0 WHERE id=?",((k,) for k in ids))
    db.executemany("DELETE FROM org_delivery WHERE event_id=?",((k,) for k in ids))


def _restore(db,key):
    if not installed(db) or not isinstance(key,str):
        raise ValueError("Choose a deleted conversation batch.")
    row=db.execute("SELECT * FROM org_chat_trash WHERE id=?",(key,)).fetchone()
    if not row:
        raise store.Conflict("Refresh the deleted conversations.")
    state=json.loads(row["originals"])
    for key_id in state["messages"]:
        db.execute("""UPDATE org_chat_log SET thread=substr(thread,7)
                   WHERE event_id=? AND thread LIKE 'trash:%'""",(key_id,))
    for group,actor,joined,seen in state["members"]:
        db.execute("""INSERT INTO org_chat_members SELECT ?,?,?,max(?,coalesce(
             (SELECT max(event_id) FROM org_chat_log WHERE thread='group:'||?),0))
             WHERE EXISTS(SELECT 1 FROM org_members WHERE id=? AND active)""",(group,actor,joined,seen,group,actor))
    for item in state.get("agenda",()):
        db.execute("""INSERT OR IGNORE INTO org_agenda VALUES(:id,:member_id,:title,:due_at,:repeat_minutes)""",item)
    for actor,field,value in state.get("minds",()):
        if field in ("focus","outlook"):
            db.execute(f"UPDATE org_minds SET {field}=? WHERE id=? AND {field}=''",(value,actor))
    for ident in state.get("notes",()):
        db.execute("UPDATE org_notes SET withdrawn_at=NULL WHERE id=? AND withdrawn_at=?",(ident,row["at"]))
    db.execute("DELETE FROM org_closed_chats WHERE batch=?",(key,))
    db.execute("DELETE FROM org_chat_trash WHERE id=?",(key,))
    return {"restored":True}
