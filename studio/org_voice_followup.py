"""Read and settle exact historical voice-referral receipts, never create new ones."""
from . import org_lineage, org_peer_access, org_store as store


SUBJECT = "Voice follow-up"


def answered(db, msg, sent, grant):
    """Link only a verified signed resource reply to the original private call."""
    if org_peer_access.installed(db, "org_voice_followups"):
        db.execute("UPDATE org_voice_followups SET answer=? WHERE message=? AND grant=? AND answer IS NULL",
                   (sent, msg["id"], grant))


def current_sources(db, call, now, approved):
    """Reopen just the originally attested owner DMs, independent of newer topics."""
    from . import agent_memory, org_agent_history
    if call["room"] or not approved:
        return {}
    try:
        actor = call["actor"]
        ids = [int(key) for key in approved]
        items = org_agent_history.sources(db, now, actor, call["dm_cursor"], ids)
        return {str(item["id"]):approved[str(item["id"])] for item in items
                if item["sender"]=="owner" and item["thread"]=="dm:"+actor
                and approved.get(str(item["id"]))==agent_memory.stamp(item)}
    except Exception:
        # Optional memory cannot interrupt an otherwise valid voice call.
        return {}


def annotate(db, items):
    """A real speech link, never the content or title of an ordinary owner DM."""
    candidates = {i["id"]:i for i in items if i["member_id"] == "owner"
                  and not i.get("held") and i["title"] == SUBJECT}
    if candidates and org_peer_access.installed(db, "org_voice_followups"):
        for (key,) in db.execute("""SELECT message FROM org_voice_followups
               WHERE message IN (SELECT value FROM json_each(?))""", (store.compact(list(candidates)),)):
            candidates[key]["subject"] = SUBJECT


def hidden(db, now, ids):
    """Withdrawn source words also withhold the referral and any linked reply."""
    if not ids or not org_peer_access.installed(db, "org_voice_followups"):
        return set()
    refs = list(db.execute("""WITH requested(id) AS (SELECT value FROM json_each(?)),
        sources(id,message) AS (
            SELECT id,id FROM requested UNION ALL
            SELECT a.report,a.message FROM org_chat_answers a JOIN requested r ON a.report=r.id)
        SELECT s.id,f.note,n.withdrawn_at,n.superseded_by FROM sources s
        JOIN org_voice_followups f ON f.message=s.message JOIN org_notes n ON n.id=f.note""",
        (store.compact(list(ids)),)))
    held = org_lineage.Inputs().filter(db, now, "note", [r[1] for r in refs]) if refs else set()
    return {key for key, note, removed, changed in refs if note in held or removed is not None or changed is not None}
