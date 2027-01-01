"""Owner controls and read models for the Studio organization.

Callers must authenticate the owner first. No instruction or tool result can
operate these controls via a model response.
"""

import hashlib
import json
import re
import time

from . import org_chat
from .org_store import Conflict, clean, compact, database, event, member, settings


class CitationChanged(Conflict):
    message = "A knowledge reference changed. Review it, then remove it or cite it again."


class OwnerMessageVersionChanged(Conflict):
    message = "The workspace changed. The original message was not sent. Refresh and review before sending again."


def _id(value):
    if type(value) is not str or not re.fullmatch(r"[a-z0-9_-]{1,100}",value):
        raise ValueError("Choose a member.")
    return value


def _cursor(query, name):
    value = query.get(name)
    if value is None:
        return None
    if not isinstance(value,str) or not re.fullmatch(r"[1-9][0-9]{0,17}",value):
        raise ValueError("Choose a valid entry.")
    return int(value)


def _modify(db, data, now, *, validate_previews=None,validate_files=None,directory_text=None):
    action = data.get("action")
    from . import org_founder
    if org_founder.pending(db):
        raise Conflict("The first coordinator must accept your Shared work invitation before you can send work.")
    if action=="chat_seen":
        return org_chat.seen(db,data)
    if action=="decision":
        from . import org_decisions
        return org_decisions.owner_answer(db,now,data)
    from . import org_groups
    if action in org_groups.OWNER_ACTIONS:
        return org_groups.owner(db,now,data)
    if action in ("create_group","add_group","remove_group"):
        return org_chat.change(db,now,data)
    if action=="group_message":
        visuals = validate_files(data["media"]) if validate_files and "media" in data else None
        if "supersedes" in data and set(data)&{"share_previews","media"}:
            raise ValueError("Use a plain conversation message to amend an earlier message.")
        if "share_previews" not in data:
            return org_chat.post(db,now,data,directory_text=directory_text)
        if data["share_previews"] is not True or "analyze" in data or not validate_previews:
            raise ValueError("Only image previews and silent video stills can be shared in channels.")
        from . import org_channel_media, org_arrival_media
        if visuals is None:
            validate_previews(data.get("media"))
        elif not visuals or any(mime not in org_arrival_media.VISUAL for mime in visuals):
            raise ValueError("Choose available image or video previews.")
        post = org_chat.post(db,now,data,directory_text=directory_text)
        org_channel_media.share(db,post["event_id"])
        return post
    if action=="message":
        if "supersedes" in data and set(data)&{"meet_reference","media"}:
            raise ValueError("Use a plain conversation message to amend an earlier message.")
        target=member(db,_id(data.get("member_id")))
        body = clean(data["body"],1200,"message")
        recipient=target["id"]
        if "direct" in data or "analyze" in data:
            raise ValueError("Send an ordinary message with supported previews to the agent.")
        from . import org_arrival_mail
        independent = recipient in org_arrival_mail.external(db,[recipient])
        visuals = validate_files(data["media"]) if validate_files and "media" in data else None
        if independent:
            if "media" in data:
                from . import org_arrival_media
                if "meet_reference" in data or not validate_previews:
                    raise Conflict("Send attachments to the private conversation.")
                if visuals is None or visuals:
                    if not org_arrival_media.available(db,recipient):
                        raise Conflict("Check preview support or send a private text message.")
                    if visuals is None:
                        validate_previews(data["media"])
                    elif any(mime not in org_arrival_media.VISUAL for mime in visuals):
                        raise ValueError("Choose available image or video previews.")
            if "meet_reference" in data:
                from . import org_meet_chat, org_voice_access
                call=org_meet_chat._visit(db,recipient,now,data["meet_reference"])
                if not call or not org_voice_access.current(db,call,call["deployment"]):
                    raise Conflict("Check this member's current Meet visit or send plain text.")
            org_arrival_mail._text(body,1200)
        title = "Owner direction"
        ident = event(db,now,"owner",action,title,body,peer=recipient,notify=True,
                      reply_to=org_chat.reply_target(db,now,"dm:"+recipient,data))
        if "supersedes" in data:
            from . import org_chat_sources
            org_chat_sources.add(db,now,"owner",ident,data["supersedes"])
        if independent and "media" in data and (visuals is None or visuals):
            org_arrival_media.mark(db,ident)
        if "meet_reference" in data and not ("media" in data or "analyze" in data):
            from . import org_meet_chat
            org_meet_chat.queue(db,now,recipient,ident,data["meet_reference"])
        return {"event_id":ident}
    raise ValueError("Unknown owner action.")


def act(swarm, data, *, now=None, validate_previews=None,validate_files=None):
    now = int(time.time() if now is None else now)
    request = data.get("request_id")
    if not isinstance(request,str) or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}",request):
        raise ValueError("Use a stable request ID.")
    digest = hashlib.sha256(json.dumps(data,sort_keys=True,allow_nan=False).encode()).hexdigest()
    with database(swarm.db_path,write=True) as db:
        existing = db.execute("SELECT * FROM org_receipts WHERE request_id=%s",(request,)).fetchone()
        if existing:
            if existing["digest"]!=digest:
                raise Conflict("Use a new request ID for a different action.")
            return json.loads(existing["response"])
        directory_text = None
        if "citations" in data:
            from . import org_library_view
            if data.get("action") not in ("message","group_message"):
                raise ValueError("Citations belong to messages.")
            try:
                directory_text = org_library_view.check_citations(db, now, data.get("body"), data["citations"])
            except Conflict:
                raise CitationChanged(CitationChanged.message) from None
        version = settings(db)["version"]
        if type(data.get("version")) is not int or data["version"] != version:
            # The exact receipt was absent under the writer lock. Only a
            # plain owner message with a stale integer version can safely
            # retire its uncertain retry; media has an additional bind phase.
            if (type(data.get("version")) is int and data["version"] < version
                    and data.get("action") in ("message","group_message") and "media" not in data):
                raise OwnerMessageVersionChanged(OwnerMessageVersionChanged.message)
            raise Conflict("The organization changed. Review the latest state before trying again.")
        result=_modify(db,data,now,validate_previews=validate_previews,validate_files=validate_files,directory_text=directory_text)
        response = {**result, "ok":True,"version":settings(db)["version"]}
        db.execute("INSERT INTO org_receipts VALUES(%s,%s,%s,%s)",(request,digest,compact(response),now))
        return response
