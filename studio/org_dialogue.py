"""Read a member's own delivered chat history without changing any cursors.

These are private excerpts, never assignments, work grants or a new audience.
Keep the original rows for revalidation if an excerpt is used on a turn.
"""
from heapq import merge
from itertools import islice

from . import org_conversation, org_chat, org_coordination, org_delivery, org_meet_history, org_readers, org_store

_WINDOW = 64


def _channel(row, actor):
    sender, peer, kind = row["member_id"], row["peer_id"], row["kind"]
    if row["group_id"] is not None:
        return "group chat" if kind=="group" and peer is None else None
    if row["thread"]=="dm:"+actor:
        if sender==actor and peer=="owner" and kind=="owner_update":
            return "owner DM"
        if sender=="owner" and peer==actor and kind in ("message","decision"):
            return "owner DM"
        if sender==actor and peer is None and (kind=="owner" or (kind in ("progress","blocked","waiting") and row["answered"])):
            return "owner DM"
    if peer and sender!=peer and kind in ("handoff","coach","recognize") and row["thread"]==org_chat.pair(sender,peer):
        return "member DM"


def _eligible(db, actor, now, ids=None, *, direct=False, pending=False):
    who = db.execute("SELECT parent_id,sector,rank FROM org_members WHERE id=%s AND active=1",(actor,)).fetchone()
    if not who:
        return
    reader = db.execute("SELECT 1 FROM org_reading WHERE member_id=%s",(actor,)).fetchone() is not None
    # A new join starts a new visibility interval. An author's own posts are
    # known immediately, even while other incoming mail waits for a turn.
    from . import org_review_links
    restrictions = " AND NOT "+org_review_links.unavailable(db)+org_chat.replay_filter(db)
    if org_coordination.integrated(db):
        # A checked project stays within its original lineage and review flow,
        # even if currently available. Recall never imports its dependencies.
        restrictions += """ AND NOT EXISTS (SELECT 1 FROM org_brief_links b
                                  WHERE b.family='event' AND b.ref=e.id)
                          AND NOT EXISTS (SELECT 1 FROM org_held_events h WHERE h.event_id=e.id)"""
    # Drive each cursor by its existing descending index. Sorting all visible
    # events together would visit the entire history before yielding one row.
    def stream(source,scope,order="e.id",*,group=None,revision=None,**params):
        exact = f" AND {order} IN (SELECT value::bigint FROM jsonb_array_elements_text(%(ids)s::jsonb))" if ids is not None else ""
        query=f"""SELECT e.id,e.member_id,e.peer_id,e.kind,e.created_at,e.title,e.body,e.reply_to,
               l.thread,%(group_id)s::bigint AS group_id,%(revision)s::bigint AS revision,
               m.name AS author_name,recipient.name AS recipient_name,
               e.id IN (SELECT id FROM org_simulated_events) AS simulated,
               EXISTS(SELECT 1 FROM org_chat_answers a WHERE a.report=e.id AND (
                      SELECT q.member_id='owner' AND q.peer_id=%(actor)s
                        AND q.kind IN ('message','decision')
                      FROM org_events q WHERE q.id=a.message)) AS answered
            FROM {source}
              LEFT JOIN org_members m ON m.id=e.member_id
              LEFT JOIN org_members recipient ON recipient.id=e.peer_id
            WHERE {scope} {exact} AND l.inferred=0 AND e.work_id IS NULL
              AND (m.id IS NOT NULL OR e.member_id='owner') AND e.created_at BETWEEN 1 AND %(now)s
              AND length(e.body) BETWEEN 1 AND 1200 {restrictions}"""
        values=dict(actor=actor,now=now,ids=org_store.compact(ids),
                    direct=direct,pending=pending,group_id=group,revision=revision,**params)
        ordering=f" ORDER BY {order} DESC"
        if ids is not None:
            return db.execute(query+ordering,values)
        # A regular PG result materializes its complete statement. Read one
        # indexed batch from each stream, then continue on its own exact key
        # only if merge and the eligibility checks actually consume that batch.
        # This is not the visible limit: hidden rows can span arbitrarily many
        # batches, while exact-ID revalidation above retains its old query.
        values["batch"]=_WINDOW
        first=list(db.execute(query+ordering+" LIMIT %(batch)s",values))
        def batches(page):
            while page:
                yield from page
                if len(page)<_WINDOW:
                    return
                before=page[-1]["id"]
                # e.id and l.event_id are the same unique joined event ID.
                page=list(db.execute(query+f" AND {order}<%(before)s"+ordering+" LIMIT %(batch)s",
                                     dict(values,before=before)))
        return batches(first)

    private="org_events e JOIN org_chat_log l ON l.event_id=e.id"
    streams=[stream(private,"e.member_id=%(actor)s AND e.kind!='group'"),
             stream(private,"""e.peer_id=%(actor)s AND e.member_id!=%(actor)s AND e.kind!='group'
                AND (e.unread=0 OR (%(direct)s AND e.member_id='owner' AND e.kind IN ('message','decision')))""")]
    for group in db.execute("""SELECT g.id,g.revision,g.created_at,c.joined_after,c.seen FROM org_chat_members c
            JOIN org_chat_groups g ON g.id=c.group_id WHERE c.member_id=%s""",(actor,)):
        streams.append(stream("org_chat_log l JOIN org_events e ON e.id=l.event_id",
            """l.thread=%(thread)s AND l.event_id>%(joined)s AND e.created_at>=%(created)s
               AND (l.event_id<=%(seen)s OR e.member_id=%(actor)s OR %(pending)s)""","l.event_id",
            group=group["id"],revision=group["revision"],thread="group:"+str(group["id"]),
            joined=group["joined_after"],seen=group["seen"],created=group["created_at"]))
    # Apply the limit after every SQL and text filter, not before them.
    for row in merge(*streams,key=lambda r:r["id"],reverse=True):
        via = _channel(row,actor)
        body = row["body"]
        if (not via or org_delivery.REFERENCE.search(body) or org_conversation.confidential(body)
                or not org_meet_history._safe(body)):
            continue
        own = row["member_id"]==actor
        if reader:
            # Match the private exercise. No coaching, roster, organizational
            # framing, testimonials or hidden instructions in a message title.
            if via=="member DM" and (row["kind"]!="handoff" or
                    (row["peer_id"] if own else row["member_id"])!=who["parent_id"]):
                continue
            if not org_readers._neutral(body) or (via!="group chat" and row["title"] and not org_readers._neutral(row["title"])):
                continue
        item = dict(id=row["id"],at=row["created_at"],via=via,text=body,
                    sender="you" if own else "participant" if reader else row["member_id"])
        if row["reply_to"] and row["reply_to"]<row["id"]:
            item["reply_to"]=row["reply_to"]
        if row["simulated"] and not reader:
            item["simulated"] = True
        if via=="member DM" and not reader:
            # Both ends label the other person, even for two outgoing messages
            # sent on the same turn. Never substitute a successor by role.
            item["peer_id"] = row["peer_id"] if own else row["member_id"]
            item["peer_name"] = row["recipient_name"] if own else row["author_name"]
        if row["group_id"] is not None:
            item.update(group_id=row["group_id"],revision=row["revision"])
            if not reader and row["author_name"]:
                item["sender_name"] = row["author_name"]
        yield item


def _read(db, actor, now, ids=None, *, direct=False):
    records=_eligible(db,actor,now,ids,direct=direct)
    items=list(islice(records,_WINDOW)) if ids is None else list(records)
    # Fetch only original, visible sources in this member's current interval.
    # Never copy a quote into another message, or recursively expand a chain.
    targets={item["reply_to"] for item in items if item.get("reply_to")}
    parents={row["id"]:row for row in _eligible(db,actor,now,sorted(targets),direct=direct)} if targets else {}
    for item in items:
        ref=parents.get(item.get("reply_to"))
        if ref and all(ref.get(k)==item.get(k) for k in ("via","group_id","peer_id")):
            item["reply"]={k:ref[k] for k in ("sender","sender_name","simulated","at") if k in ref}
            item["reply"]["text"]=ref["text"][:260]
        yield item


def amended(db, actor, now, cursor, sources):
    if not sources:
        return False
    rows=db.execute("""SELECT id FROM org_events WHERE id>%s AND member_id!=%s
        AND reply_to IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))""",
        (cursor,actor,org_store.compact(sorted(sources))))
    ids=[r[0] for r in rows]
    return bool(ids) and any(_eligible(db,actor,now,ids,direct=True,pending=True))


def rows(db, member_id, now, *, direct=False):
    """Up to 64 most recent eligible events, newest first."""
    return list(_read(db,member_id,now,direct=direct))


def current(db, member_id, items, now):
    """Recheck the selected events and membership, even after the history window moves."""
    if not items:
        return True
    ids = [item["id"] for item in items]
    eligible = {item["id"]:item for item in _read(db,member_id,now,ids)}
    return all(eligible.get(item["id"])==item for item in items)
