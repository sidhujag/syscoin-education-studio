"""Owner-supervised team rooms. Only an explicit ask creates billable work."""

from . import org_store as store


SCHEMA = """
CREATE TABLE IF NOT EXISTS org_huddles (
 id INTEGER PRIMARY KEY, opened_at INTEGER NOT NULL, closed_at INTEGER
);
CREATE UNIQUE INDEX IF NOT EXISTS org_one_huddle ON org_huddles((1)) WHERE closed_at IS NULL;
CREATE TABLE IF NOT EXISTS org_huddle_members (
 huddle_id INTEGER NOT NULL REFERENCES org_huddles(id), member_id TEXT NOT NULL REFERENCES org_members(id),
 mode TEXT NOT NULL CHECK(mode IN ('chat','voice')), joined_after INTEGER NOT NULL,
 PRIMARY KEY(huddle_id,member_id)
);
CREATE TABLE IF NOT EXISTS org_huddle_messages (
 id INTEGER PRIMARY KEY, huddle_id INTEGER NOT NULL REFERENCES org_huddles(id),
 member_id TEXT NOT NULL, at INTEGER NOT NULL, body TEXT,
 item_id INTEGER REFERENCES org_questions(id),
 CHECK((item_id IS NULL AND body IS NOT NULL AND member_id='owner')
    OR (item_id IS NOT NULL AND body IS NULL)),
 UNIQUE(item_id,member_id)
);
CREATE INDEX IF NOT EXISTS org_huddle_history ON org_huddle_messages(huddle_id,id);
CREATE TABLE IF NOT EXISTS org_huddle_questions (
 item_id INTEGER PRIMARY KEY REFERENCES org_questions(id),
 huddle_id INTEGER NOT NULL REFERENCES org_huddles(id),
 member_id TEXT NOT NULL REFERENCES org_members(id),
 post_id INTEGER NOT NULL REFERENCES org_huddle_messages(id),
 floor_id INTEGER CHECK(floor_id IS NULL OR floor_id=post_id),
 UNIQUE(post_id,member_id)
);
"""


def _current(db):
    row = db.execute("SELECT id FROM org_huddles WHERE closed_at IS NULL").fetchone()
    return row[0] if row else None


def _open(db, now):
    key = _current(db)
    if key is None:
        key = db.execute("INSERT INTO org_huddles(opened_at) VALUES(?)",(now,)).lastrowid
    return key


def require(db, value):
    key = store.integer(value, 1, 2**63-1, "room")
    if _current(db) != key:
        raise store.Conflict("This standup ended. Check the current room.")
    return key


def _seat(db, key, member):
    seat = db.execute("SELECT * FROM org_huddle_members WHERE huddle_id=? AND member_id=?",
                      (key,member)).fetchone()
    if not seat:
        raise store.Conflict("Invite this member to the current standup first.")
    return seat


def _latest(db, key):
    return db.execute("SELECT coalesce(max(id),0) FROM org_huddle_messages WHERE huddle_id=?", (key,)).fetchone()[0]


def _members(db, key):
    return [dict(r) for r in db.execute("""SELECT m.id,s.mode FROM org_huddle_members s
               JOIN org_members m ON s.member_id=m.id WHERE s.huddle_id=? AND m.active ORDER BY s.rowid""",(key,))]


def _join(db, key, members, mode):
    # Changing the output mode retains history. A new seat starts after the
    # latest message, even if the clock has not advanced since a prior visit.
    boundary = _latest(db,key)
    changed = db.executemany("""INSERT INTO org_huddle_members(huddle_id,member_id,mode,joined_after)
        VALUES(?,?,?,?) ON CONFLICT(huddle_id,member_id) DO UPDATE SET mode=excluded.mode
        WHERE mode!=excluded.mode""", ((key,actor,mode,boundary) for actor in members)).rowcount
    if changed:
        # Bind posts and questions to the entire audience the owner saw.
        db.execute("UPDATE org_control SET version=version+1")


def voice_invite(db, now, room, private, text):
    """Resolve and seat guests in the same owner transaction, without posting speech."""
    from . import org_invite, org_room
    if org_room.pending(db):
        raise store.Conflict("Finish or cancel the current reply before inviting someone.")
    if room:
        require(db,room)
    result = org_invite.resolve(db,text)
    if result is None:
        return {"handled":False}
    guests = result["members"]
    if not guests:
        return {"handled":True,"message":result["message"],"members":[],"huddle_id":0}

    seats = [private] if private else []
    seats.extend(guest["id"] for guest in guests)
    key = room or _open(db,now)
    if private and any(m["id"] not in seats for m in _members(db,key)):
        # Never widen a private conversation to an unrequested audience.
        return {"handled":True,"members":[],"huddle_id":0,
                "message":"A team room is already open. Switch to it and check the participants first."}
    _join(db,key,dict.fromkeys(seats),"voice")
    return {"handled":True,"message":result["message"],"members":guests,"huddle_id":key,
            "roster":[m["id"] for m in _members(db,key)]}


def change(db, now, data, member=None):
    from . import org_room
    action = data["action"]
    if action == "open_huddle":
        return {"huddle_id":_open(db,now)}

    key = require(db,data.get("huddle_id"))
    if action == "post_huddle":
        from . import org_episodes
        body = store.clean(data.get("body"), 800, "standup message")
        waiting = org_room.pending(db)
        pending = binding(db,waiting["id"]) if waiting else None
        if (pending and pending["huddle_id"]==key and
                (pending["floor_id"] is not None or org_episodes.revises(waiting["question"],body))):
            org_room.cancel(db,now,waiting["id"],issue="The room moved to the next message.")
        msg = db.execute("""INSERT INTO org_huddle_messages(huddle_id,member_id,at,body)
                            VALUES(?,'owner',?,?)""",(key,now,body)).lastrowid
        return {"huddle_id":key,"message_id":msg}
    if action == "invite_huddle":
        mode = data.get("mode")
        if mode not in ("chat","voice"):
            raise ValueError("Choose chat or voice.")
        _join(db,key,[member],mode)
        return {"huddle_id":key,"member_id":member,"mode":mode}
    if action == "remove_huddle":
        _seat(db,key,member)
        db.execute("DELETE FROM org_huddle_members WHERE huddle_id=? AND member_id=?", (key,member))
        db.execute("UPDATE org_control SET version=version+1")
    elif action == "close_huddle":
        db.execute("UPDATE org_huddles SET closed_at=? WHERE id=?", (now,key))
    else:
        raise ValueError("Unknown standup action.")
    # A simultaneous private question to the same person belongs to a
    # different conversation. Only interrupt the exact room's pending turn.
    waiting = org_room.pending(db)
    pending = binding(db,waiting["id"]) if waiting else None
    if pending and pending["huddle_id"]==key and (member is None or waiting["member_id"]==member):
        org_room.cancel(db,now,waiting["id"],issue="The speaker left or the standup ended.")
    return {"huddle_id":key}


def binding(db, item):
    return db.execute("SELECT post_id,huddle_id,floor_id FROM org_huddle_questions WHERE item_id=?", (item,)).fetchone()


def link(db, key, item, actor, now):
    # The actual question and answer live only in org_questions, so a
    # withdrawal cannot leave behind a second copy of an answer.
    return db.execute("INSERT INTO org_huddle_messages(huddle_id,member_id,at,item_id) VALUES(?,?,?,?)",
                      (key,actor,now,item)).lastrowid


def ask(db, data, member, provider, now):
    from . import org_room
    key = require(db,data.get("huddle_id"))
    actor = member["id"]
    seat = _seat(db,key,actor)
    body = store.clean(data.get("body"),800,"standup question")
    floor = None
    if "floor_id" in data:
        floor = store.integer(data["floor_id"],1,2**63-1,"floor message")
        latest = db.execute("""SELECT id,body FROM org_huddle_messages WHERE huddle_id=? AND member_id='owner'
                             ORDER BY id DESC LIMIT 1""",(key,)).fetchone()
        if not latest or latest["id"]!=floor or latest["body"]!=body or seat["joined_after"]>=floor:
            raise store.Conflict("Choose the current room message and a member who was present for it.")
        if db.execute("SELECT 1 FROM org_huddle_questions WHERE post_id=? AND member_id=?",(floor,actor)).fetchone():
            raise store.Conflict("This member already had a turn on that message.")
    result = org_room.ask(db,member,body,provider,now,data["request_id"])
    item = result["item_id"]
    post = floor or link(db,key,item,"owner",now)
    db.execute("INSERT INTO org_huddle_questions VALUES(?,?,?,?,?)",(item,key,actor,post,floor))
    return {**result,"huddle_id":key,"floor_id":floor}


def _messages(db, key, *, after=0, before=2**63-1, limit=80):
    # A late invitee must not see an answer to a question asked before
    # they joined, even if the worker finished after their invitation.
    rows = db.execute("""SELECT m.id,m.member_id,m.at,m.item_id,h.floor_id,p.name,
            CASE WHEN m.item_id IS NULL THEN m.body
                 WHEN m.member_id='owner' THEN q.question ELSE q.answer END AS body
          FROM org_huddle_messages m LEFT JOIN org_questions q ON q.id=m.item_id
          LEFT JOIN org_members p ON p.id=m.member_id
          LEFT JOIN org_huddle_questions h ON h.item_id=q.id
          WHERE m.huddle_id=? AND m.id>? AND m.id<? AND (m.item_id IS NULL OR h.post_id>?)
          ORDER BY m.id DESC LIMIT ?""",(key,after,before,after,limit))
    return [dict(r) for r in rows][::-1]


def read(db, now):
    from . import org_room
    key = _current(db)
    if key is None:
        return None
    members = _members(db,key)
    messages = _messages(db,key)
    held = org_room._held(db,(m["item_id"] for m in messages if m["member_id"]!="owner"),now)
    for msg in messages:
        if msg["member_id"]!="owner" and msg["item_id"] in held:
            msg.update(body="Source on hold. Check the investigation before playback.",withheld=True)
    # The general owner view is polled separately and can be newer than
    # this roster. Both values must come from this same read transaction.
    return {"id":key,"version":store.settings(db)["version"],"members":members,"messages":messages}


def prepare(db, who, question, binding, now):
    """Snapshot only the shared dialogue and the member's public character."""
    from . import org_readers
    key = require(db,binding["huddle_id"])
    seat = _seat(db,key,who["id"])
    post, floor = binding["post_id"], binding["floor_id"]
    # On an open floor the other speakers may have answered since the
    # question. Include those replies without repeating the owner line.
    before = 2**63-1 if floor else post
    history = _messages(db,key,after=seat["joined_after"],before=before,limit=12)
    reader = who["sector"]=="community" and who["rank"]=="staff"
    person = {k:who[k] for k in ("id","name","role","personality","interests")}
    if reader:
        person = {"id":who["id"],**{k:who[k] for k in ("personality","interests") if org_readers._neutral(who[k])}}
        history = [m for m in history if org_readers._neutral(m["body"])]
    # Use the existing question family for lineage. Free owner chat is
    # independent of numbered questions, even when their IDs coincide.
    return {"at":now, "you":person, "contacts":[], "simulation":reader,
            "huddle":{"id":key,"mode":seat["mode"],"question_id":question["id"],"open_floor":bool(floor)},
            "messages":[{"sender":"owner","body":question["question"]}],
            "earlier":[{"id":m["item_id"],"sender":m["member_id"],"name":m["name"] or "Owner",
                        "body":m["body"],"at":m["at"],
                        "this_round":bool(floor and m["floor_id"]==floor)}
                       for m in history if m["id"]!=post]}
