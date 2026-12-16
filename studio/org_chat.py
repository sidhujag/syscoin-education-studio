"""Owner-visible conversations. The event log is the single copy of each message."""

import re

from . import org_store as store


SCHEMA = """
CREATE TABLE IF NOT EXISTS org_chat_groups(
 id INTEGER PRIMARY KEY, title TEXT NOT NULL, creator TEXT NOT NULL,
 created_at INTEGER NOT NULL, revision INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS org_chat_members(
 group_id INTEGER NOT NULL REFERENCES org_chat_groups(id),
 member_id TEXT NOT NULL REFERENCES org_members(id),
 joined_after INTEGER NOT NULL, seen INTEGER NOT NULL,
 PRIMARY KEY(group_id,member_id)
);
CREATE INDEX IF NOT EXISTS org_my_groups ON org_chat_members(member_id,group_id);
CREATE TABLE IF NOT EXISTS org_chat_log(
 event_id INTEGER PRIMARY KEY REFERENCES org_events(id), thread TEXT NOT NULL,
 inferred INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS org_chat_history ON org_chat_log(thread,event_id DESC);
CREATE TABLE IF NOT EXISTS org_chat_answers(
 report INTEGER NOT NULL REFERENCES org_events(id), message INTEGER NOT NULL REFERENCES org_events(id),
 PRIMARY KEY(report,message)
);
CREATE TABLE IF NOT EXISTS org_chat_seen(thread TEXT PRIMARY KEY, through INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS org_chat_origin(first_new INTEGER PRIMARY KEY);
"""
PAGE = 40
ID = re.compile(r"[a-z0-9_-]{1,100}")


def pair(a, b):
    return "pair:" + ":".join(sorted((a, b)))


def record(db, key, sender, kind, peer):
    if sender == "owner" and peer and kind in ("message", "decision"):
        thread = "dm:" + peer
    elif kind == "owner" and sender not in ("owner", "studio"):
        thread = "dm:" + sender
    elif peer and sender not in ("owner", "studio") and kind in ("handoff", "recognize", "coach"):
        thread = pair(sender, peer)
    else:
        return
    db.execute("INSERT OR IGNORE INTO org_chat_log(event_id,thread) VALUES(?,?)", (key,thread))


def upgrade(db):
    """Keep legacy activity intact. Never present a time match as a confirmed reply."""
    if db.execute("SELECT 1 FROM org_chat_origin").fetchone():
        return
    db.execute("INSERT INTO org_chat_origin SELECT coalesce(max(id),0)+1 FROM org_events")
    for row in db.execute("""SELECT id,member_id,kind,peer_id FROM org_events
                WHERE kind IN ('message','decision','handoff','owner','recognize','coach')"""):
        record(db, *row)
    # Only include a report if the pre-chat question had been read, and the
    # first completed, non-Standup turn began after it. Old data has no reply IDs.
    db.execute("""INSERT OR IGNORE INTO org_chat_log(event_id,thread,inferred)
        SELECT r.id,'dm:'||m.peer_id,1 FROM org_events m
        JOIN org_turns t ON t.id=(
            SELECT a.id FROM org_turns a WHERE a.member_id=m.peer_id
            AND a.status='completed' AND a.finished_at>=m.created_at
            ORDER BY a.finished_at,a.id LIMIT 1)
        JOIN org_events r ON r.member_id=m.peer_id AND r.created_at=t.finished_at
        WHERE m.kind='message' AND m.member_id='owner' AND m.unread=0
          AND t.started_at>=m.created_at AND r.id>m.id AND r.kind IN ('progress','waiting','blocked')""")


def answer(db, actor, report, messages):
    """Bind a committed answer to the exact owner inputs present on this turn."""
    for msg in messages:
        if msg.get("held_event") or not msg.get("body"):
            continue
        if db.execute("""SELECT 1 FROM org_events WHERE id=? AND peer_id=? AND member_id='owner'
                         AND kind IN ('message','decision')""", (msg["id"],actor)).fetchone():
            db.execute("INSERT OR IGNORE INTO org_chat_log(event_id,thread) VALUES(?,?)",
                       (report,"dm:"+actor))
            db.execute("INSERT INTO org_chat_answers VALUES(?,?)", (report,msg["id"]))


def unseen(db):
    return db.execute("""SELECT count(*) FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
        LEFT JOIN org_chat_seen s ON s.thread=l.thread
        WHERE l.event_id>coalesce(s.through,0) AND e.member_id!='owner' AND l.thread NOT LIKE 'pair:%'""").fetchone()[0]


def seen(db, data):
    thread = store.clean(data["thread"],220,"conversation")
    key = store.integer(data["through"],1,2**63-1,"message")
    if not db.execute("SELECT 1 FROM org_chat_log WHERE thread=? AND event_id=?", (thread,key)).fetchone():
        raise store.Conflict("Reopen this conversation.")
    db.execute("""INSERT INTO org_chat_seen VALUES(?,?) ON CONFLICT(thread) DO UPDATE
                  SET through=max(through,excluded.through)""", (thread,key))
    return {"through":key}


def _held(db, now, ids):
    from . import org_lineage, org_coordination
    return org_lineage.Inputs().filter(db,now,"event",ids) if org_coordination.integrated(db) else set()


def index(db, now, *, kind="", page=1):
    """Include quiet and brand-new groups, regardless of other threads' activity."""
    if kind not in ("","dm","pair","group"):
        raise ValueError("Unknown conversation type.")
    per_page=128
    items = [dict(row) for row in db.execute("""WITH threads AS (
          SELECT l.thread,max(l.event_id) AS last,
            sum(l.event_id>coalesce(s.through,0) AND e.member_id!='owner') AS unread
          FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
          LEFT JOIN org_chat_seen s ON s.thread=l.thread GROUP BY l.thread)
        SELECT t.*,e.created_at,e.member_id,substr(e.body,1,140) AS preview
        FROM threads t JOIN org_events e ON e.id=t.last ORDER BY t.last DESC""")]
    groups = {"group:"+str(row["id"]):dict(row) for row in db.execute("SELECT * FROM org_chat_groups")}
    for item in items:
        if item["thread"] in groups:
            group=groups.pop(item["thread"])
            item.update(title=group["title"], revision=group["revision"])
    items.extend(dict(row,thread=key,last=0,unread=0,preview="") for key,row in groups.items())
    if kind:
        items=[i for i in items if i["thread"].startswith(kind+":")]
    items.sort(key=lambda i:(i["created_at"], i["last"]==0, i["last"] or i["id"]), reverse=True)
    start=(page-1)*per_page
    more=len(items)>start+per_page
    items=items[start:start+per_page]
    hidden=_held(db,now,[i["last"] for i in items if i["last"]])
    for item in items:
        if item["last"] in hidden:
            item["preview"]="Source on hold"
    retired = [dict(r) for r in db.execute("SELECT id,name FROM org_members WHERE active=0")]
    return {"items":items,"retired":retired,"more":more}


def _group(db, group_id):
    store.integer(group_id,1,2**63-1,"group")
    row = db.execute("SELECT * FROM org_chat_groups WHERE id=?", (group_id,)).fetchone()
    if not row:
        raise store.Conflict("This group does not exist.")
    return dict(row)


def reply_target(db, now, thread, data):
    if "reply_to" not in data:
        return None
    target = store.integer(data["reply_to"],1,2**63-1,"message")
    if (not db.execute("SELECT 1 FROM org_chat_log WHERE thread=? AND event_id=?",
                       (thread,target)).fetchone() or _held(db,now,[target])):
        raise store.Conflict("Reopen the conversation to choose an available message.")
    return target


def _quotes(db, now, thread, targets):
    """Resolve quotes from their source so a hold also removes any quoted text."""
    if not targets:
        return {}
    hidden = _held(db,now,targets)
    return {r["id"]:dict(r) for r in db.execute("""SELECT e.id,e.member_id,substr(e.body,1,260) AS body
           FROM org_events e JOIN org_chat_log l ON l.event_id=e.id
           WHERE l.thread=? AND e.id IN (SELECT value FROM json_each(?))""",
           (thread,store.compact(sorted(targets)))) if r["id"] not in hidden}


def history(db, now, thread, before=None):
    parts = thread.split(":")
    meta = {}
    if len(parts)==2 and parts[0]=="group" and re.fullmatch("[1-9][0-9]{0,17}",parts[1]):
        meta = _group(db,int(parts[1]))
        meta["members"] = [r[0] for r in db.execute("""SELECT c.member_id FROM org_chat_members c JOIN org_members m ON m.id=c.member_id
                                WHERE c.group_id=? AND m.active ORDER BY c.rowid""",(meta["id"],))]
    elif ((parts[0]=="dm" and len(parts)==2) or
          (parts[0]=="pair" and len(parts)==3 and parts[1]<parts[2])):
        for key in parts[1:]:
            if not ID.fullmatch(key):
                raise ValueError("Select a conversation.")
            store.member(db,key,active=False)
    else:
        raise ValueError("Select a conversation.")
    rows = db.execute("""SELECT e.id,e.member_id,e.kind,e.created_at,e.title,e.body,e.work_id,
          e.unread,e.reply_to,l.inferred, e.attention AND e.resolved_at IS NULL AS decision,
          e.id IN (SELECT id FROM org_simulated_events) AS simulated,
          (SELECT group_concat(message) FROM org_chat_answers WHERE report=e.id) AS answers
        FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
        LEFT JOIN org_members m ON m.id=e.member_id WHERE l.thread=? AND l.event_id<?
        ORDER BY l.event_id DESC LIMIT ?""", (thread,before or 2**63-1,PAGE+1))
    items = [dict(row) for row in rows]
    more = items.pop() if len(items)>PAGE else None
    held = _held(db,now,[i["id"] for i in items])
    for item in items:
        item["answers"] = [int(i) for i in item["answers"].split(",")] if item["answers"] else []
        if item["id"] in held:
            item.update(title="Source on hold",body="This message is awaiting source review.",work_id=None,held=True)
    targets = {i["id"]:i["reply_to"] or max(i["answers"],default=None) for i in items if not i.get("held")}
    quotes = _quotes(db,now,thread,{v for v in targets.values() if v})
    for item in items:
        if quote := quotes.get(targets.get(item["id"])):
            item["reply"] = quote
    return {"thread":thread,"group":meta,"items":items[::-1],"before":items[-1]["id"] if more else None}


def _expand(db, data, actor, allowed):
    members, teams = data.get("members",[]), data.get("teams",[])
    if not isinstance(members,list) or not isinstance(teams,list):
        raise ValueError("Choose members and teams.")
    people = set()
    for key in members+teams:
        if not isinstance(key,str) or not ID.fullmatch(key) or (allowed is not None and key not in allowed):
            raise ValueError("Choose current contacts for this chat.")
        person = store.member(db,key)
        people.add(key)
        if key in teams and person["rank"]=="staff":
            raise ValueError("Only managers have teams.")
    if teams:
        people.update(r[0] for r in db.execute("""WITH RECURSIVE team(id) AS (
             SELECT value FROM json_each(?) UNION SELECT m.id FROM org_members m
             JOIN team t ON m.parent_id=t.id WHERE m.active)
             SELECT id FROM team""", (store.compact(teams),)))
    if actor!="owner" and data.get("action")!="remove_group":
        people.add(actor)
    return people


def change(db, now, data, *, actor="owner", allowed=None):
    if actor!="owner" and store.member(db,actor)["rank"]=="staff":
        raise ValueError("Only managers may create groups or change membership.")
    ids = _expand(db,data,actor,allowed)
    if data.get("action")=="create_group":
        if len(ids)<2:
            raise ValueError("Choose at least two team members.")
        title = store.clean(data["title"],72,"group name")
        if db.execute("SELECT 1 FROM org_chat_groups WHERE creator=? AND title=? COLLATE NOCASE",
                      (actor,title)).fetchone():
            raise store.Conflict("You already have a group by that name.")
        key = db.execute("INSERT INTO org_chat_groups(title,creator,created_at) VALUES(?,?,?)",
                         (title,actor,now)).lastrowid
    else:
        group = _access(db,actor,data)
        key = group["id"]
        present = {r[0] for r in db.execute("SELECT member_id FROM org_chat_members WHERE group_id=?",(key,))}
        if data["action"]=="remove_group":
            ids.intersection_update(present)
            if not ids:
                raise ValueError("Select current members to remove.")
            if actor!="owner" and group["creator"] in ids and actor!=group["creator"]:
                raise ValueError("Ask the group creator or the owner to make this change.")
            db.executemany("DELETE FROM org_chat_members WHERE group_id=? AND member_id=?",
                           ((key,who) for who in ids))
            db.execute("UPDATE org_chat_groups SET revision=revision+1 WHERE id=?",(key,))
            return {"group_id":key,"removed":len(ids)}
        ids.difference_update(present)
        if not ids:
            raise ValueError("Choose someone new to add.")
        db.execute("UPDATE org_chat_groups SET revision=revision+1 WHERE id=?",(key,))
    boundary = db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
    db.executemany("INSERT INTO org_chat_members VALUES(?,?,?,?)",
                   ((key,who,boundary,boundary) for who in sorted(ids)))
    return {"group_id":key,"added":len(ids)}


def _access(db, actor, data):
    group = _group(db,data["group_id"])
    if actor!="owner":
        store.member(db,actor)
        if not db.execute("SELECT 1 FROM org_chat_members WHERE group_id=? AND member_id=?",
                          (group["id"],actor)).fetchone():
            raise ValueError("Only current members can write to this group.")
    if group["revision"]!=store.integer(data["revision"],1,2**63-1,"group version"):
        raise store.Conflict("Membership changed. Check the recipients and try again.")
    return group


def post(db, now, data, *, actor="owner"):
    group = _access(db,actor,data)
    if not db.execute("""SELECT 1 FROM org_chat_members c JOIN org_members m ON c.member_id=m.id
                          WHERE c.group_id=? AND m.active LIMIT 1""",(group["id"],)).fetchone():
        raise store.Conflict("Add a member before posting.")
    thread = "group:"+str(group["id"])
    body = store.clean(data["body"],1200,"message")
    if actor!="owner" and db.execute("""SELECT 1 FROM org_chat_log l JOIN org_events e ON l.event_id=e.id
              WHERE l.thread=? AND e.member_id=? AND e.body=? AND e.created_at>? LIMIT 1""",
              (thread,actor,body,now-3600)).fetchone():
        raise ValueError("This update was already posted to the group.")
    key = store.event(db,now,actor,"group",group["title"],body,
                      reply_to=reply_target(db,now,thread,data))
    db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(?,?)",(key,thread))
    # One message, read on each person's next turn. Only bring managers
    # forward for an owner question. A group post never buys a turn per seat.
    if actor=="owner":
        db.execute("""UPDATE org_minds SET next_at=min(next_at,?) WHERE id IN
                 (SELECT member_id FROM org_chat_members c JOIN org_members m ON m.id=c.member_id
                  WHERE c.group_id=? AND m.rank!='staff' AND m.active)""",(now,group["id"]))
    return {"event_id":key}



def _posts(db, thread, after, through, limit, actor, reader, joined_after, media=None):
    """Hide identities in private exercises, but distinguish one's own words from new questions."""
    from . import org_readers
    if not limit:
        return []
    order = "DESC" if through is not None else "ASC"
    rows = list(db.execute(f"""SELECT e.id,e.member_id AS sender,e.body,e.reply_to,
                 e.id IN (SELECT id FROM org_simulated_events) AS simulated
          FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
          LEFT JOIN org_members m ON m.id=e.member_id
          WHERE l.thread=? AND l.event_id>? AND l.event_id<=?
          ORDER BY l.event_id {order} LIMIT ?""",
          (thread,after,through if through is not None else 2**63-1,limit)))
    if media and through is None:
        rows = media(rows)
    result = []
    for row in rows:
        post = {"id":row["id"]}
        if reader:
            if org_readers._neutral(row["body"]):
                post.update(body=row["body"],own=row["sender"]==actor)
        else:
            post.update(sender=row["sender"],body=row["body"])
            if row["simulated"]:
                post["simulated"] = True
        # A new member can see the new post without gaining the earlier conversation.
        if (post.get("body") and row["reply_to"] and row["reply_to"]>joined_after):
            ref = db.execute("""SELECT e.member_id,e.body,e.id IN (SELECT id FROM org_simulated_events) AS simulated
                   FROM org_events e JOIN org_chat_log l ON l.event_id=e.id
                   LEFT JOIN org_members m ON m.id=e.member_id WHERE e.id=? AND l.thread=?""",
                   (row["reply_to"],thread)).fetchone()
            if ref and (not reader or org_readers._neutral(ref["body"])):
                post["reply"]={"id":row["reply_to"],"body":ref["body"][:260]}
                if not reader:
                    post["reply"]["sender"]=ref["member_id"]
                    if ref["simulated"]:
                        post["reply"]["simulated"]=True
        result.append(post)
    return result


def prepare(db, who, context, *, reader=False, media=None):
    """Only one's own threads follow a turn. Snapshot exactly which group posts were supplied."""
    actor = who["id"]
    peers = {m["id"] for m in context["contacts"]}
    incoming = {m["id"] for m in context["messages"]}
    relevant = [m["sender"] for m in context["messages"] if m.get("sender") in peers]
    if who["parent_id"] in peers:
        relevant.append(who["parent_id"])
    if not reader:
        history = []
        if any(m.get("sender")=="owner" and m.get("kind") in ("message","decision")
               for m in context["messages"]):
            rows = db.execute("""SELECT e.id,e.member_id AS sender,'owner' AS recipient,e.created_at,e.body
                   FROM org_chat_log l JOIN org_events e ON e.id=l.event_id WHERE l.thread=?
                   AND e.member_id=? ORDER BY l.event_id DESC LIMIT 3""",("dm:"+actor,actor))
            history.extend(dict(r) for r in rows)
        for peer in dict.fromkeys(relevant):
            rows = db.execute("""SELECT e.id,e.member_id AS sender,e.peer_id AS recipient,e.created_at,
                       e.body FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
                       WHERE l.thread=? AND e.unread=0 ORDER BY l.event_id DESC LIMIT 4""",(pair(actor,peer),))
            history.extend(dict(r) for r in rows if r["id"] not in incoming)
        if history:
            context["direct_history"] = sorted(history,key=lambda m:m["id"])[-10:]
    groups = db.execute("""SELECT g.id,g.title,g.revision,c.joined_after,c.seen,
               (SELECT min(l.event_id) FROM org_chat_log l WHERE l.thread='group:'||g.id
                       AND l.event_id>c.seen) AS pending
          FROM org_chat_members c JOIN org_chat_groups g ON c.group_id=g.id WHERE c.member_id=?
          ORDER BY pending IS NULL,pending,g.id DESC LIMIT 6""",(actor,))
    chats = []
    remaining = 8
    for g in groups:
        if not remaining:
            break
        thread = "group:"+str(g["id"])
        # Oldest new posts first. A busy group should not drop the middle of a discussion.
        posts = _posts(db,thread,g["seen"],None,min(6,remaining),actor,reader,g["joined_after"],media)
        remaining -= len(posts)
        earlier = _posts(db,thread,g["joined_after"],g["seen"],min(1,remaining),actor,reader,g["joined_after"])
        remaining -= len(earlier)
        group = {"id":g["id"],"revision":g["revision"],"earlier":earlier,"posts":posts}
        if not reader:
            group["title"] = g["title"]
        if not reader and who["rank"]!="staff":
            group["members"] = [row[0] for row in db.execute("""SELECT c.member_id FROM
                org_chat_members c JOIN org_members m ON m.id=c.member_id WHERE c.group_id=? AND m.active
                ORDER BY m.rank='staff',m.rowid LIMIT 101""",(g["id"],))]
            if len(group["members"])>100:
                group["members"]=group["members"][:100]
                group["additional_members"]=db.execute("""SELECT count(*)-100 FROM org_chat_members c
                    JOIN org_members m ON m.id=c.member_id WHERE c.group_id=? AND m.active""",(g["id"],)).fetchone()[0]
        chats.append(group)
    if chats:
        context["group_chats"] = chats


def current(db, context):
    # Never start a turn for a removed recipient or let a reply prepared for
    # an older group appear under a different membership.
    return all(db.execute("""SELECT 1 FROM org_chat_members c JOIN org_chat_groups g
                    ON g.id=c.group_id WHERE g.id=? AND c.member_id=? AND g.revision=?""",
                    (group["id"],context["you"]["id"],group["revision"])).fetchone()
               for group in context.get("group_chats",()))


def mark_received(db, actor, context):
    for group in context.get("group_chats",()):
        posts = group["posts"]
        if posts:
            db.execute("""UPDATE org_chat_members SET seen=max(seen,?) WHERE member_id=?
                          AND group_id=?""",(posts[-1]["id"],actor,group["id"]))


def dispatch(db, now, who, mail, context):
    """Posting follows membership. Creating a group or changing its roster requires a manager."""
    actor = who["id"]
    data = dict(mail)
    action = data["action"]
    if action!="group_message" and who["rank"]=="staff":
        raise ValueError("Only managers may create groups or change membership.")
    allowed = {m["id"] for m in context["contacts"] if m.get("relation")!="reply only"} | {actor}
    if action!="create_group":
        group = next((c for c in context.get("group_chats",()) if c["id"]==data["group_id"]),None)
        if not group:
            raise ValueError("Choose a group from this turn.")
        data["revision"] = group["revision"]
        if action=="remove_group":
            allowed.update(group.get("members",()))
    if action=="group_message":
        if "reply_to" in data and not any(p.get("body") and p["id"]==data["reply_to"]
                                         for p in group["posts"]+group.get("earlier",[])):
            raise ValueError("Reply to a visible message in this group.")
        post(db,now,data,actor=actor)
    else:
        receipt = change(db,now,data,actor=actor,allowed=allowed)
        if action=="create_group":
            post(db,now,dict(group_id=receipt["group_id"],revision=1,body=data["body"]),actor=actor)
