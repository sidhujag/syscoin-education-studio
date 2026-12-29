"""Current private dialogue admission and explicit replay isolation."""

from . import org_access, org_replies, org_store as store


def _active(db,actor):
    return bool(db.execute("""SELECT 1 FROM org_members WHERE id=%s AND active=1
        AND NOT EXISTS(SELECT 1 FROM org_reading WHERE member_id=%s)""",(actor,actor)).fetchone())


def _private(db,who,context):
    return (isinstance(context,dict) and isinstance(context.get("you"),dict)
            and context["you"].get("id")==who["id"]
            and not any(k in context for k in ("simulation","reading_project","group_review","group_id"))
            and not context.get("shared") and not context.get("public")
            and all(isinstance(context[k],dict) and context[k].get("source")=="Studio call"
                    for k in ("voice_request","voice_followup") if k in context)
            and org_access.private(context) and _active(db,who["id"]))


def worker_private(db,who,context,now):
    """A private worker reply needs a real outstanding DM or private call request."""
    if (not _private(db,who,context) or any(context.get(k) for k in
            ("open_checks","owner_followups","coaching_request","voice_followup","team_check"))):
        return False
    actor=who["id"]
    # A DM can take precedence over staff or room mail in the same packet.
    # Membership and previously seen posts alone do not change its audience.
    if any(p.get("body") and p.get("sender")!=actor
           for room in context.get("group_chats",()) for p in room.get("posts",())):
        return False
    # A fresh Start also carries the owner's routine control notice. It
    # neither authorizes a lookup nor adds another audience to a real DM.
    messages=[m for m in context.get("messages",())
              if m.get("sender")!="owner" or m.get("kind")!="control"]
    if voice:=context.get("voice_request"):
        from . import org_spoken
        if messages or not org_spoken.installed(db):
            return False
        return bool(db.execute("""SELECT 1 FROM org_voice_tools t JOIN org_calls c ON c.id=t.call
            JOIN org_notes n ON to_jsonb(n.id)=t.result::jsonb->'note'
            WHERE c.actor=%s AND c.channel='Studio call' AND c.room='' AND n.member_id=c.actor
            AND n.id=%s AND n.body=%s AND n.created_at<=%s AND n.withdrawn_at IS NULL
            AND n.superseded_by IS NULL AND t.result::jsonb->'work' IN ('true'::jsonb,'1'::jsonb) AND t.seen_turn IS NULL""",
            (actor,voice.get("note"),voice.get("request"),now)).fetchone())
    ids=[m["id"] for m in messages if type(m.get("id")) is int and m.get("sender")=="owner"
         and m.get("kind") in ("message","decision") and m.get("body")
         and not m.get("held_event") and not m.get("simulated")]
    if not ids or len(ids)!=len(messages):
        return False
    return db.execute("""SELECT count(*) FROM org_events e JOIN org_chat_log l ON l.event_id=e.id
        WHERE e.id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb)) AND e.member_id='owner' AND e.peer_id=%s
        AND e.kind IN ('message','decision') AND e.unread=1 AND e.created_at<=%s
        AND l.thread=%s AND l.inferred=0 AND e.id NOT IN (SELECT id FROM org_simulated_events)""",
        (store.compact(ids),actor,now,"dm:"+actor)).fetchone()[0]==len(ids)


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_private_exchanges(
        event BIGINT PRIMARY KEY REFERENCES org_events(id))""")


def isolate(db,report,context):
    """Keep private directory traffic out of future model-facing history."""
    keys=[report,*org_replies.questions(context)]
    db.executemany("INSERT INTO org_private_exchanges VALUES(%s) ON CONFLICT(event) DO NOTHING",((key,) for key in keys))
