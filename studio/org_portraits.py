"""Workspace portraits. Only built-in keys, never images or external URLs."""
from collections import defaultdict
from hashlib import sha256

from . import org_founder, org_peer_access, org_people, org_store as store
from .call_assets import PORTRAITS as CHOICES


def _installed(db):
    return org_peer_access.installed(db, "org_portraits")


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_portraits(
        actor TEXT PRIMARY KEY, portrait TEXT NOT NULL)""")


def _agents(db):
    """Assign the least-used portrait in roster order, starting with the coordinator.

    Existing workspaces and new placements need no first-read write. Appending
    a member leaves all earlier choices intact. Freeze them before a departure
    or an explicit reassignment can change this order.
    """
    if org_founder.pending(db):
        return {}
    counts = dict.fromkeys(CHOICES, 0)
    result, missing = {}, []
    for actor, code in db.execute("""SELECT m.id,p.portrait
            FROM org_members m LEFT JOIN LATERAL (
                SELECT portrait FROM org_portraits WHERE actor=m.id LIMIT 1) p ON TRUE
            WHERE m.active=1 ORDER BY m.rank!='coordinator',m.ordinal"""):
        if code in counts:
            result[actor] = code
            counts[code] += 1
        else:
            missing.append(actor)
    for actor in missing:
        code = min(counts, key=counts.get)
        result[actor] = code
        counts[code] += 1
    return result


def preserve(db, *, original=None):
    """Pin existing agents before retirement, or copy just the surviving identities."""
    if original is None:
        choices = _agents(db)
    else:
        before = _agents(original)
        choices = {key:before[key] for key, in db.execute("SELECT id FROM org_members WHERE active=1")
                   if key in before}
        if owner := current(original, "owner"):
            choices["owner"] = owner
    db.executemany("INSERT INTO org_portraits VALUES(%s,%s) ON CONFLICT(actor) DO NOTHING", choices.items())


def successor(db, actor, previous):
    """Do not recycle a retired founder's stock likeness on the new identity."""
    old = db.execute("SELECT portrait FROM org_portraits WHERE actor=%s", (previous,)).fetchone()
    counts = dict.fromkeys(CHOICES, 0)
    for person, code in _agents(db).items():
        if person != actor:
            counts[code] += 1
    code = min((code for code in counts if not old or code != old[0]), key=counts.get)
    db.execute("INSERT INTO org_portraits VALUES(%s,%s)", (actor, code))


def members(db, rows):
    from . import org_appearance
    rows=list(rows)
    actors={person["id"] for person in rows}
    managed=org_appearance.portraits(db,actors)
    # A managed seat (including one awaiting its first face) never uses stock.
    portraits = _agents(db) if actors - managed.keys() else {}
    for person in rows:
        if person["id"] in managed:
            code,status=managed[person["id"]]
            person["portrait"] = code
            person["appearance_managed"] = True
            if status:
                person["appearance_status"]=status
        elif code := portraits.get(person["id"]):
            person["portrait"] = code


def current(db, member):
    """Call only for an identity already visible to this viewer."""
    if member != "owner" and not member.startswith("human-"):
        from . import org_appearance
        canonical = org_appearance.portrait(db,member)
        return _agents(db).get(member,"") if canonical is None else canonical
    if _installed(db):
        row = db.execute("SELECT portrait FROM org_portraits WHERE actor=%s", (member,)).fetchone()
        if row and row[0] in CHOICES:
            return row[0]
    return ""


def people(db, group):
    """Only project the human choices of current participants in this channel."""
    rows = org_people.people(db, group)
    if rows and _installed(db):
        portraits = dict(db.execute("""SELECT c.person,p.portrait FROM org_people_channels c
            JOIN org_portraits p ON p.actor=c.person WHERE c.group_id=%s""", (group,)))
        for person in rows:
            if code := portraits.get(person["id"]):
                person["portrait"] = code
    return rows


def revisions(db, channels):
    """Refresh open participant views without changing a conversation's audience."""
    if not _installed(db):
        return
    rooms = {room["id"]:room for room in channels}
    hashes = defaultdict(sha256)
    for group, person, code in db.execute("""SELECT c.group_id,c.person,p.portrait
            FROM org_people_channels c JOIN org_portraits p ON p.actor=c.person
            WHERE c.group_id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb)) ORDER BY c.group_id,c.person""",
            (store.compact(list(rooms)),)):
        hashes[group].update((person + code).encode())
    for key, stamp in hashes.items():
        rooms[key]["portrait_revision"] = stamp.hexdigest()[:16]


def _change(db, data, old, *, human):
    if set(data) != {"member_id", "portrait", "previous"}:
        raise ValueError("Choose a portrait.")
    member, code, previous = data["member_id"], data["portrait"], data["previous"]
    if any(v not in CHOICES and not (human and v == "") for v in (code, previous)):
        raise ValueError("Choose a built-in portrait.")
    if old != code:
        if old != previous:
            raise store.Conflict("Refresh the portrait first.")
        if not human:
            preserve(db)
            if org_peer_access.installed(db, "org_meet_visuals"):
                # Even a rapid switch back to this portrait needs a new decision.
                db.execute("""UPDATE org_meet_visuals SET camera=0,present=0,revision=revision+1
                              WHERE actor=%s""",(member,))
        if code:
            db.execute("""INSERT INTO org_portraits VALUES(%s,%s)
                ON CONFLICT(actor) DO UPDATE SET portrait=excluded.portrait""", (member, code))
        else:
            db.execute("DELETE FROM org_portraits WHERE actor=%s", (member,))
    return dict(member_id=member, portrait=code)


def portal(db, actor, data):
    target = data.get("member_id")
    if not isinstance(target, str):
        raise ValueError("Choose a member.")
    if actor == "owner":
        if target.startswith("human-"):
            raise PermissionError()
    elif actor != target or not org_people.channels(db, actor):
        raise PermissionError()
    from . import org_appearance
    if org_appearance.portrait(db,target) is not None:
        raise store.Conflict("Use the reviewed appearance proposal.")
    old = current(db, target)
    if target != actor and not old:
        raise PermissionError()
    return _change(db, data, old, human=target == actor)


def signed(db, now, row, data):
    """The verified holder can choose their own portrait, with no new grant."""
    from . import cloud_assembly, org_peer_placement
    actor, target = row["member"], data.get("member_id")
    assembly = cloud_assembly.current(db)
    if (not isinstance(target, str) or not assembly or assembly["state"] != "active"
            or assembly["batch"] != row["batch"] or row["sponsor"] or row["state"] != "placed"
            or db.execute("SELECT 1 FROM org_reading WHERE member_id=%s", (actor,)).fetchone()
            or db.execute("SELECT 1 FROM org_arrivals WHERE member=%s AND state='placed' AND id!=%s",
                          (actor, row["id"])).fetchone()):
        raise PermissionError()
    if target != actor:
        org_peer_placement._founder(db, row, row["state"])
        if (not store.settings(db)["staffing"] or not org_peer_access.sharing(db)
                or not org_peer_access.Scope(db, now, actor).oversees(target)):
            raise PermissionError()
    from . import org_appearance
    if org_appearance.portrait(db,target) is not None:
        if set(data)=={"member_id"}:
            return dict(member_id=target,portrait=current(db,target))
        raise store.Conflict("Use the reviewed appearance proposal.")
    code = current(db, target)
    if not code:
        raise store.Conflict("Choose a current member.")
    if set(data) == {"member_id"}:
        return dict(member_id=target, portrait=code)
    return _change(db, data, code, human=False)
