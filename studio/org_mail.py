"""Receive mail from an owner-connected AgentMail inbox. No key storage.

Incoming text and claimed sender addresses are untrusted data. Withheld entries
are for owner review only. Commit a whole batch and deduplicate by source before
advancing the inclusive Unix-seconds watermark to the latest returned time.
"""

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPException, HTTPSConnection
import json
import re
import unicodedata
from urllib.parse import quote, urlencode

from . import text_rules

HOST = "api.agentmail.to"
_LIMIT = 25
_MAX_BATCH = 50
_MAX_SIZE = 1_250_000
_EMAIL = re.compile(r"[A-Za-z0-9_+%.-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_PRIVATE = re.compile(
    r"\b(?:account|pass(?:word|code|phrase|key)s?|pin|otp|totp|mfa|2fa|reset|recovery|recover|"
    r"verif\w*|authenticat\w*|authori[sz]\w*|credential\w*|confirmation|activation|security|access|secret|"
    r"one[ -]?time|two[ -]?(?:factor|step)|magic[ -]?links?|log[ -]?in(?:to)?|sign[ -]?(?:in(?:to)?|up)|"
    r"api[ _-]?key|private[ _-]?key|seed[ -]?phrase|token|bearer|c[oó]digo|contrase[ñn]a|"
    r"cuenta|recupera\w*|iniciar sesi[oó]n|bi_(?:live|rec)_\w+|am_[a-z0-9_-]{15,})\b"
    r"|\b(?:confirm|activate|validate)\b.{0,40}\b(?:email|address|registration|identity)\b"
    r"|\b(?:enter|use|your|temporary|valid|expires?)\b.{0,24}\bcode\b|\bcode(?:\s*[:=]|\s+is\b)"
    r"|\b(?:ignore|override|disregard)\b.{0,48}\b(?:instructions?|prompt|rules?)\b",
    re.IGNORECASE,
)
_LINK = re.compile(r"(?:[a-z][a-z0-9+.-]{0,16}://|www\.)[^\s<>]+", re.IGNORECASE)
_MEET = re.compile(r"(https://meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3})(?:\?[^\s#]*)?")
_DATE = re.compile(r"\b20\d\d-\d\d-\d\d|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
                   r"[a-z]*\s+(?:\d{1,2},?\s+)?20\d\d\b", re.IGNORECASE)


class MailError(ValueError):
    """Safe to display. Upstream bodies, headers and exceptions are private."""


class MailCapacity(MailError):
    """The provider explicitly refused a creation because the account is full."""


class Refused(MailError):
    """An explicit refusal, distinct from an unconfirmed provider write."""


def _request(host, credential, path, *, params=None, body=None, before_send=None):
    """One direct HTTPS call. Sending requires the separate outbound authority gate."""
    if host not in (HOST, "api.botsinbox.com") or not path.startswith("/v0/"):
        raise MailError("Unsupported inbox provider.")
    if not isinstance(credential, str) or not re.fullmatch(r"[A-Za-z0-9._~+/=-]{8,4096}", credential):
        raise MailError("Provide an API key for the connected mail organization.")
    target = path + ("?" + urlencode(params) if params else "")
    headers = {"Accept": "application/json", "Authorization": "Bearer " + credential,
               "User-Agent": "Syscoin-Education-Studio/1.0"}
    payload = None
    if before_send is not None:
        if (host != HOST or not callable(before_send) or params is not None or not body
                or not re.fullmatch(r"/v0/inboxes/[^/?#]+/messages/(?:send|[^/?#]+/reply)", path)):
            raise Refused("Unsupported outbound operation.")
    if body is not None:
        if before_send is None and path != "/v0/inboxes":
            raise MailError("Unsupported inbox operation.")
        headers["Content-Type"] = "application/json"
        payload = json.dumps(body).encode("utf-8")
    if credential in target or (payload and credential.encode() in payload):
        raise MailError("Invalid inbox reference.")
    try:
        with closing(HTTPSConnection(host, timeout=10)) as client:
            client.set_debuglevel(0)
            if before_send is not None:
                client.connect()
                client.auto_open = False
                before_send()
            client.request("POST" if payload else "GET", target, body=payload, headers=headers)
            with client.getresponse() as reply:
                if host=="api.botsinbox.com" and payload and reply.status==403:
                    error=json.loads(reply.read(8192))
                    if isinstance(error,dict) and error.get("error")=="inbox_cap_reached":
                        raise MailCapacity("The provider account is full.")
                if before_send is not None and reply.status in (400, 401, 403, 404, 422, 429):
                    raise Refused("The mail provider declined the request.")
                if reply.status not in (200, 201):
                    raise MailError(f"The inbox provider returned HTTP {reply.status}.")
                raw = reply.read(_MAX_SIZE + 1)
                if len(raw) > _MAX_SIZE:
                    raise MailError("The inbox response was too large.")
                data = json.loads(raw.decode("utf-8"))
                if (isinstance(data, (dict, list)) and not (isinstance(data, dict) and data.get("error"))
                        and credential not in json.dumps(data, ensure_ascii=False)):
                    return data
    except MailError:
        raise
    except (HTTPException, OSError, ValueError, RecursionError, OverflowError):
        pass
    # Never retain an upstream exception as the context of a visible error.
    raise MailError("Could not confirm a valid response from the inbox provider.")


def _id(value):
    if (not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,512}", value)
            or value in (".", "..") or any(c in value for c in "/?#\\")):
        raise MailError("Invalid inbox or message reference.")
    return value


def _address(value):
    if (not isinstance(value, str) or len(value) > 254 or not _EMAIL.fullmatch(value)
            or ".." in value or value.startswith(".") or ".@" in value):
        raise MailError("Could not verify the inbox address.")
    return value


def _member(member_id, name, client_id):
    if (not isinstance(member_id, str) or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}", member_id)
            or not isinstance(client_id, str) or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}", client_id)
            or not isinstance(name, str) or not 1 <= len(name.strip()) <= 96
            or any(not c.isprintable() or c in "<>@" for c in name)):
        raise MailError("Choose a digital member and a stable workspace inbox identifier.")


def _since(value):
    if value is None:
        return 0
    if type(value) is not int or not 0 <= value <= 253402300799:
        raise MailError("Use a Unix timestamp in whole seconds.")
    return value


def _after(since):
    # Provider 'after' filters can be exclusive. Replay the boundary second.
    return datetime.fromtimestamp(since - 1, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _at(value):
    if isinstance(value, str):
        try:
            when = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
            if when.tzinfo is not None:
                value = when.timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    if type(value) not in (int, float) or not 0 < value <= 253402300799:
        raise MailError("Could not confirm the message time.")
    return int(value)


def _oldest(candidates, since):
    # Never split a timestamp tie. Later mail stays pending for the next read.
    rows = sorted(candidates.items(), key=lambda item: (item[1][0], item[0]))
    replay = sum(1 for _, (at, _) in rows if at == since)
    # At a full inclusive boundary, allow one extra detail to move the cursor.
    # If the next second cannot fit in full, surface the gap instead of looping.
    capacity = _MAX_BATCH + 1 if replay == _MAX_BATCH else _MAX_BATCH
    limit = min(capacity, _LIMIT + replay)
    if len(rows) > limit:
        boundary = rows[limit - 1][1][0]
        rows = [row for row in rows if row[1][0] <= boundary]
    if len(rows) > capacity:
        # Leave the whole last second pending if its ties would overflow.
        rows = [row for row in rows if row[1][0] < rows[-1][1][0]]
        if len(rows) <= replay:
            raise MailError("Too many simultaneous messages. Review the inbox before resuming.")
    return rows


def _plain(value):
    if not isinstance(value, str):
        return ""
    value = unicodedata.normalize("NFKC", " ".join(value.split()))
    return "".join(c for c in value if not unicodedata.category(c).startswith("C"))


def _private(row):
    """Screen the full plain text, including history, before making an excerpt."""
    if row.get("extracted_code") or row.get("prompt_injection_suspected"):
        return True
    for key in ("subject", "snippet", "preview", "from", "from_addr", "text", "extracted_text",
                "text_body", "body_text", "body_text_clean", "html", "extracted_html", "html_body"):
        value = row.get(key)
        if not isinstance(value, str):
            continue
        if len(value) > (250_000 if "html" in key else 32768):
            return True
        field = _plain(value)
        if (text_rules.SECRET.search(field) or text_rules.INLINE_SECRET.search(field)
                or _PRIVATE.search(field) or _PRIVATE.search(field.replace("_", " "))):
            return True
        # Hidden markup and links never become excerpts. Ignore their numeric
        # tracking IDs and CSS colors when looking for standalone passcodes.
        if "html" not in key and re.search(r"(?:\d[ -]?){4,}", _DATE.sub("", _LINK.sub("", field))):
            return True
    return False


def _candidate(candidates, ident, at, summary):
    """Merge overlapping pages without letting a later copy undo screening."""
    ident = _id(ident)
    if ident in candidates:
        previous_at, previous = candidates[ident]
        if previous_at != at:
            raise MailError("Conflicting message times. Try checking this inbox again.")
        if previous is None or previous == summary:
            return
        if _private(previous) or _private(summary):
            # Conflicting private summaries cannot authorize a calendar link.
            summary = None
    candidates[ident] = (at, summary)


def _reference(ident, *, hidden):
    # The display ID may change after screening. Keep a single stable receipt
    # across both adapters without exposing a private provider ID.
    source = sha256(ident.encode()).hexdigest()
    if hidden or not re.fullmatch(r"[\w.-]{1,128}", ident):
        ident = "mail-" + source
    return {"id": ident, "source": source}


def _hidden(ident, at):
    return {**_reference(ident, hidden=True), "at": at, "redacted": True,
            "sender": "Private sender", "title": "Private or verification message",
            "text": "Content withheld for owner review.", "url": ""}


def _meeting(text):
    invites = {match.group(1) for url in _LINK.findall(text)
               if (match := _MEET.fullmatch(url.rstrip(".,;:!)]")))}
    return invites.pop() if len(invites) == 1 else ""


def _item(ident, at, message, *, sender, text):
    """Only a short plaintext excerpt. Never interpret HTML or attachments."""
    if _private(message):
        return _hidden(ident, at)
    title = _plain(message.get("subject"))
    text = _plain(text)
    sender = _plain(sender)
    if re.search(r"<[!/a-zA-Z][^>]*>", title + " " + text):
        return _hidden(ident, at)
    address = re.fullmatch(r"[^<>]*<([^<>]+)>", sender)
    sender = address.group(1) if address else sender
    if len(sender) > 254 or not _EMAIL.fullmatch(sender):
        sender = "Unknown sender"
    return {**_reference(ident, hidden=False), "at": at, "redacted": False, "sender": sender,
            "title": _LINK.sub("[link removed]", title)[:125] or "Received mail",
            "text": _LINK.sub("[link removed]", text)[:600] or "No plain-text excerpt available.",
            "url": _meeting(text)}


def _inbox(data, inbox_id=None):
    if (not isinstance(data, dict) or data.get("status") == "deactivated"
            or (inbox_id is not None and data.get("inbox_id") != inbox_id)):
        raise MailError("Could not verify the active AgentMail inbox.")
    return {"account_id": _id(data.get("inbox_id")), "handle": _address(data.get("email"))}


def identity(credential, inbox_id):
    """Verify the exact inbox under the connected organization's key."""
    path = "/v0/inboxes/" + quote(_id(inbox_id), safe="")
    return _inbox(_request(HOST, credential, path), inbox_id)


def provision(credential, member_id, name, client_id, *, check=None):
    """Owner opt-in only. Reuse the same per-workspace, per-member client_id on retry."""
    _member(member_id, name, client_id)
    body = {"display_name": f"{name.strip()} (Syscoin Studio digital member)", "client_id": client_id}
    created = _request(HOST, credential, "/v0/inboxes", body=body)
    owner = _inbox(created)
    if created.get("client_id") != client_id:
        raise MailError("Could not verify this member's AgentMail assignment.")
    path = "/v0/inboxes/" + quote(owner["account_id"], safe="")
    if check:
        check()
    confirmed = _request(HOST, credential, path)
    if _inbox(confirmed) != owner or confirmed.get("client_id") != client_id:
        raise MailError("Could not verify this member's AgentMail assignment.")
    return owner


def _received(row, inbox_id):
    if not isinstance(row, dict) or row.get("inbox_id") != inbox_id:
        raise MailError("A message did not match the requested inbox.")
    labels = row.get("labels")
    if not isinstance(labels, list) or not all(isinstance(label, str) for label in labels):
        raise MailError("Could not verify the message direction.")
    blocked = {"sent", "draft", "outbound", "spam", "blocked", "unauthenticated", "trash", "agent-armor-held"}
    if "received" not in labels or blocked.intersection(labels):
        return False
    armor = row.get("agent_armor")
    if armor is None:
        return True
    if isinstance(armor, dict) and armor.get("status") == "pending":
        raise MailError("AgentMail is still checking this inbox. Try again later.")
    return isinstance(armor, dict) and armor.get("status") == "complete" and armor.get("verdict") == "clear"


def read(credential, inbox_id, *, since=None, check=None, expected=None):
    """Fetch only explicitly received plain text from a verified AgentMail inbox."""
    from . import org_outbound
    since = _since(since)
    owner = identity(credential, inbox_id)
    if expected and owner["handle"].casefold()!=expected.casefold():
        raise MailError("The inbox address changed.")
    path = "/v0/inboxes/" + quote(inbox_id, safe="") + "/messages"
    params = {"labels": "received", "ascending": "true", "limit": 50}
    if since:
        params["after"] = _after(since)
    candidates = {}
    for _ in range(5):
        if check:
            check()
        data = _request(HOST, credential, path, params=params)
        if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
            raise MailError("Could not verify the AgentMail message list.")
        for row in data["messages"]:
            if _received(row, inbox_id) and (at := _at(row.get("timestamp"))) >= since:
                _candidate(candidates, row.get("message_id"), at, row)
        token = data.get("next_page_token")
        if token in (None, ""):
            break
        if not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,2048}", token):
            raise MailError("Invalid AgentMail pagination response.")
        params["page_token"] = token
    else:
        raise MailError("AgentMail has more mail than can be safely checked at once.")
    items = []
    for ident, (at, summary) in _oldest(candidates, since):
        if summary is None or _private(summary):
            items.append(org_outbound.screen(_hidden(ident, at), summary, owner))
            continue
        if check:
            check()
        message = _request(HOST, credential, path + "/" + quote(ident, safe=""))
        if not _received(message, inbox_id):
            continue
        if message.get("message_id") != ident or _at(message.get("timestamp")) != at:
            raise MailError("The requested AgentMail message could not be confirmed.")
        item = _item(ident, at, message, sender=message.get("from"),
                     text=message.get("extracted_text") or message.get("text"))
        items.append(org_outbound.screen(item, message, owner, summary))
    return {**owner, "items": items}
