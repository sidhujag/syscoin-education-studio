"""Owner cleanup of archived rooms with no replies or linked output."""
from hashlib import sha256
import re

from . import org_chat, org_store as store


PAGE = 128
_STALE = "The archived groups changed. Review them again before deleting."


def _hash(facts):
    return sha256(store.compact(facts).encode()).hexdigest()


def _protected(db, ids):
    """Include indirect outputs, including a request answered outside the room."""
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    events = store.compact(ids)
    result = set()
    for table, fields in (
        ("org_events", ("reply_to",)),
        ("org_chat_answers", ("message", "report")),
        ("org_delivery", ("event_id",)),
        ("org_chat_routes", ("event", "question", "answer", "report")),
        ("org_chat_update_work", ("message",)),
        ("org_held_events", ("event_id",)),
        ("org_review_events", ("event",)),
        ("org_mail_support", ("event_id",)),
        ("org_brief_links", ("ref",)),
    ):
        if table not in tables:
            continue
        for field in fields:
            condition = "family='event' AND " if table == "org_brief_links" else ""
            result.update(r[0] for r in db.execute(
                f"SELECT {field} FROM {table} WHERE {condition}{field} IN (SELECT value FROM json_each(?))",
                (events,)))
    return result


def candidates(db, rooms):
    # Do not assume that a missing reply in the chat index means no work was done.
    selected = [g for g in rooms.values() if g["archived"] and g["count"] <= 1
                and g["creator"] != "owner" and not g["owner"] and not g["pending"]
                and not g["held"] and not g["last_held"] and not g["checks"]]
    if not selected:
        return []
    ids = [g["last"] for g in selected if g["last"]]
    important = _protected(db, ids)
    posts = {r["id"]:r for r in db.execute("""SELECT e.* FROM org_events e
        JOIN org_chat_log l ON l.event_id=e.id
        WHERE e.id IN (SELECT value FROM json_each(?)) AND l.inferred=0""", (store.compact(ids),))}
    involved = {r[0] for r in db.execute("""SELECT room FROM org_group_actions
              WHERE action='checked' OR (actor='owner' AND action NOT IN ('archived','restored'))""")}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_chat_changes'").fetchone():
        involved.update(r[0] for r in db.execute("SELECT room FROM org_chat_changes WHERE actor='owner'"))
    rows = []
    for g in sorted(selected, key=lambda x:x["id"]):
        if g["id"] in involved or g["last"] in important or org_chat.owner_tag(g["title"]):
            continue
        post = posts.get(g["last"])
        if g["count"] and (not post or post["kind"]!="group" or post["member_id"]!=g["creator"]
                or post["peer_id"] or post["work_id"] or post["reply_to"] or post["attention"]
                or post["sources"]!="[]" or org_chat.owner_tag(post["body"])
                or org_chat.owner_tag(post["title"])):
            continue
        body = post["body"] if post else ""
        key = _hash([g["status"]["checkpoint"],g["title"],g["creator"],body])[:32]
        rows.append(dict(key=key,group_id=g["id"],title=g["title"],sender=g["creator"],
                         preview=body[:140],event=g["last"]))
    return rows


def digest(rows):
    # Bind the entire ordered set. The browser never needs to send N room IDs.
    return _hash(["empty-archives-v1",[row["key"] for row in rows]])


def preview(rows, stopped, page):
    pages=(len(rows)+PAGE-1)//PAGE
    if page<1 or page>pages:
        page=1
    window=rows[(page-1)*PAGE:page*PAGE]
    return dict(total=len(rows), digest=digest(rows), stopped=stopped, page=page, pages=pages,
                rows=[{k:v for k,v in row.items() if k!="event"} for row in window])


def move(db, now, data):
    from . import org_chat_cleanup as trash, org_groups
    all_pages = set(data)=={"archives","all"} and data["all"] is True
    keys = data.get("selected")
    if (not isinstance(data["archives"],str) or not re.fullmatch("[0-9a-f]{64}",data["archives"])
            or not all_pages and (set(data)!={"archives","selected"} or not isinstance(keys,list)
                or not 1<=len(keys)<=PAGE or not all(isinstance(k,str) for k in keys)
                or len(set(keys))!=len(keys))):
        raise ValueError("Choose archived groups or confirm the complete list.")
    selected = None if all_pages else set(keys)
    batch = _hash(["remove-archives-v1",data["archives"],"all" if all_pages else sorted(selected)])
    if trash.installed(db):
        prior = db.execute("SELECT rooms FROM org_chat_trash WHERE id=?",(batch,)).fetchone()
        if prior:
            return dict(deleted=batch,count=prior[0])
    current = org_groups.groups(db,now)
    rows = candidates(db,current)
    if not rows or digest(rows)!=data["archives"]:
        raise store.Conflict(_STALE)
    if not all_pages:
        rows = [r for r in rows if r["key"] in selected]
        if len(rows)!=len(selected):
            raise store.Conflict(_STALE)
    groups = [r["group_id"] for r in rows]
    ids = [r["event"] for r in rows if r["event"]]
    trash._trash(db,now,batch,groups,ids,dict(archives=groups))
    # Trash advances the membership revision. Preserve the archive decision
    # on that revision now so either release can restore the original index.
    for room in groups:
        original = current[room]
        org_groups._record(db,now,dict(original,revision=original["revision"]+1),"owner","archived")
    return dict(deleted=batch,count=len(groups))
