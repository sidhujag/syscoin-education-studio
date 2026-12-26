"""Historical attachment projection and current signed reply acknowledgement."""

import json

from .client_dialogue import REFERENCE


def _item(db, actor, key):
    row = db.execute("""SELECT w.id,w.member_id,w.title,w.kind,w.body,w.output,w.ok,w.version,
                        w.sources,w.story,w.source_code,w.input_data,w.reader,w.id IN (SELECT id FROM org_simulated_work) AS simulated
                        FROM org_work w JOIN org_members m ON m.id=w.member_id WHERE w.id=%s""", (key,)).fetchone()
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


def acknowledge(db, actor, message, now):
    """A current signed inbox receipt acknowledges exactly its original event."""
    db.execute("UPDATE org_events SET unread=0 WHERE id=%s AND peer_id=%s",(message["id"],actor))
    db.execute("DELETE FROM org_delivery WHERE event_id=%s",(message["id"],))
    if message["kind"]=="handoff" and message.get("reply_to") and message.get("body"):
        from . import org_replies
        org_replies.coaching_read(db,message["id"],at=now)
