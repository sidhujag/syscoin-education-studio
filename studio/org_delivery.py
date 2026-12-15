"""Pack private mail for a turn. Advance large reviews only on a committed reply."""

import json
import re

from .org_store import compact


# Leave space for the role, evidence, projects, contacts, history and memory.
# Count bytes after JSON encoding, including multibyte languages and escapes.
ATTACHMENT_BYTES = 72_000
MAX_PROJECTS = 6
REFERENCE = re.compile(r"\b(Work|Project) #([1-9][0-9]{0,14})\b", re.I)


def _item(db, actor, key):
    row = db.execute("""SELECT w.id,w.member_id,w.title,w.kind,w.body,w.output,w.ok,w.version,
                        w.sources,w.story,w.source_code,w.input_data,w.reader,m.sector='community' AND m.rank='staff' AS simulated
                        FROM org_work w JOIN org_members m ON m.id=w.member_id WHERE w.id=?""", (key,)).fetchone()
    if not row:
        return None
    item = dict(row)
    code = item.pop("source_code")
    raw_input = item.pop("input_data")
    if actor == row["member_id"] and code:
        item["code"] = code
        if raw_input:
            item["input"] = json.loads(raw_input)
    item["sources"] = json.loads(row["sources"])
    item["simulated"] = bool(row["simulated"])
    if row["story"]:
        item["story"] = json.loads(row["story"])
    return item


def _references(message):
    # Only owners can explicitly share by ID. References in colleague prose
    # are not grants to see arbitrary work.
    if message["sender"] == "owner":
        return list(dict.fromkeys((kind.lower(), int(key)) for kind,key in REFERENCE.findall(message["body"])))
    if message.get("work_id"):
        return [("work",message["work_id"])]
    return []


def packet(db, actor):
    from . import org_projects

    rows = db.execute("""SELECT e.id,e.member_id AS sender,e.kind,e.title,e.body,e.created_at,e.work_id,
                e.reply_to,m.sector='community' AND m.rank='staff' AS simulated,
                COALESCE(d.position,0) AS position,d.takeaway
          FROM org_events e LEFT JOIN org_members m ON e.member_id=m.id
          LEFT JOIN org_delivery d ON d.event_id=e.id
          WHERE e.peer_id=? AND e.unread=1
          ORDER BY CASE WHEN e.member_id='owner' THEN 0 ELSE 1 END,e.id LIMIT 6""",(actor,))
    messages, requested, items = [], [], {}
    remaining = ATTACHMENT_BYTES
    for row in rows:
        msg = dict(row)
        msg["simulated"] = bool(row["simulated"])
        start, previous = msg.pop("position"), msg.pop("takeaway")
        refs = _references(msg)
        position = start
        for kind, key in refs[start:]:
            if kind=="project" and key not in requested:
                if len(requested) == MAX_PROJECTS:
                    break
                requested.append(key)
            if kind=="work" and key not in items:
                item = _item(db,actor,key)
                if item:
                    length = len(compact(item).encode())
                    if items and length > remaining:
                        break
                    items[key] = item
                    remaining -= length
                else:
                    msg.setdefault("work_unavailable", []).append(key)
            position += 1
        if refs and position == start:
            break  # deferred in full, still unread
        if msg["kind"] == "project":
            current = db.execute("SELECT id FROM org_projects WHERE assignment_id=?", (msg["id"],)).fetchone()
            if current and current[0] not in requested:
                if len(requested) == MAX_PROJECTS:
                    break
                requested.append(current[0])
        if msg["reply_to"]:
            original = db.execute("SELECT id,title,body FROM org_events WHERE id=? AND member_id=?",
                                  (msg["reply_to"],actor)).fetchone()
            if original:
                msg["answers"] = dict(original)
        if start or position < len(refs):
            msg["batch"] = dict(start=start,through=position,total=len(refs),previous=previous or "")
        messages.append(msg)
        if position < len(refs):
            break

    projects = org_projects.context(db, {"id":actor}, requested_id=requested or None)
    mine = [dict(row) for row in db.execute("""SELECT id,title,version,kind,ok FROM org_work WHERE member_id=?
                                        ORDER BY id DESC LIMIT 5""",(actor,))]
    # Successors responsible for an active project need the actual evidence.
    # No private source code follows reassignment.
    related = [p["work_id"] for p in projects if p.get("work_id") and actor in (p["manager_id"],p["lead_id"])]
    if mine and not items:
        related.insert(0, mine[0]["id"])
    for key in related:
        if key not in items:
            item = _item(db,actor,key)
            if item:
                length = len(compact(item).encode())
                if length <= remaining:
                    items[key] = item
                    remaining -= length
    # Match a brief to an exact version. An old handoff can still be useful
    # for comparison, but readers must be able to tell which one is current.
    linked = {}
    for project in projects:
        key = project["work_id"]
        if key in items:
            items[key].setdefault("current_for",[]).append(project["id"])
            root = db.execute("SELECT root FROM org_work WHERE id=?", (key,)).fetchone()[0]
            linked.setdefault(root,[]).append((key, project["id"]))
    if linked:
        for key, item in items.items():
            root = db.execute("SELECT root FROM org_work WHERE id=?", (key,)).fetchone()[0]
            history = [pid for current,pid in linked.get(root,[]) if key != current]
            if history:
                item["historical_for"] = history
    work = {"mine":mine}
    if items:
        work["inspect"], *extra = items.values()
        if extra:
            work["also_attached"] = extra
    return messages, work, projects


def acknowledge(db, actor, context, report):
    for msg in context["messages"]:
        batch = msg.get("batch")
        if batch and batch["through"] < batch["total"]:
            db.execute("""INSERT INTO org_delivery(event_id,position,takeaway) VALUES(?,?,?)
                          ON CONFLICT(event_id) DO UPDATE SET position=excluded.position,
                          takeaway=excluded.takeaway""", (msg["id"],batch["through"],report))
            continue
        db.execute("UPDATE org_events SET unread=0 WHERE id=? AND peer_id=?", (msg["id"],actor))
        db.execute("DELETE FROM org_delivery WHERE event_id=?", (msg["id"],))
