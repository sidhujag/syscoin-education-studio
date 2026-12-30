"""Explicit message amendments. Conversation text never grants fact authority."""
from . import org_store as store


def installed(db):
    return db.table_exists("org_chat_corrections")


def install(db):
    """Install immutable same-conversation authored amendment links."""
    db.execute("""CREATE TABLE IF NOT EXISTS org_chat_corrections(
        event BIGINT PRIMARY KEY REFERENCES org_events(id),
        target BIGINT NOT NULL UNIQUE REFERENCES org_events(id))""")


def add(db, now, actor, event, target):
    """Only an author can amend their earlier, available message in the same thread."""
    from . import org_chat, org_task_threads
    target=store.integer(target,1,event-1,"message")
    row=db.execute("""SELECT l.thread FROM org_events e JOIN org_chat_log l ON l.event_id=e.id
        JOIN org_chat_log n ON n.event_id=%s AND n.thread=l.thread
        JOIN org_events v ON v.id=n.event_id AND v.member_id=e.member_id
        WHERE e.id=%s AND e.member_id=%s AND l.inferred=0 AND n.inferred=0
          AND e.kind IN ('message','group','handoff','progress')
          AND v.kind IN ('message','group','handoff','progress')
          AND e.work_id IS NULL AND v.work_id IS NULL
          AND e.id NOT IN (SELECT id FROM org_simulated_events)
          AND v.id NOT IN (SELECT id FROM org_simulated_events)""",(event,target,actor)).fetchone()
    if not row or org_chat._held(db,now,[target]) or not org_task_threads._messages(db,now,actor,[target],history=True,wire=actor!="owner"):
        raise store.Conflict("Choose your own available message in this conversation.")
    if (db.table_exists("org_app_cards")
            and db.execute("SELECT 1 FROM org_app_cards WHERE event=%s",(target,)).fetchone()):
        raise store.Conflict("Use the card action to update a structured record.")
    thread=row[0]
    if thread.startswith("group:"):
        # A correction cannot reveal a message from before any current listener joined.
        from . import org_agent_chat, org_replies
        room=int(thread[6:])
        after=db.execute("SELECT coalesce(max(joined_after),0) FROM org_chat_members WHERE group_id=%s",(room,)).fetchone()[0]
        if org_agent_chat.native(db,room):
            if db.table_exists("org_people_channels"):
                after=max(after,db.execute("SELECT coalesce(max(joined_after),0) FROM org_people_channels WHERE group_id=%s",(room,)).fetchone()[0])
        if not org_replies.visible_parent(db,now,room,target,after):
            raise store.Conflict("Choose a message visible to the whole current audience.")
    if db.execute("SELECT 1 FROM org_chat_corrections WHERE target=%s",(target,)).fetchone():
        raise store.Conflict("Amend the latest message instead.")
    db.execute("INSERT INTO org_chat_corrections VALUES(%s,%s)",(event,target))


def pending_revision(db, thread, after, question, visit):
    """Newest edit rooted in the conversation available through this question."""
    if not installed(db):
        return
    # An edit may itself be edited. Each immutable link points to an earlier
    # event by the same author in the same thread, with at most one successor.
    audience = ""
    args = (thread, question, after, question)
    if visit:
        audience = """ AND EXISTS (SELECT 1 FROM org_meet_chat v
            WHERE v.message=c.target AND v.call=%s AND v.reference=%s)"""
        args += (visit["call"], visit["reference"])
    return db.execute("""WITH RECURSIVE edits(event) AS (
        SELECT c.event FROM org_chat_log l
        JOIN org_chat_corrections c ON c.event=l.event_id
        WHERE l.thread=%s AND l.event_id>%s AND c.target>%s AND c.target<=%s""" + audience + """
        UNION ALL
        SELECT c.event FROM edits e JOIN org_chat_corrections c ON c.target=e.event)
        SELECT max(event) FROM edits""", args).fetchone()[0]


def amendment(db, event):
    return installed(db) and db.execute(
        "SELECT target FROM org_chat_corrections WHERE event=%s",(event,)).fetchone()


def replaced(db, ids):
    if not ids or not installed(db):
        return set()
    return {r[0] for r in db.execute("""SELECT target FROM org_chat_corrections
        WHERE target IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))""",(store.compact(list(ids)),))}


def annotate(db, now, actor, items, *, task=False, committed=False, retain_authors=False, read=None,
             applicant=None):
    """Link visible corrections to readable messages or this placement's own acknowledged IDs."""
    from . import org_task_threads
    if not items or not installed(db):
        return
    ids={i["id"]:i for i in items}
    rows=list(db.execute("""SELECT event,target FROM org_chat_corrections WHERE
        event IN (SELECT value::bigint FROM jsonb_array_elements_text(%(ids)s::jsonb)) OR target IN (SELECT value::bigint FROM jsonb_array_elements_text(%(ids)s::jsonb))""",
        dict(ids=store.compact(list(ids)))))
    other={i for pair in rows for i in pair}
    # Recheck both ends under the same history rules as the page.
    # A former author's original must not become current again on replay.
    visible=(read(other) if read is not None else
        org_task_threads._messages(db,now,actor,other,history=None if task else True,
            wire=not task and actor!="owner",committed=committed,retain_authors=retain_authors))
    # A checked reply can make its question ineligible for history. A signed
    # replay can still identify the question this placement already answered.
    # Never reopen its text or infer prior knowledge from membership alone.
    answered=set()
    if applicant is not None and applicant["member"]==actor:
        hidden=[target for event,target in rows if event in ids and event in visible
                and target not in visible and target>applicant["placed_after"]]
        if hidden and db.table_exists("org_arrival_mail"):
            answered={row[0] for row in db.execute("""SELECT q.id FROM unnest(%s::bigint[]) q(id)
                JOIN org_arrival_mail m ON m.applicant=%s AND m.operation='reply:'||q.id::text
                JOIN org_events r ON r.id=m.event AND r.member_id=%s AND r.reply_to=q.id AND r.id>q.id""",
                (hidden,applicant["id"],actor))}
    for event,target in rows:
        # A retained original is not current authority even if the replacing
        # message later falls outside this particular reader's source ACL.
        # Never reveal the hidden replacement's identifier or body.
        if target in ids and target in visible and event not in visible:
            ids[target]["superseded"]=True
        if event in visible:
            if event in ids and (target in visible or target in answered):
                ids[event]["supersedes"]=target
            if target in ids and target in visible:
                ids[target]["superseded_by"]=event
