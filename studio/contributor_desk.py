"""Local channel preferences and a separate, owner-only contributor idea inbox."""
import json
import re
import time
import unicodedata

from . import channel_profiles as profiles


OPEN_LIMIT = 150
DONE_HISTORY = 30
DDL = """
CREATE TABLE IF NOT EXISTS contributor_channel_cards (
    contributor_id TEXT NOT NULL REFERENCES outreach_contributors(id) ON DELETE CASCADE,
    channel TEXT NOT NULL, handle TEXT NOT NULL, intro TEXT NOT NULL, voice TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('planned','ready')), version INTEGER NOT NULL,
    PRIMARY KEY(contributor_id,channel)
);
CREATE TABLE IF NOT EXISTS contributor_ideas (
    id TEXT PRIMARY KEY, contributor_id TEXT NOT NULL REFERENCES outreach_contributors(id) ON DELETE CASCADE,
    body TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('open','done')), version INTEGER NOT NULL,
    created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS contributor_idea_order ON contributor_ideas(contributor_id,status,updated_at DESC);
"""
FIELDS = {
    "channel": {"channel", "handle", "intro", "voice", "status", "version"},
    "note": {"id", "body"},
    "mark": {"id", "status", "version"},
}


def _identifier(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) is not None


def _version(value, minimum=1):
    return type(value) is int and value >= minimum


def _contributor(db, ident):
    if not _identifier(ident):
        raise ValueError("Choose a saved contributor.")
    row = db.execute("""SELECT id,name,channels,intro,ticker,audience,version
                        FROM outreach_contributors WHERE id=?""", (ident,)).fetchone()
    if not row:
        raise profiles.Conflict("This contributor is unavailable. Refresh the list.")
    return {**dict(row), "channels": json.loads(row["channels"])}


def _settings(db, author, channel):
    if channel not in author["channels"]:
        raise ValueError("Choose an enabled channel for this contributor.")
    row = db.execute("""SELECT handle,intro,voice,status,version FROM contributor_channel_cards
                        WHERE contributor_id=? AND channel=?""", (author["id"], channel)).fetchone()
    return dict(row) if row else {"handle": "", "intro": "", "voice": "", "status": "planned", "version": 0}


def card(db, contributor_id, channel):
    """Only a currently enabled channel can supply a writer preference."""
    return _settings(db, _contributor(db, contributor_id), channel)


def repair_ready_cards(db):
    """Release obsolete claims first, then ask the owner to resolve ambiguous ones."""
    db.execute("""UPDATE contributor_channel_cards AS c SET status='planned',version=version+1
        WHERE status='ready' AND NOT EXISTS (
            SELECT 1 FROM outreach_contributors p, json_each(p.channels) enabled
            WHERE p.id=c.contributor_id AND enabled.value=c.channel)""")
    # No original confirmation timestamps exist. Do not choose one contributor
    # arbitrarily. Blank handles make no claim and can coexist on a channel.
    db.execute("""UPDATE contributor_channel_cards SET status='planned',version=version+1
        WHERE status='ready' AND (channel,handle COLLATE NOCASE) IN (
            SELECT channel,handle FROM contributor_channel_cards
            WHERE status='ready' AND handle!=''
            GROUP BY channel,handle COLLATE NOCASE HAVING count(*)>1)""")


def reset_changed_cards(db, before, after):
    """Apply the profile change and release affected ready handles in one transaction."""
    cards = db.execute("""SELECT channel,intro FROM contributor_channel_cards
                          WHERE contributor_id=? AND status='ready'""", (before["id"],)).fetchall()
    for row in cards:
        channel = row["channel"]
        if (channel not in before["channels"] or channel not in after["channels"]
                or profiles._bio(before, row["intro"]) != profiles._bio(after, row["intro"])):
            db.execute("""UPDATE contributor_channel_cards SET status='planned',version=version+1
                          WHERE contributor_id=? AND channel=?""", (before["id"], channel))


def _view(db, author, private):
    from .outreach import CHANNELS
    ident = author["id"]
    channels = []
    for key in author["channels"]:
        settings = _settings(db, author, key)
        bio = profiles._bio(author, settings["intro"])
        channels.append({"channel": key, "label": CHANNELS[key][0], **settings, "bio": bio})
    result = {"contributor_id": ident, "name": author["name"], "version": author["version"], "channels": channels}
    if private is True:
        query = """SELECT id,body,status,created_at,version FROM contributor_ideas
                   WHERE contributor_id=? AND status=? ORDER BY updated_at DESC,rowid DESC"""
        ideas = [dict(r) for r in db.execute(query, (ident, "open"))]
        result["open_count"] = len(ideas)
        ideas.extend(dict(r) for r in db.execute(query + " LIMIT ?", (ident, "done", DONE_HISTORY)))
        result["ideas"] = ideas
    return result


def state(swarm, contributor_id, *, private=False):
    with swarm._connection() as db:
        db.execute("BEGIN")
        return _view(db, _contributor(db, contributor_id), private)


def _save_card(db, author, data):
    current = _settings(db, author, data["channel"])
    handle = profiles._writing_field(data["handle"], "handle", 0, 48)
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{0,48}", handle):
        raise ValueError("Use a handle without an @ sign, spaces or a URL.")
    if data["status"] not in ("planned", "ready"):
        raise ValueError("Choose planned or ready.")
    values = {"handle": handle, "intro": profiles._writing_field(data["intro"], "intro", 0, 90),
              "voice": profiles._writing_field(data["voice"], "voice", 0, 240), "status": data["status"]}
    changed = any(current[k] != v for k, v in values.items())
    profiles._conflict(current, data["version"], changed)
    if changed and values["status"] == "ready":
        if current["status"] == "ready" and (handle != current["handle"]
                or profiles._bio(author, current["intro"]) != profiles._bio(author, values["intro"])):
            raise profiles.Conflict("Save the new handle or bio as planned, then mark it ready after checking the account.")
        # BEGIN IMMEDIATE serializes this check with every card and profile edit.
        if handle and db.execute("""SELECT 1 FROM contributor_channel_cards
                WHERE channel=? AND handle=? COLLATE NOCASE AND status='ready' AND contributor_id!=?""",
                (data["channel"], handle, author["id"])).fetchone():
            raise profiles.Conflict("Another contributor marked this handle ready on this channel. "
                                    "Choose another handle or save as planned.")
    if changed:
        db.execute("""INSERT INTO contributor_channel_cards
            (contributor_id,channel,handle,intro,voice,status,version) VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(contributor_id,channel) DO UPDATE SET
            handle=excluded.handle, intro=excluded.intro, voice=excluded.voice,
            status=excluded.status, version=excluded.version""",
            (author["id"], data["channel"], handle, values["intro"], values["voice"],
             data["status"], current["version"] + 1))


def _room(db, ident):
    count = db.execute("SELECT count(*) FROM contributor_ideas WHERE contributor_id=? AND status='open'",
                       (ident,)).fetchone()[0]
    if count >= OPEN_LIMIT:
        raise ValueError(f"Mark an idea done before opening more than {OPEN_LIMIT} ideas for this contributor.")


def _note(db, ident, data):
    from .outreach import CONTACT, _public
    try:
        body = _public(data["body"], 1200, "idea")
    except ValueError:
        raise ValueError("Enter an idea of 1–1,200 characters without credentials or private paths.") from None
    if CONTACT.search(unicodedata.normalize("NFKC", body)):
        raise ValueError("Leave links and personal contact details out of the idea.")
    # A lost acknowledgement can be retried after the idea has been marked
    # done or the inbox has filled. Neither event should reopen the idea.
    prior = db.execute("SELECT contributor_id=? AND body=? FROM contributor_ideas WHERE id=?",
                       (ident, body, data["id"])).fetchone()
    if prior:
        if not prior[0]:
            raise profiles.Conflict("That idea identifier is already in use. Refresh before trying again.")
        return
    _room(db, ident)
    now = time.time()
    db.execute("""INSERT INTO contributor_ideas(id,contributor_id,body,status,version,created_at,updated_at)
                  VALUES(?,?,?,'open',1,?,?)""", (data["id"], ident, body, now, now))


def _mark(db, ident, data):
    status = data["status"]
    if status not in ("open", "done"):
        raise ValueError("Choose open or done.")
    row = db.execute("SELECT status,version FROM contributor_ideas WHERE contributor_id=? AND id=?",
                     (ident, data["id"])).fetchone()
    if not row:
        raise profiles.Conflict("This idea is unavailable. Refresh the inbox.")
    changed = row["status"] != status
    try:
        profiles._conflict(row, data["version"], changed)
    except profiles.Conflict:
        raise profiles.Conflict("This idea changed in another window. Refresh the inbox.") from None
    if changed:
        if status == "open":
            _room(db, ident)
        db.execute("""UPDATE contributor_ideas SET status=?,version=version+1,updated_at=?
                      WHERE contributor_id=? AND id=?""", (status, time.time(), ident, data["id"]))


def update(swarm, data, *, private=False):
    action = data.get("action") if isinstance(data, dict) else None
    if (not isinstance(action, str) or action not in FIELDS
            or set(data) != FIELDS[action] | {"action", "contributor_id", "contributor_version"}
            or not _version(data["contributor_version"])
            or "version" in data and not _version(data["version"], 0 if action == "channel" else 1)):
        raise ValueError("Choose a contributor and use the current version of the card or idea.")
    if action != "channel" and (private is not True or not _identifier(data["id"])):
        raise ValueError("Open the private inbox and choose a valid idea.")
    with swarm._connection(write=True) as db:
        author = _contributor(db, data["contributor_id"])
        if author["version"] != data["contributor_version"]:
            raise profiles.Conflict("The contributor profile changed. Refresh before saving.")
        if action == "channel":
            _save_card(db, author, data)
        elif action == "note":
            _note(db, author["id"], data)
        else:
            _mark(db, author["id"], data)
        return _view(db, author, private)
