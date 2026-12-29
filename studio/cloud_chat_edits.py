"""Owner display of immutable text edits. Raw events and paging stay in chat order."""
from . import org_chat_sources, org_task_threads


# Bound expansion across one page. An incomplete chain must never supply a
# supposedly current body. The ordinary, individually authorized links remain.
_MAX_LINKS = 1024
_ATTACHMENTS = {"org_app_cards":"event", "studio_media":"event_id", "org_private_media":"event",
                "org_channel_previews":"event", "org_meet_chat":"message", "org_voice_followups":"message"}


def _plain(db, thread, ids):
    """Use the same durable source markers before the first edit and on every version."""
    if not ids:
        return {}
    tables = org_task_threads._tables(db,_ATTACHMENTS)
    exclusions = "".join(f" AND NOT EXISTS (SELECT 1 FROM {table} WHERE {key}=e.id)"
                         for table,key in _ATTACHMENTS.items() if table in tables)
    return dict(db.execute("""SELECT e.id,e.reply_to FROM org_events e
        WHERE e.id=ANY(%s::bigint[]) AND e.member_id='owner' AND e.kind=%s AND e.work_id IS NULL"""+exclusions,
        (list(ids),"message" if thread.startswith("dm:") else "group")))


def _discussion_edits(db, discussion, roots):
    """Include edits of off-page replies when counting the selected discussions."""
    if not roots:
        return {}
    if discussion.fast:
        rows = db.execute("""SELECT c.event,p.root FROM org_chat_corrections c
            JOIN org_discussion_posts p ON p.event=c.event
            JOIN org_events e ON e.id=c.event AND e.member_id='owner' AND e.reply_to=c.target
            WHERE p.thread=%s AND p.root=ANY(%s::bigint[]) LIMIT %s""",
            (discussion.thread,list(roots),_MAX_LINKS+1))
        return dict(rows)
    # After a move, reuse the page's reconstructed roots. Never scan the room
    # again or consult a dirty index to infer the edited post's discussion.
    rows = list(db.execute("""SELECT c.event FROM org_chat_corrections c
        JOIN org_events e ON e.id=c.event AND e.member_id='owner' AND e.reply_to=c.target
        JOIN org_chat_log l ON l.event_id=c.event WHERE l.thread=%s LIMIT %s""",
        (discussion.thread,_MAX_LINKS+1)))
    if len(rows)>_MAX_LINKS:
        return None
    return {event:discussion.roots[event] for event, in rows if discussion.roots.get(event) in roots}


def _chains(db, now, thread, seeds):
    # Walk both unique indexes. UNION shares work between versions on the
    # same page, including when the only visible row is a middle version.
    previous = dict(db.execute("""WITH RECURSIVE links(event,target) AS (
        SELECT event,target FROM org_chat_corrections
        WHERE event=ANY(%(ids)s::bigint[]) OR target=ANY(%(ids)s::bigint[])
        UNION
        SELECT c.event,c.target FROM links l CROSS JOIN LATERAL (
            SELECT event,target FROM org_chat_corrections WHERE target=l.event
            UNION ALL
            SELECT event,target FROM org_chat_corrections WHERE event=l.target
        ) c)
        SELECT event,target FROM links LIMIT %(limit)s""",dict(ids=list(seeds),limit=_MAX_LINKS+1)))
    if not previous or len(previous)>_MAX_LINKS:
        return
    following = {parent:child for child,parent in previous.items()}
    ids = previous.keys() | following.keys()
    # Reuse the exact owner source checks behind the single-hop annotations.
    # Reject the entire chain for a missing endpoint, even one outside the page.
    readable = org_task_threads._messages(db,now,"owner",ids,history=True)
    plain = _plain(db,thread,readable)
    for original in following.keys()-previous.keys():
        chain = [original]
        while chain[-1] in following:
            chain.append(following[chain[-1]])
        if any(key not in plain or readable[key]["thread"]!=thread for key in chain):
            continue
        if any(child<=parent or plain[child]!=parent for parent,child in zip(chain,chain[1:])):
            continue
        last = readable[chain[-1]]
        yield chain,dict(original=original,current=last["id"],body=last["body"],
                         created_at=last["created_at"],previous=chain[-2])


def annotate(db, now, thread, items, discussion):
    """Decorate owner chat pages only. Never change an event or a quoted source."""
    seeds = {r["id"] for r in items if r["member_id"]=="owner" and
             (r.get("supersedes") or r.get("superseded_by"))}
    # A removed attachment or unavailable card may leave no visible decoration.
    # Return only a veto, never the hidden source's identity or type.
    single = {r["id"]:r for r in items if r["member_id"]=="owner" and r["kind"] in ("message","group")
              and r["id"] not in seeds and not any(r.get(k) for k in ("held","inferred","simulated","superseded"))}
    for key in single.keys()-_plain(db,thread,single).keys():
        single[key]["editable"] = False
    roots = {r["discussion"]["root"]:r["discussion"] for r in items if "discussion" in r}
    if not roots and not seeds:
        return
    if not org_chat_sources.installed(db) or not seeds and not db.execute(
            "SELECT 1 FROM org_chat_corrections LIMIT 1").fetchone():
        return
    replies = _discussion_edits(db,discussion,roots)
    if replies is None or len(replies)>_MAX_LINKS or not (seeds or replies):
        return
    edits = {}
    for chain,edit in _chains(db,now,thread,seeds | replies.keys()):
        edits.update(dict.fromkeys(chain,edit))
        if edit["original"] in roots:
            roots[edit["original"]]["body"] = edit["body"][:150]
        for event in chain[1:]:
            if event in replies:
                # Latest activity and faces can reflect an edit. Keep those
                # distinguishable from the count of actual discussion replies.
                info = roots[replies[event]]
                info["count"] -= 1
                info["edited"] = True
    for row in items:
        if row["id"] in edits:
            row["edit"] = edits[row["id"]]
        if "discussion" in row and not row["discussion"]["count"]:
            del row["discussion"]
