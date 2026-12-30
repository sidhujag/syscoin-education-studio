"""Former hosted packet assembly used only to seed/read archived test cases.

Current agents receive signed inbox/events and own their private context.
Retain the historical attachment/lineage assertions without exposing this
former central packet composer as a production runtime capability.
"""
from studio.org_delivery import _item, _references
from studio.org_store import compact


# Leave space for the role, evidence, projects, contacts, history and memory.
# Count bytes after JSON encoding, including multibyte languages and escapes.
ATTACHMENT_BYTES = 72_000
MAX_PROJECTS = 6


def packet(db, actor, *, now=None, media=None, reading=None, priorities=()):
    from studio import org_chat, org_projects, org_review_links

    rows = db.execute(f"""SELECT e.id,e.member_id AS sender,e.kind,e.title,e.body,e.created_at,e.work_id,
                e.reply_to,e.id IN (SELECT id FROM org_simulated_events) AS simulated,
                COALESCE(d.position,0) AS position,d.takeaway
          FROM org_events e LEFT JOIN org_members m ON e.member_id=m.id
          LEFT JOIN org_delivery d ON d.event_id=e.id
          WHERE e.peer_id=%s AND e.unread=1 AND NOT {org_review_links.unavailable(db)}
            AND (%s::bigint IS NULL OR e.id=(SELECT assignment_id FROM org_projects WHERE id=%s))
          ORDER BY CASE WHEN e.member_id='owner' AND e.kind IN ('message','decision')
                                AND (SELECT reserve FROM org_control)>0 THEN 0
                        WHEN e.member_id='owner' AND e.kind='project' THEN 2
                        WHEN e.member_id='owner' THEN 1 ELSE 3 END,e.id LIMIT 6""",(actor,reading,reading))
    if media:
        rows = media(rows)
    messages, requested, items = [], [reading] if reading else [], {}
    remaining = ATTACHMENT_BYTES
    # One structured project decision fits a turn. Acknowledge one Studio
    # invitation at a time, even after restart, and keep the others due.
    owner_review = False
    for row in rows:
        row = dict(row)
        work = row["work_id"]
        if work and row["kind"] in ("handoff","project"):
            if row["kind"]=="handoff":
                confirmed = org_projects.pinned(db,"handoff",row["id"],work)
            else:
                assignment = db.execute("SELECT id FROM org_projects WHERE assignment_id=%s",(row["id"],)).fetchone()
                confirmed = assignment and org_projects.confirmed(db,assignment[0],work)
            if not confirmed:
                # Retain the original receipt on disk. The legacy auto-prefix
                # must not become an instruction to fetch the unverified work.
                row.update(work_id=None,unconfirmed_work=True)
                if row["kind"]=="handoff":
                    row["body"] = row["body"].removeprefix(f"Work #{work}\n")
        references = _references(row)
        review = row["sender"]=="owner" and row["kind"]!="project" and bool(references)
        if owner_review or (review and messages):
            break
        owner_review = review
        msg = dict(row)
        msg["simulated"] = bool(row["simulated"])
        start, previous = msg.pop("position"), msg.pop("takeaway")
        refs = references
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
            current = db.execute("SELECT id FROM org_projects WHERE assignment_id=%s", (msg["id"],)).fetchone()
            if current:
                msg["project_id"] = current[0]
            if current and current[0] not in requested:
                if len(requested) == MAX_PROJECTS:
                    break
                requested.append(current[0])
        if msg["reply_to"]:
            original = db.execute(f"""SELECT id,title,body FROM org_events e WHERE id=%s AND
                    (member_id=%s OR (%s AND member_id='owner' AND peer_id=%s AND kind='message'))
                    {org_chat.replay_filter(db)}""",
                    (msg["reply_to"],actor,msg["sender"]=="owner" and msg["kind"]=="message",actor)).fetchone()
            if original:
                msg["answers"] = dict(original)
        if start or position < len(refs):
            msg["batch"] = dict(start=start,through=position,total=len(refs),previous=previous or "")
        messages.append(msg)
        if position < len(refs):
            break

    if not reading and not requested:
        requested.extend(priorities[:MAX_PROJECTS])
    projects = org_projects.context(db, {"id":actor}, requested_id=requested or None)
    mine = [dict(row) for row in db.execute("""SELECT id,title,version,kind,ok FROM org_work WHERE member_id=%s
                                        ORDER BY id DESC LIMIT 5""",(actor,))]
    # Successors responsible for an active project need the actual evidence.
    # No private source code follows reassignment.
    related = []
    for project in projects:
        if actor in (project["manager_id"],project["lead_id"]):
            if project["work_id"]:
                related.append(project["work_id"])
    if mine and not items and not requested:
        related.insert(0,mine[0]["id"])
    for key in related:
        if key not in items:
            item = _item(db,actor,key)
            if item:
                length = len(compact(item).encode())
                if length <= remaining:
                    items[key] = item
                    remaining -= length
    held=org_review_links.hidden(db,org_review_links.work_events(db,set(items)))
    works=org_review_links.work_events(db,set(items))
    held={works[event] for event in held}
    for key in held:
        del items[key]
    if held:
        mine=[w for w in mine if w["id"] not in held]
        for msg in messages:
            if msg.get("work_id") in held:
                msg.update(title="Source on hold",body="This work needs a new source review.",work_id=None)
    # Match a brief to an exact version. An old handoff can still be useful
    # for comparison, but readers must be able to tell which one is current.
    linked = {}
    for project in projects:
        key = project["work_id"]
        if key in items:
            if items[key].get("stale_media"):
                items[key].setdefault("historical_for",[]).append(project["id"])
                continue
            items[key].setdefault("current_for",[]).append(project["id"])
            root = db.execute("SELECT root FROM org_work WHERE id=%s", (key,)).fetchone()[0]
            linked.setdefault(root,[]).append((key, project["id"]))
    if linked:
        for key, item in items.items():
            root = db.execute("SELECT root FROM org_work WHERE id=%s", (key,)).fetchone()[0]
            history = [pid for current,pid in linked.get(root,[]) if key != current]
            if history:
                item.setdefault("historical_for",[]).extend(history)
    work = {"mine":mine}
    if items:
        work["inspect"], *extra = items.values()
        if extra:
            work["also_attached"] = extra
    return messages, work, projects


def acknowledge(db, actor, context, report, *, decision=None, now=None, held=False):
    """Keep a rejected assignment and unanswered owner mail available for correction."""
    retry = None
    for msg in context["messages"]:
        if held and not msg.get("held_event") and msg.get("sender")=="owner" and msg["kind"] in ("message","decision","project"):
            if retry is None:
                retry=msg["id"]
            continue
        if msg.get("held_event") and now is not None:
            # Defer the exact unread material and its batch cursor. Recording
            # the redaction as a delivery would permanently lose this reply.
            db.execute("INSERT INTO org_held_events VALUES(%s,%s) ON CONFLICT(event_id) DO UPDATE SET recheck_at=excluded.recheck_at", (msg["id"],now+15))
            db.execute("UPDATE org_events SET unread=0 WHERE id=%s AND peer_id=%s", (msg["id"],actor))
            continue
        batch = msg.get("batch")
        if batch and batch["through"] < batch["total"]:
            db.execute("""INSERT INTO org_delivery(event_id,position,takeaway) VALUES(%s,%s,%s)
                          ON CONFLICT(event_id) DO UPDATE SET position=excluded.position,
                          takeaway=excluded.takeaway""", (msg["id"],batch["through"],report))
            continue
        db.execute("UPDATE org_events SET unread=0 WHERE id=%s AND peer_id=%s", (msg["id"],actor))
        db.execute("DELETE FROM org_delivery WHERE event_id=%s", (msg["id"],))
    return retry


def recent(db, actor, *, standup=False):
    """Source-bound updates belong in the reviewed project, never a raw replay.

    Filter before LIMIT so a run of handoffs does not displace unrelated work.
    The owner still has the complete, original event history.
    """
    from studio import org_chat, org_chat_cleanup
    # A group event can inherit the opening title even on a later, unrelated
    # post. Only group_chats has a checked current heading and its source.
    fields = "kind,title,substr(body,1,520) AS detail,created_at" if standup else (
              "kind,CASE WHEN kind='group' THEN coalesce(c.thread,'Group message') ELSE title END AS title,"
              "substr(body,1,400) AS body,peer_id,created_at")
    kinds = "kind IN ('progress','blocked','reading','waiting','owner')" if standup else "kind!='standup'"
    exclude = ""
    from studio import org_review_links
    if org_review_links.installed(db):
        exclude+=" AND NOT EXISTS (SELECT 1 FROM org_review_events WHERE event=e.id)"
    return [dict(r) for r in db.execute(f"""SELECT {fields} FROM org_events e
            LEFT JOIN org_chat_log c ON c.event_id=e.id
            WHERE e.member_id=%s AND {kinds} {exclude} {org_chat.replay_filter(db)}
            AND (c.thread IS NULL OR c.thread NOT LIKE 'trash:%%')
            AND e.id NOT IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))
            ORDER BY e.id DESC LIMIT %s""",
            (actor,compact(org_chat_cleanup.suppressed(db,"progress")),6 if standup else 5))]
