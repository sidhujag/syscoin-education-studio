"""Read a member's own delivered chat history without changing any cursors.

These are private excerpts, never assignments, work grants or a new audience.
Keep the original rows for revalidation if an excerpt is used on a turn.
"""
from itertools import islice

from . import org_aster_context, org_chat, org_coordination, org_delivery, org_meet_history, org_readers, org_store


def _channel(row, actor):
    sender, peer, kind = row["member_id"], row["peer_id"], row["kind"]
    if row["group_id"] is not None:
        return "group chat" if kind=="group" and peer is None else None
    if row["thread"]=="dm:"+actor:
        if sender=="owner" and peer==actor and kind in ("message","decision"):
            return "owner DM"
        if sender==actor and peer is None and (kind=="owner" or (kind in ("progress","blocked","waiting") and row["answered"])):
            return "owner DM"
    if peer and sender!=peer and kind in ("handoff","coach","recognize") and row["thread"]==org_chat.pair(sender,peer):
        return "member DM"


def _read(db, actor, now, ids=None):
    who = db.execute("SELECT parent_id,sector,rank FROM org_members WHERE id=? AND active",(actor,)).fetchone()
    if not who:
        return
    reader = who["sector"]=="community" and who["rank"]=="staff"
    # A new join starts a new visibility interval. An author's own posts are
    # known immediately, even while other incoming mail waits for a turn.
    restrictions = ""
    if org_coordination.integrated(db):
        # A checked project stays within its original lineage and review flow,
        # even if currently available. Recall never imports its dependencies.
        restrictions = """AND NOT EXISTS (SELECT 1 FROM org_brief_links b
                                  WHERE b.family='event' AND b.ref=e.id)
                          AND NOT EXISTS (SELECT 1 FROM org_held_events h WHERE h.event_id=e.id)"""
    if ids is not None:
        restrictions += " AND e.id IN (SELECT value FROM json_each(:ids))"
    records = db.execute(f"""WITH visible(id,group_id,revision) AS (
            SELECT id,NULL,NULL FROM org_events WHERE kind!='group'
              AND (member_id=:actor OR (peer_id=:actor AND unread=0))
            UNION ALL
            SELECT l.event_id,g.id,g.revision FROM org_chat_members c
              JOIN org_chat_groups g ON g.id=c.group_id
              JOIN org_chat_log l ON l.thread='group:'||g.id
              JOIN org_events p ON p.id=l.event_id
              WHERE c.member_id=:actor AND l.event_id>c.joined_after AND p.created_at>=g.created_at
                AND (l.event_id<=c.seen OR p.member_id=:actor))
        SELECT e.id,e.member_id,e.peer_id,e.kind,e.created_at,e.title,e.body,l.thread,v.group_id,v.revision,
               m.name AS author_name,recipient.name AS recipient_name,
               m.sector='community' AND m.rank='staff' AS simulated,
               EXISTS(SELECT 1 FROM org_chat_answers a JOIN org_events q ON q.id=a.message
                      WHERE a.report=e.id AND q.member_id='owner' AND q.peer_id=:actor
                      AND q.kind IN ('message','decision')) AS answered
        FROM visible v JOIN org_events e ON e.id=v.id JOIN org_chat_log l ON l.event_id=e.id
          LEFT JOIN org_members m ON m.id=e.member_id
          LEFT JOIN org_members recipient ON recipient.id=e.peer_id
        WHERE l.inferred=0 AND e.work_id IS NULL AND (m.id IS NOT NULL OR e.member_id='owner')
          AND e.created_at BETWEEN 1 AND :now AND length(e.body) BETWEEN 1 AND 1200 {restrictions}
        ORDER BY e.id DESC""",dict(actor=actor,now=now,ids=org_store.compact(ids)))
    for row in records:
        via = _channel(row,actor)
        body = row["body"]
        if (not via or org_delivery.REFERENCE.search(body) or org_aster_context.confidential(body)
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


def rows(db, member_id, now):
    """Up to 64 most recent eligible events, newest first."""
    return list(islice(_read(db,member_id,now),64))


def current(db, member_id, items, now):
    """Recheck the selected events and membership, even after the history window moves."""
    if not items:
        return True
    ids = [item["id"] for item in items]
    eligible = {item["id"]:item for item in _read(db,member_id,now,ids)}
    return all(eligible.get(item["id"])==item for item in items)
