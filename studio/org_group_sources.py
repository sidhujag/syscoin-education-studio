"""A group keeps its opening title across membership changes and history pages."""
from . import org_review_links as review, org_store as store


def bind(db,context,post,mail):
    event=post["event_id"]
    # A proposed title is either a new room name or a subject on one
    # coalesced post. Never attach its origin to every post in that room.
    title=mail.get("title")
    heading=review.dependencies(db,context,dict(title=title),prior=True) if title else set()
    body=review.dependencies(db,context,dict(mail,title=""),reply=mail.get("reply_to"),prior=True)
    review.bind(db,event,body|heading)
    if heading and (room:=post.get("created_room")):
        db.execute("""CREATE TABLE IF NOT EXISTS org_group_titles(
            room INTEGER REFERENCES org_chat_groups(id),event INTEGER NOT NULL,job INTEGER NOT NULL,
            PRIMARY KEY(room,job), FOREIGN KEY(event,job) REFERENCES org_review_events(event,job)
            ) WITHOUT ROWID""")
        db.execute("""INSERT INTO org_group_titles SELECT ?,event,job FROM org_review_events
            WHERE event=? AND job IN (SELECT value FROM json_each(?))""",
            (room,event,store.compact(sorted(heading))))


def _link_query(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_group_titles'").fetchone():
        return ""
    return f"""SELECT t.room,t.job,g.title,{review.source_missing(db)}
        FROM org_group_titles t JOIN org_review_events l USING(event,job)
        JOIN org_chat_groups g ON g.id=t.room
        WHERE t.room IN (SELECT value FROM json_each(?))"""


def _links(db,ids,*,query=None):
    if not ids:
        return
    if query is None:
        query = _link_query(db)
    if query:
        yield from db.execute(query,(store.compact(sorted(ids)),))


def mask(db,rooms,*,query=None):
    """Hide only a stale heading. Track links to the actual text shown on this turn."""
    shown=set()
    for room,job,title,held in _links(db,rooms,query=query):
        if held:
            rooms[room]["title"]=f"Group #{room} · source on hold"
        else:
            shown.add((room,job,title))
    return {(room,job,title) for room,job,title in shown if rooms[room]["title"]==title}


def current(db,watch):
    if not watch:
        return True
    ids={room for room,_,_ in watch}
    return watch=={(room,job,title) for room,job,title,held in _links(db,ids) if not held}


def relayed(db,context):
    rooms={g["id"]:g["title"] for g in context.get("group_chats",()) if g.get("title")}
    for room,job,title,held in _links(db,rooms):
        if not held and rooms[room]==title:
            yield job,rooms[room]
