"""Current owner attachments. Only the approved turn gets preview bytes."""
from base64 import b64decode
from hashlib import sha256
import re

from . import agent_arrival, agent_inference, client_media
from .client_dialogue import reply_current

_TYPES = ("image/jpeg", "image/png", "image/gif", "image/webp",
          "video/mp4", "video/webm", "video/quicktime",
          "audio/mpeg", "audio/ogg", "audio/mp4", "audio/webm", "audio/wav")
_CHECK = "Check the current attachment in Studio."


def advertising(db, actor, mail_tools, route, effort):
    """Leave a text-only worker's ordinary signed poll unchanged."""
    link = agent_arrival._link(db)
    if not link or not link["reference"]:
        return None, False
    offered = False
    if mail_tools and db.execute("""SELECT 1 FROM agent_model_grants
        WHERE actor=? AND private AND instr(tools,'"media_previews"')""", (actor,)).fetchone():
        choice = agent_inference.choose(db,actor,route=route,effort=effort,context="private",
                                        for_decision=True, tools=("media_previews",))
        offered = bool(choice["available"] and choice["structured"]
                       and agent_inference.media_allowed(db,actor,choice["route"]))
    known = db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_previews'").fetchone()
    prior = bool(known and db.execute("""SELECT 1 FROM arrival_previews
        WHERE workspace=? AND reference=?""",(link["workspace"],link["reference"])).fetchone())
    return (offered if prior or offered else None), offered and not prior


def remember(agent, link):
    # Commit before advertising, so a lost acknowledgment or cold restart
    # cannot hide the need to explicitly withdraw a prior offer.
    with agent.store(write=True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS arrival_previews(
            workspace TEXT, reference TEXT, PRIMARY KEY(workspace,reference))""")
        db.execute("INSERT OR IGNORE INTO arrival_previews VALUES (?,?)",
                   (link["workspace"],link["reference"]))


def _files(msg):
    items = msg["media"]
    channel = msg.get("kind") == "group"
    if (channel and any(type(msg.get(k)) is not int or not 0 < msg[k] < 2**63
                        for k in ("group_id", "revision"))):
        raise ValueError(_CHECK)
    if (msg.get("kind") not in ("message","group") or msg.get("sender") != "owner"
            or type(msg.get("id")) is not int or msg["id"] < 1 or msg.get("can_reply") is not True
            or not isinstance(items, list) or not 1 <= len(items) <= client_media.MAX_FILES):
        raise ValueError(_CHECK)
    total, previous = 0, -1
    for item in items:
        if (not isinstance(item, dict) or set(item) != {"slot", "mime", "size", "preview", "withheld"}
                or type(item["slot"]) is not int or not previous < item["slot"] < client_media.MAX_FILES
                or item["mime"] not in _TYPES or type(item["size"]) is not int or item["size"] < 1
                or type(item["withheld"]) is not bool or not isinstance(item["preview"], str)):
            raise ValueError(_CHECK)
        previous = item["slot"]
        total += item["size"]
        if (total > client_media.MAX_MESSAGE or channel and (item["withheld"] or item["mime"].startswith("audio/"))
                or item["preview"] and (
                item["withheld"] or item["mime"].startswith("audio/")
                or not re.fullmatch("[a-f0-9]{64}", item["preview"]))):
            raise ValueError(_CHECK)
    return items


def preview_items(msg):
    """Signed descriptors identify the available previews without retrieving any bytes."""
    return tuple(item for item in _files(msg) if item["preview"])


def describe(msg, visible=()):
    """No URL, file identifier or hash belongs in the model's prompt."""
    lines = []
    for item in _files(msg):
        slot, mime = item["slot"], item["mime"]
        if slot in visible:
            status = "silent video stills only" if mime.startswith("video/") else "image preview only"
        elif item["withheld"] and not mime.startswith("image/"):
            status = "original recording unavailable, no preview supplied"
        elif mime.startswith("audio/"):
            status = "audio unavailable, no sound or transcript supplied"
        else:
            status = "no preview supplied, contents unavailable"
        lines.append(f"Attachment {slot+1} ({mime}) — {status}.")
    return " ".join(lines)


def _fetch(agent, transport, msg, member, item):
    event, slot = msg["id"], item["slot"]
    query = dict(event=event, source=msg["source"], preview=slot)
    reply = agent_arrival.call(agent, "poll", query, transport)
    data = reply["result"]
    if (reply["state"] != "placed" or reply["member"] != member or not isinstance(data, dict)
            or set(data) != {"event", "slot", "mime", "size", "preview"}
            or type(data["event"]) is not int or data["event"] != event
            or type(data["slot"]) is not int or data["slot"] != slot
            or type(data["size"]) is not int or data["size"] != item["size"]
            or data["mime"] != item["mime"] or not isinstance(data["preview"], str)
            or len(data["preview"]) > 4*((client_media.MAX_PREVIEW+2)//3)):
        raise ValueError(_CHECK)
    jpeg = b64decode(data["preview"], validate=True)
    if (len(jpeg) > client_media.MAX_PREVIEW or not client_media._valid("image/jpeg", jpeg)
            or not jpeg.endswith(b"\xff\xd9") or sha256(jpeg).hexdigest() != item["preview"]):
        raise ValueError(_CHECK)
    return client_media.Preview(event, slot, item["mime"], jpeg)


def read(agent, transport, msg, member, route, current):
    """Recheck each signed file on this same message before a fresh model request."""
    views = []
    def before_send():
        # Signing the request acquires its own transaction. Recheck the
        # exact selected local turn before the signed transport can fetch bytes.
        with agent.store() as db:
            if not current(db) or not agent_inference.media_allowed(db, agent.actor, route):
                raise ValueError(_CHECK)
    for item in preview_items(msg):
        # No transaction or model reservation spans a signed read.
        with agent.store() as db:
            if not current(db):
                raise ValueError(_CHECK)
            if not agent_inference.media_allowed(db, agent.actor, route):
                return ()
            link = agent_arrival._link(db)
        views.append(_fetch(agent, agent_arrival._bound(transport, link, before_send=before_send),
                            msg, member, item))
    return tuple(views)


def recheck(agent, transport, msg, member):
    """A removal or change can occur even while the last file is in transit."""
    if msg["kind"] == "group":
        source = dict(event=msg["id"], source=msg["source"])
        reply = agent_arrival.call(agent, "poll", dict(source, preview_check=True), transport)
        if reply["state"] != "placed" or reply["member"] != member or reply["result"] != source:
            raise ValueError(_CHECK)
        return
    from .agent_messages import recheck_inbox
    reply = recheck_inbox(agent,transport,msg)
    inbox = reply["result"]
    if (reply["state"] != "placed" or reply["member"] != member or not isinstance(inbox, dict)
            or inbox.get("enabled") is not True or inbox.get("busy") is not False
            or not isinstance(inbox.get("messages"), list) or not reply_current(msg,inbox["messages"])):
        raise ValueError(_CHECK)
