"""A verified participant can write only in their current group, never as the owner."""
import json
import re

from . import org_chat, org_groups, org_people, org_replies, org_store as store
from .agent_store import digest
from .client_dialogue import mail_text


class AudienceChanged(store.Conflict):
    """The request has no receipt and its audience is out of date."""

    def __init__(self):
        super().__init__("Membership changed. Check the recipients and try again.")


def current(db, actor, event):
    """A removed participant's old request cannot wake a responder on re-entry."""
    return org_people._installed(db) and db.execute("""SELECT 1 FROM org_chat_log l
        JOIN org_people_channels c ON l.thread='group:'||c.group_id
        WHERE l.event_id=%s AND c.person=%s AND c.joined_after<l.event_id""", (event, actor)).fetchone()


def current_many(db, requests):
    """Resolve exact current human stays for an already selected route page."""
    # Keep each event's existence check together; joining its actor to every
    # current room first can repeat the event lookup for unrelated stays.
    if not requests or not org_people._installed(db):
        return set()
    keys=sorted(set(requests))
    found=set()
    for start in range(0,len(keys),256):
        wanted=store.compact([dict(event=event,actor=actor) for event,actor in keys[start:start+256]])
        found.update((row[0],row[1]) for row in db.execute("""SELECT p.event,p.actor
            FROM jsonb_to_recordset(%s::jsonb) p(event bigint,actor text)
            JOIN LATERAL (SELECT 1 FROM org_chat_log l
                JOIN org_people_channels c ON l.thread='group:'||c.group_id
                WHERE l.event_id=p.event AND c.person=p.actor
                    AND c.joined_after<l.event_id LIMIT 1) stay ON TRUE""",(wanted,)))
    return found


def subject(db, actor):
    name = org_people.names(db, [actor]).get(actor)
    if not name:
        raise store.Conflict("Check the current group participants.")
    return "Human participant: " + name


def install(db):
    """Install exact verified-person post receipts after current room participants."""
    db.execute("""CREATE TABLE IF NOT EXISTS org_people_posts(
        actor TEXT NOT NULL REFERENCES org_people(id), request TEXT NOT NULL, checksum TEXT NOT NULL,
        event BIGINT NOT NULL REFERENCES org_events(id), responders TEXT NOT NULL,
        PRIMARY KEY(actor,request))""")


def post(db, now, actor, data):
    """Called inside the workspace writer. Only an explicit agent tag requests a reply."""
    fields = {"group_id", "revision", "body", "request_id"}
    if (not isinstance(data, dict) or not fields <= data.keys() <= fields | {"reply_to", "mentions","files"}
            or "mentions" in data and type(data["mentions"]) is not list):
        raise ValueError("Send a group message or reply.")
    room = store.integer(data["group_id"], 1, 2**63-1, "group")
    revision = store.integer(data["revision"], 1, 2**63-1, "group version")
    request = data["request_id"]
    if not isinstance(request, str) or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}", request):
        raise ValueError("Use a stable request ID.")
    body = mail_text(data["body"], 1200)
    channel = next(iter(org_people.channels(db, actor, room=room)), None)
    if not channel or org_groups.groups(db, now, [room]).get(room, {}).get("archived", True):
        raise store.Conflict("Check the current group participants.")
    checksum = digest(data)
    if db.table_exists("org_people_posts"):
        prior = db.execute("SELECT * FROM org_people_posts WHERE actor=%s AND request=%s",
                           (actor, request)).fetchone()
        if prior:
            # Only acknowledge the exact committed post in this stay. A later
            # source withdrawal still withholds its parent and conversation.
            if prior["checksum"] != checksum or prior["event"] <= channel["joined_after"]:
                raise store.Conflict("Use a new request ID for a different message.")
            return dict(event_id=prior["event"], responders=json.loads(prior["responders"]))
    reply = None
    if "reply_to" in data:
        from . import org_people_view
        reply = org_people_view.verify_reply(db, now, actor, room, data["reply_to"])
    group = org_chat._group(db, room)
    if revision != group["revision"]:
        # An exact replay already returned above. A caller may safely keep
        # editing this unsent draft, but must review the new recipients.
        raise AudienceChanged()
    event = store.event(db, now, actor, "group", subject(db, actor), body, reply_to=reply)
    db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s)", (event, f"group:{room}"))
    if "files" in data:
        from . import org_files
        org_files.attach_owned(db,org_files.participant_uploader(actor,channel),data["files"],event)
    responders = org_replies.group_post(db, now, group, actor, event, body, reply, mentions=data.get("mentions"))
    db.execute("INSERT INTO org_people_posts VALUES(%s,%s,%s,%s,%s)",
               (actor, request, checksum, event, store.compact(responders)))
    return dict(event_id=event, responders=responders)
