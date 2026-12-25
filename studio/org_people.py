"""Owner grants for Google participants in individual Studio group chats."""
from hashlib import sha256
import re
from secrets import token_hex
import unicodedata

from . import org_chat, org_group_sources, org_groups, org_roster, org_store as store
from .client_dialogue import _PHONE
from .client_invites import _email


_ID = re.compile(r"human-[0-9a-f]{32}")
_BAD = "Check the group and participant."


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_people_channels'").fetchone()


def _install(db):
    # Keep the historical label on a post. Only a *current* room grant can
    # turn a verified address digest into an actor, even after a fresh invite.
    db.execute("""CREATE TABLE IF NOT EXISTS org_people(
        id TEXT PRIMARY KEY, address TEXT NOT NULL, name TEXT NOT NULL, name_key TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS org_people_address ON org_people(address)")
    db.execute("CREATE INDEX IF NOT EXISTS org_people_names ON org_people(name_key)")
    db.execute("""CREATE TABLE IF NOT EXISTS org_people_channels(
        group_id INTEGER REFERENCES org_chat_groups(id) ON DELETE CASCADE,
        person TEXT REFERENCES org_people(id), joined_after INTEGER NOT NULL,
        PRIMARY KEY(group_id,person)) WITHOUT ROWID""")
    db.execute("""CREATE INDEX IF NOT EXISTS org_people_access
                  ON org_people_channels(person,group_id)""")


def identity(db, address_hex):
    """Resolve a verified account. Do not provision a seat at sign-in."""
    if not isinstance(address_hex, str) or not re.fullmatch("[0-9a-f]{64}", address_hex) or not _installed(db):
        return None
    row = db.execute("""SELECT p.id FROM org_people p WHERE address=? AND EXISTS
        (SELECT 1 FROM org_people_channels c WHERE c.person=p.id) ORDER BY rowid DESC LIMIT 1""",
        (address_hex,)).fetchone()
    return row[0] if row else None


def people(db, group_id, *, joined=False):
    if type(group_id) is not int or not 0 < group_id < 2**63 or not _installed(db):
        return []
    # The signed audience needs the exact current stay. Ordinary bylines
    # and participant lists continue exposing only id and name.
    fields = ",c.joined_after AS after" if joined else ""
    return [dict(r) for r in db.execute(f"""SELECT p.id,p.name{fields} FROM org_people_channels c
        JOIN org_people p ON p.id=c.person WHERE c.group_id=? ORDER BY p.name_key,p.id""",(group_id,))]


def names(db, ids):
    """Resolve only the requested authors, including people who left."""
    if not ids or not _installed(db):
        return {}
    selected = [i for i in ids if isinstance(i, str) and _ID.fullmatch(i)]
    return dict(db.execute("""SELECT id,name FROM org_people
        WHERE id IN (SELECT value FROM json_each(?))""", (store.compact(selected),)))


def channels(db, actor):
    if not isinstance(actor, str) or not _ID.fullmatch(actor) or not _installed(db):
        return []
    rooms = {r["id"]:dict(r) for r in db.execute("""SELECT g.id,g.title,g.revision,c.joined_after
        FROM org_people_channels c JOIN org_chat_groups g ON g.id=c.group_id
        WHERE c.person=? ORDER BY g.id""", (actor,))}
    org_group_sources.mask(db, rooms)
    return list(rooms.values())


def retire(db, group_id):
    """A restored room never silently restores someone's access."""
    removed = [p["id"] for p in people(db, group_id)]
    if removed:
        db.execute("DELETE FROM org_people_channels WHERE group_id=?", (group_id,))
    return removed


def _add(db, group, data, owner):
    email = _email(data["email"])
    if not email or email == owner:
        raise ValueError("Enter a participant's Google email address.")
    address = sha256(email.encode()).hexdigest()
    name = org_roster._label(store.clean(data["name"], 60, "display name"), "display name", 60)
    key = org_roster._name_key(name)
    if (not any(c.isalpha() for c in name) or _PHONE.search(name) or _ID.fullmatch(key)
            or any(c not in " .-'’" and unicodedata.category(c)[0] not in "LMN" for c in name)
            or re.sub(r"[ .'-]", "", key) in ("owner", "studio", "you", "coordinator")
            or key == owner.partition("@")[0]):
        raise ValueError("Choose a distinct participant name.")
    _install(db)
    actor = identity(db, address)
    if actor:
        if db.execute("SELECT name_key FROM org_people WHERE id=?", (actor,)).fetchone()[0] != key:
            raise store.Conflict("Use the participant's existing display name.")
        if db.execute("SELECT 1 FROM org_people_channels WHERE group_id=? AND person=?", (group, actor)).fetchone():
            raise store.Conflict("This person is already in the group.")
    else:
        # Reserve the same normalized name used by hiring and formation.
        # The original person can rejoin under a fresh public ID.
        previous = db.execute("SELECT address FROM org_people WHERE name_key=? LIMIT 1", (key,)).fetchone()
        if previous:
            if previous[0] != address:
                raise store.Conflict("Choose a distinct participant name.")
        else:
            if any(key in (org_roster._name_key(n).partition(" ")[0], actor_id)
                   for actor_id, n in db.execute("SELECT id,name FROM org_members")):
                raise store.Conflict("Choose a distinct participant name.")
            org_roster._reserve_name(db, name, None)
        actor = "human-" + token_hex(16)
        db.execute("INSERT INTO org_people VALUES(?,?,?,?)", (actor, address, name, key))
    db.execute("""INSERT INTO org_people_channels SELECT ?,?,coalesce(max(id),0) FROM org_events""",
               (group, actor))
    return actor


def change(db, now, data, *, owner):
    """Called by the authenticated owner route, in the workspace writer."""
    owner = _email(owner)
    if not owner or not isinstance(data, dict) or data.get("action") not in ("add", "remove"):
        raise ValueError(_BAD)
    add = data["action"] == "add"
    if set(data) != {"action", "group_id", "revision"} | ({"email", "name"} if add else {"id"}):
        raise ValueError(_BAD)
    group = org_chat._access(db, "owner", data)
    key = group["id"]
    room = org_groups.groups(db, now, [key])[key]
    if room["archived"]:
        raise store.Conflict("Reopen the group before changing participants.")
    if add:
        actor = _add(db, key, data, owner)
    else:
        actor = data["id"]
        if (not isinstance(actor, str) or not _ID.fullmatch(actor) or not _installed(db)
                or not db.execute("DELETE FROM org_people_channels WHERE group_id=? AND person=?",
                                  (key, actor)).rowcount):
            raise store.Conflict(_BAD)
    db.execute("UPDATE org_chat_groups SET revision=revision+1 WHERE id=?", (key,))
    org_chat.membership(db, now, key, "owner", "added" if add else "removed", [actor])
    return dict(id=actor, group_id=key, revision=group["revision"] + 1)
