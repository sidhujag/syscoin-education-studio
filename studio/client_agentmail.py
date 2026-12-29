"""Pure AgentMail receive transport for an already approved inbox. No key storage.

Incoming text and claimed sender addresses are untrusted data. Withheld entries
are for owner review only. Commit a whole batch and deduplicate by source before
advancing the inclusive Unix-seconds watermark to the latest returned time.
"""

from hashlib import sha256
from http.client import HTTPSConnection
import re
import unicodedata
from urllib.parse import quote

from . import client_mail, text_rules
from .client_mail import HOST, MailCapacity, MailError, Refused, _EMAIL, _MAX_SIZE, _address, _after, _at, _id, _member

_LIMIT = 25
_MAX_BATCH = 50
_LIST_LIMIT = 50
_LIST_PAGES = 5
_BLOCKED = {"sent", "draft", "outbound", "spam", "blocked", "unauthenticated", "trash", "agent-armor-held"}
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


def _request(host, credential, path, *, params=None, body=None, before_send=None, before_read=None):
    return client_mail._request(host, credential, path, params=params, body=body,
                                before_send=before_send, connect=HTTPSConnection,
                                **({"before_read":before_read} if before_read is not None else {}))


def _since(value):
    if value is None:
        return 0
    if type(value) is not int or not 0 <= value <= 253402300799:
        raise MailError("Use a Unix timestamp in whole seconds.")
    return value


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


def _local_private(row):
    """Actor-owned content: withhold verified/explicit secrets, not topics or numbers."""
    if row.get("extracted_code") or row.get("prompt_injection_suspected"):
        return True
    from .agent_recall import _CREDENTIAL
    for key in ("subject", "snippet", "preview", "from", "from_addr", "text", "extracted_text",
                "text_body", "body_text", "body_text_clean", "html", "extracted_html", "html_body"):
        value=row.get(key)
        if not isinstance(value,str):
            continue
        if len(value)>(250_000 if "html" in key else 32768):
            return True
        field=_plain(value)
        if (text_rules.SECRET.search(field) or text_rules.INLINE_SECRET.search(field)
                or _CREDENTIAL.search(field)
                or re.search(r"\b(?:am_[a-z0-9_-]{15,}|bi_(?:live|rec)_[a-z0-9_-]{15,})\b",field,re.I)
                or re.search(r"\b(?:verification|security|login|one[ -]time|recovery|access) code"
                             r"\s*(?:is|[:=])?\s*[0-9]{4,8}\b",field,re.I)):
            return True
    return False


def _candidate(candidates, ident, at, summary, *, private=_private):
    """Merge overlapping pages without letting a later copy undo screening."""
    ident = _id(ident)
    if ident in candidates:
        previous_at, previous = candidates[ident]
        if previous_at != at:
            raise MailError("Conflicting message times. Try checking this inbox again.")
        if previous is None or previous == summary:
            return
        if private(previous) or private(summary):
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


def _item(ident, at, message, *, sender, text, private=_private):
    """Only a short plaintext excerpt. Never interpret HTML or attachments."""
    if private(message):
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


def identity(credential, inbox_id, *, check=None):
    """Verify the exact inbox under the connected organization's key."""
    path = "/v0/inboxes/" + quote(_id(inbox_id), safe="")
    return _inbox(_request(HOST, credential, path, **({"before_read":check} if check else {})), inbox_id)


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
    if "received" not in labels or _BLOCKED.intersection(labels):
        return False
    armor = row.get("agent_armor")
    if armor is None:
        return True
    if isinstance(armor, dict) and armor.get("status") == "pending":
        raise MailError("AgentMail is still checking this inbox. Try again later.")
    return isinstance(armor, dict) and armor.get("status") == "complete" and armor.get("verdict") == "clear"

def _withdrawn(row):
    # A positive classification in an otherwise verified row, not an
    # unavailable, missing or ambiguous message. No withheld body is read.
    armor = row.get("agent_armor")
    return bool(_BLOCKED.intersection(row["labels"]) or isinstance(armor, dict)
                and armor.get("status") == "complete" and armor.get("verdict") in ("review", "block", "blocked"))


def read(credential, inbox_id, *, since=None, check=None, expected=None, notification_only=False, actor_local=False):
    """Fetch only explicitly received plain text from a verified AgentMail inbox."""
    from . import client_mail_send as org_outbound
    private=_local_private if actor_local else _private
    since = _since(since)
    owner = identity(credential, inbox_id, **({"check":check} if check else {}))
    if expected and owner["handle"].casefold()!=expected.casefold():
        raise MailError("The inbox address changed.")
    path = "/v0/inboxes/" + quote(inbox_id, safe="") + "/messages"
    params = {"labels": "received", "ascending": "true", "limit": _LIST_LIMIT}
    if since:
        params["after"] = _after(since)
    candidates, withdrawn = {}, {}
    def retire(ident, at):
        if ident in withdrawn and withdrawn[ident] != at or ident in candidates and candidates[ident][0] != at:
            raise MailError("Conflicting message times. Try checking this inbox again.")
        withdrawn[ident] = at
        candidates.pop(ident, None)
        if len(withdrawn) > _LIST_LIMIT * _LIST_PAGES:
            raise MailError("AgentMail has more mail than can be safely checked at once.")
    ascending,last = True,None
    for _ in range(_LIST_PAGES):
        data = _request(HOST, credential, path, params=params, **({"before_read":check} if check else {}))
        if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
            raise MailError("Could not verify the AgentMail message list.")
        for row in data["messages"]:
            if _received(row, inbox_id) and (at := _at(row.get("timestamp"))) >= since:
                if last is not None and at<last:
                    ascending=False
                last=at
                ident = _id(row.get("message_id"))
                if ident in withdrawn:
                    if withdrawn[ident] != at:
                        raise MailError("Conflicting message times. Try checking this inbox again.")
                    continue
                _candidate(candidates, ident, at, row,private=private)
            elif actor_local and _withdrawn(row):
                # The normal received listing may already carry a new
                # classification. Never fetch its blocked message body.
                try:
                    ident, at = _id(row.get("message_id")), _at(row.get("timestamp"))
                except MailError:
                    continue  # Incomplete metadata is no withdrawal proof.
                if at >= since:
                    retire(ident, at)
        token = data.get("next_page_token")
        if token in (None, ""):
            break
        if not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,2048}", token):
            raise MailError("Invalid AgentMail pagination response.")
        # AgentMail supplies ascending temporal order on request. Only stop
        # early once a later second proves the entire selected boundary was
        # scanned; a full timestamp tie never advances the inclusive cursor.
        # An overlapping/out-of-order listing falls back to the complete read.
        if ascending and last is not None:
            try:
                batch=_oldest(candidates,since)
            except MailError:
                batch=[]
            if batch and batch[-1][1][0]<last:
                break
        params["page_token"] = token
    else:
        raise MailError("AgentMail has more mail than can be safely checked at once.")
    items = []
    for ident, (at, summary) in _oldest(candidates, since):
        if notification_only:
            items.append(_hidden(ident, at))
            continue
        if summary is None or private(summary):
            items.append(org_outbound.screen(_hidden(ident, at), summary, owner))
            continue
        message = _request(HOST, credential, path + "/" + quote(ident, safe=""),
                           **({"before_read":check} if check else {}))
        if not _received(message, inbox_id):
            if actor_local and _withdrawn(message):
                if message.get("message_id") != ident or _at(message.get("timestamp")) != at:
                    raise MailError("The requested AgentMail message could not be confirmed.")
                retire(ident, at)
            continue
        if message.get("message_id") != ident or _at(message.get("timestamp")) != at:
            raise MailError("The requested AgentMail message could not be confirmed.")
        item = _item(ident, at, message, sender=message.get("from"),
                     text=message.get("extracted_text") or message.get("text"),private=private)
        items.append(org_outbound.screen(item, message, owner, summary))
    result = {**owner, "items": items}
    if withdrawn:
        # Actor-local adapter only: acknowledge exact previously visible
        # source retirement without forwarding native IDs or private content.
        result["_withdrawn"] = [dict(source=sha256(ident.encode()).hexdigest(), at=at)
                                for ident, at in withdrawn.items()]
    return result
