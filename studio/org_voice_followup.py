"""Read and settle exact historical voice-referral receipts, never create new ones."""
from . import org_peer_access, org_store as store


SUBJECT = "Voice follow-up"


def answered(db, msg, sent, grant):
    """Link only a verified signed resource reply to the original private call."""
    if org_peer_access.installed(db, "org_voice_followups"):
        db.execute('UPDATE org_voice_followups SET answer=%s WHERE message=%s AND "grant"=%s AND answer IS NULL',
                   (sent, msg["id"], grant))


def annotate(db, items):
    """A real speech link, never the content or title of an ordinary owner DM."""
    candidates = {i["id"]:i for i in items if i["member_id"] == "owner"
                  and not i.get("held") and i["title"] == SUBJECT}
    if candidates and org_peer_access.installed(db, "org_voice_followups"):
        for (key,) in db.execute("""SELECT message FROM org_voice_followups
               WHERE message = ANY(%s)""", (list(candidates),)):
            candidates[key]["subject"] = SUBJECT


def hidden(db, now, ids):
    """Withdrawn source words also withhold the referral and any linked reply."""
    if not ids or not org_peer_access.installed(db, "org_voice_followups"):
        return set()
    refs = list(db.execute("""WITH requested(id) AS (SELECT unnest(%s::bigint[])),
        sources(id,message) AS (
            SELECT id,id FROM requested UNION ALL
            SELECT a.report,a.message FROM org_chat_answers a JOIN requested r ON a.report=r.id)
        SELECT s.id,f.note,n.withdrawn_at,n.superseded_by FROM sources s
        JOIN org_voice_followups f ON f.message=s.message JOIN org_notes n ON n.id=f.note""",
        (list(ids),)))
    return {key for key, note, removed, changed in refs if removed is not None or changed is not None}
