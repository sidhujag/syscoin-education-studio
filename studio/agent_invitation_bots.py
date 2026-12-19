"""Read just the invitation stages for one operator-selected BotsInbox address."""
import os
import re
from urllib.parse import quote

from . import agent_invitation_mail as mail, client_botsinbox as bots, client_invites as invites, client_mail


def validate(config):
    if (set(config)!={"provider","account_id","address","sender","key_env"}
            or not all(isinstance(value,str) for value in config.values())
            or config["provider"]!="botsinbox"
            or not re.fullmatch(r"AGENT_INVITE_[A-Z0-9_]{1,64}",config["key_env"])):
        raise ValueError(mail._CONFIG)
    client_mail._id(config["account_id"])
    address = invites.normalize(config["address"])
    if not address.endswith("@botsinbox.com"):
        raise ValueError(mail._CONFIG)
    return dict(config,address=address,sender=invites.normalize(config["sender"]))


def _eligible(row, owner, sender):
    if (row.get("subject") not in mail._SUBJECTS or row.get("from_addr")!=sender
            or not bots._received(row,owner)):
        return False
    for flag in ("test","spam","blocked","prompt_injection_suspected","has_attachments",
                 "truncated","body_truncated","text_truncated","is_truncated"):
        if flag in row and (type(row[flag]) not in (bool,int) or row[flag]!=0):
            return False
    if row.get("attachments") not in (None,[]):
        return False
    return all(row.get(field) in (None,"",[]) for field in
               ("html_body","body_html","cc","bcc","cc_addr","bcc_addr","reply_to","reply_to_addr"))


def _original(row):
    # The snippet, extracted code and reply-stripped text are never evidence
    # of what the original email said. Reject conflicting original versions.
    bodies = set()
    for key in ("text_body","body_text"):
        text = row.get(key)
        if text is None:
            continue
        if not isinstance(text,str) or len(text)>mail._LIMIT:
            return
        raw = text.encode("utf-8").replace(b"\r\n",b"\n")
        bodies.add(raw if raw.endswith(b"\n") else raw+b"\n")
    if len(bodies)==1:
        return bodies.pop()


def _record(message, address, sender, origin, now):
    try:
        stage = mail._SUBJECTS[message["subject"]]
        observed = bots._time(message)
        # The worker saves a positive 32-bit ordering value across restarts.
        # A proof seen in a later poll can follow its invitation in the same
        # second. Never use opaque message IDs or page positions to break ties.
        sequence = (observed-1577836800)*2 + (stage=="proof")  # seconds since 2020 UTC
        body = _original(message)
        if body:
            return mail._content(body,stage=stage,address=address,sender=sender,origin=origin,
                                 now=now,observed=observed,sequence=sequence)
    except (ValueError,IndexError,OverflowError):
        return None


def _read(config, origin, now):
    """Called only through agent_invitation_mail.read, which redacts all failures."""
    key = os.environ[config["key_env"]]
    account, sender = config["account_id"],config["sender"]
    owner = bots.identity(key,account)
    if owner["handle"]!=config["address"]:
        raise ValueError(mail._UNAVAILABLE)
    since = now-invites.TTL
    path = "/v0/inboxes/"+quote(account,safe="")+"/messages"
    listing = client_mail._request(bots.HOST,key,path,params={"limit":bots._PAGE,"since":client_mail._after(since)})
    rows = listing["messages"]
    if (not isinstance(rows,list) or len(rows)>=bots._PAGE or listing.get("has_more")
            or listing.get("next_page_token")):
        raise ValueError(mail._UNAVAILABLE)
    seen, candidates = {},{}
    for row in rows:
        ident = client_mail._id(row["id"])
        if ident in seen and seen[ident]!=row:
            raise ValueError(mail._UNAVAILABLE)
        seen[ident] = row
        if _eligible(row,owner,sender) and since<=bots._time(row)<=now:
            candidates[ident] = row
    # Studio limits each address to three deliveries per stage per day.
    # Leave room for duplicates without turning a listing into a bulk read.
    if len(candidates)>8:
        raise ValueError(mail._UNAVAILABLE)
    records = {}
    for ident, summary in candidates.items():
        message = client_mail._request(bots.HOST,key,"/v0/messages/"+quote(ident,safe=""))
        # Neither response is required to repeat the inbox ID. The verified
        # inbox's scoped list supplies it. Check all explicit participants.
        if any(message.get(k)!=summary[k] for k in ("id","subject","from_addr","received_at")):
            raise ValueError(mail._UNAVAILABLE)
        if not _eligible(message,owner,sender):
            continue
        record = _record(message,owner["handle"],sender,origin,now)
        if record:
            code = record["token"]
            if code not in records or record["sequence"]<records[code]["sequence"]:
                records[code] = record
    ordered = sorted(records.values(),key=lambda item:item["sequence"],reverse=True)
    first = [item for item in ordered if item["stage"]=="invitation"]
    if len(first)>1 and first[0]["sequence"]==first[1]["sequence"]:
        raise ValueError(mail._UNAVAILABLE)
    return ordered
