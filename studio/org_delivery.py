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
                        w.sources,w.story,w.source_code,w.input_data,w.reader,w.id IN (SELECT id FROM org_simulated_work) AS simulated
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
    if item["story"] and not item["simulated"]:
        from . import org_storyboard
        item.update(org_storyboard.review_flags(db,key))
        if actor!=item["member_id"] and (excerpts:=org_storyboard.evidence(item["sources"])):
            item["media_evidence"]=excerpts
    return item


def _references(message):
    # Only owners can explicitly share by ID. References in colleague prose
    # are not grants to see arbitrary work.
    if message["sender"]=="owner" and message.get("kind")=="decision":
        # The decision belongs only to the original revision. Other IDs in
        # the answer can be comparisons, never additional attachments.
        return [("work",message["work_id"])] if message.get("work_id") else []
    if message["sender"] == "owner" and message.get("kind")!="project":
        return list(dict.fromkeys((kind.lower(), int(key)) for kind,key in REFERENCE.findall(message["body"])))
    if message.get("work_id"):
        return [("work",message["work_id"])]
    return []


def _review_items(db, actor, refs, items, remaining):
    """Reserve both sides of a brief before adding optional personal material.

    Code and its input are available only to their author. When adding them
    would leave the other revision behind, keep the complete review text,
    results and sources. The original code remains in the private gallery.
    """
    revisions = {i:items.get(i) or _item(db, actor, i) for i in refs}
    if not all(revisions.values()):
        return remaining
    available = remaining + sum(len(compact(items[i]).encode()) for i in revisions if i in items)
    size = sum(len(compact(w).encode()) for w in revisions.values())
    if size > available:
        revisions = {i:{k:v for k,v in w.items() if k not in ("code","input")} for i,w in revisions.items()}
        size = sum(len(compact(w).encode()) for w in revisions.values())
    if size <= available:
        items.update(revisions)
        return available - size
    return remaining


def packet(db, actor, *, now=None, media=None, reading=None, priorities=()):
    from . import org_chat, org_coordination, org_projects, org_review_links

    rows = db.execute(f"""SELECT e.id,e.member_id AS sender,e.kind,e.title,e.body,e.created_at,e.work_id,
                e.reply_to,e.id IN (SELECT id FROM org_simulated_events) AS simulated,
                COALESCE(d.position,0) AS position,d.takeaway
          FROM org_events e LEFT JOIN org_members m ON e.member_id=m.id
          LEFT JOIN org_delivery d ON d.event_id=e.id
          WHERE e.peer_id=? AND e.unread=1 AND NOT {org_review_links.unavailable(db)}
            AND (? IS NULL OR e.id=(SELECT assignment_id FROM org_projects WHERE id=?))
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
    studio = org_coordination.integrated(db)
    assigned, focus = False, set()
    owner_review = False
    for row in rows:
        row = dict(row)
        work = row["work_id"]
        if work and row["kind"] in ("handoff","project"):
            if row["kind"]=="handoff":
                confirmed = org_projects.pinned(db,"handoff",row["id"],work)
            else:
                assignment = db.execute("SELECT id FROM org_projects WHERE assignment_id=?",(row["id"],)).fetchone()
                confirmed = assignment and org_projects.confirmed(db,assignment[0],work)
            if not confirmed:
                # Retain the original receipt on disk. The legacy auto-prefix
                # must not become an instruction to fetch the unverified work.
                row.update(work_id=None,unconfirmed_work=True)
                if row["kind"]=="handoff":
                    row["body"] = row["body"].removeprefix(f"Work #{work}\n")
        references = _references(row)
        if studio:
            # An explicit owner review and an incoming project assignment
            # must never consume one another's material or delivery cursor.
            review = row["sender"]=="owner" and row["kind"]!="project" and bool(references)
            if owner_review or (review and messages):
                break
            owner_review = review
            assignment = row["kind"]=="project" and db.execute("""SELECT p.id,b.source_id FROM org_projects p
                    JOIN org_briefs_workflow b ON b.project_id=p.id WHERE p.assignment_id=?""", (row["id"],)).fetchone()
            if assignment and assigned:
                continue
            # An unrelated checked investigation cannot become a second
            # dependency of this submission merely by sharing an inbox.
            origins = {r[0] for r in db.execute("""SELECT project_id FROM org_brief_links
                    WHERE family='event' AND ref=?""", (row["id"],))}
            if owner_review:
                origins.update(key for kind,key in references if kind=="project")
                work_ids = [key for kind,key in references if kind=="work"]
                if work_ids:
                    origins.update(r[0] for r in db.execute("""SELECT DISTINCT project_id
                          FROM org_brief_links WHERE family='work'
                          AND ref IN (SELECT value FROM json_each(?))""",(compact(work_ids),)))
            if assignment:
                # An unsourced brief is its own assignment too. Combining it
                # with a reply to a different brief would tie their outcomes.
                origins.add(assignment["id"])
            if focus and origins and origins!=focus:
                continue
            if assignment:
                assigned = True
            focus.update(origins)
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
            current = db.execute("SELECT id FROM org_projects WHERE assignment_id=?", (msg["id"],)).fetchone()
            if current:
                msg["project_id"] = current[0]
            if current and current[0] not in requested:
                if len(requested) == MAX_PROJECTS:
                    break
                requested.append(current[0])
        if msg["reply_to"]:
            original = db.execute(f"""SELECT id,title,body FROM org_events e WHERE id=? AND
                    (member_id=? OR (? AND member_id='owner' AND peer_id=? AND kind='message'))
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
    if studio and projects:
        # Pick just the invited source. Without a direct invitation, use
        # the first open brief in priority order. Keep ordinary work and
        # explicit owner comparisons visible, never attach a second packet
        # for unrelated queue entries.
        # While responding to one invitation, do not let another manual
        # brief on the board acquire a veto over the new delegation.
        linked = {p["id"] for p in projects if (b:=org_coordination.brief(db,p["id"]))
                  and (b["source_id"] or focus)}
        if linked:
            if not focus:
                focus.update(linked.intersection(requested))
            if not focus and not assigned:
                focus.update([next((p["id"] for p in projects if p["id"] in linked),None)])
            projects = [p for p in projects if p["id"] not in linked or p["id"] in focus]
    mine = [dict(row) for row in db.execute("""SELECT id,title,version,kind,ok FROM org_work WHERE member_id=?
                                        ORDER BY id DESC LIMIT 5""",(actor,))]
    # Successors responsible for an active project need the actual evidence.
    # No private source code follows reassignment.
    related = []
    for project in projects:
        if actor in (project["manager_id"],project["lead_id"]):
            if project["work_id"]:
                related.append(project["work_id"])
            brief = org_coordination.brief(db,project["id"]) if studio else None
            if brief and brief["phase"] not in org_coordination.CLOSED:
                refs = org_coordination.work_refs(brief)
                remaining = _review_items(db, actor, refs, items, remaining)
                if brief["phase"]=="engineering" and actor==brief["lead_id"]:
                    # Offer only the author's latest failed attempt for this
                    # assignment. Required evidence keeps priority above it.
                    attempt = db.execute("""SELECT w.id FROM org_brief_links l JOIN org_work w ON w.id=l.ref
                             WHERE l.family=? AND l.project_id=? AND w.member_id=? AND w.ok=0
                             ORDER BY w.id DESC LIMIT 1""",
                             ("calculation:"+str(brief["revision"]),project["id"],actor)).fetchone()
                    if attempt:
                        related.append(attempt[0])
    if mine and not items and not focus:
        # An unrelated, code-heavy personal revision must never displace a
        # requested brief. Preserve the existing order for ordinary work.
        if not (studio and any(org_coordination.brief(db,p["id"]) for p in projects)):
            related.insert(0, mine[0]["id"])
    for key in related:
        if key not in items:
            item = _item(db,actor,key)
            if item:
                length = len(compact(item).encode())
                if length <= remaining:
                    items[key] = item
                    remaining -= length
    if studio:
        import time
        held = org_coordination.withheld(db,now if now is not None else int(time.time()),set(items))
        for key in held:
            del items[key]
        if held:
            mine = [w for w in mine if w["id"] not in held]
            for msg in messages:
                if msg.get("work_id") in held:
                    msg.update(title="Source on hold", body="This work needs a new source review.", work_id=None)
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
            root = db.execute("SELECT root FROM org_work WHERE id=?", (key,)).fetchone()[0]
            linked.setdefault(root,[]).append((key, project["id"]))
    if linked:
        for key, item in items.items():
            root = db.execute("SELECT root FROM org_work WHERE id=?", (key,)).fetchone()[0]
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
    briefs = {b["project_id"]: b for b in context.get("studio", {}).get("briefs", ())}
    for msg in context["messages"]:
        item = briefs.get(msg.get("project_id"))
        # A discarded report cannot answer the owner or complete an assignment.
        # Keep the offered assignment even if the lead picked the wrong ID.
        if held and not msg.get("held_event") and ((item and not item.get("issue")) or
                (msg.get("sender") == "owner" and msg["kind"] in ("message","decision"))):
            if item or retry is None:
                retry = msg["id"]
            continue
        # A turn can intentionally prioritize a different card. Preserve the
        # first invitation until there is room for its own response.
        if item and (item.get("issue") == "deferred" or
                     (decision and decision.get("action") and decision["id"] != item["project_id"])):
            continue
        if item and item.get("issue") == "source" and now is not None:
            # This turn received a redacted notification. Re-offer that exact
            # assignment only if its checked source becomes usable again.
            db.execute("""UPDATE org_briefs_workflow SET recheck_at=?
                          WHERE project_id=?""", (now+15, item["project_id"]))
        if msg.get("held_event") and now is not None:
            # Defer the exact unread material and its batch cursor. Recording
            # the redaction as a delivery would permanently lose this reply.
            db.execute("INSERT OR REPLACE INTO org_held_events VALUES(?,?)", (msg["id"],now+15))
            db.execute("UPDATE org_events SET unread=0 WHERE id=? AND peer_id=?", (msg["id"],actor))
            continue
        batch = msg.get("batch")
        if batch and batch["through"] < batch["total"]:
            db.execute("""INSERT INTO org_delivery(event_id,position,takeaway) VALUES(?,?,?)
                          ON CONFLICT(event_id) DO UPDATE SET position=excluded.position,
                          takeaway=excluded.takeaway""", (msg["id"],batch["through"],report))
            continue
        db.execute("UPDATE org_events SET unread=0 WHERE id=? AND peer_id=?", (msg["id"],actor))
        db.execute("DELETE FROM org_delivery WHERE event_id=?", (msg["id"],))
        if (msg.get("kind")=="handoff" and msg.get("reply_to") and msg.get("body")
                and not msg.get("held_event") and now is not None):
            from . import org_replies
            org_replies.coaching_read(db,msg["id"],at=now)
    return retry
