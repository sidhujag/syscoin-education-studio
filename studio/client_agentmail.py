"""Pure AgentMail receive transport for an already approved inbox. No key storage.

Incoming text and claimed sender addresses are untrusted data. Withheld entries
are for owner review only. Commit a whole batch and deduplicate by source before
advancing the inclusive Unix-seconds watermark to the latest returned time.
"""

from email.errors import MessageError
from email.policy import default as mail_policy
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
_LOCAL_TEXT_LIMIT = 32768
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
        if len(value)>(250_000 if "html" in key else _LOCAL_TEXT_LIMIT):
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


def _claimed_sender(sender):
    """Compare a single From mailbox independently of its display name."""
    if not isinstance(sender, str) or len(sender) > _LOCAL_TEXT_LIMIT:
        return sender
    try:
        header = mail_policy.header_factory("From", sender)
        if (not header.defects and len(header.addresses) == 1
                and header.groups[0].display_name is None):
            return header.addresses[0].addr_spec
    except (MessageError, ValueError, IndexError, RecursionError):
        pass
    # A missing, ambiguous or malformed field can match only its original value.
    return sender


def _screened_sender(sender):
    address = _claimed_sender(sender)
    if isinstance(address, str) and len(address) <= 254 and _EMAIL.fullmatch(address):
        return address
    return "Unknown sender"


def _item(ident, at, message, *, sender, text, private=_private, full=False):
    """Screen before shortening. Never interpret HTML or attachments."""
    if private(message):
        return _hidden(ident, at)
    title = _plain(message.get("subject"))
    text = _plain(text)
    if re.search(r"<[!/a-zA-Z][^>]*>", title + " " + text):
        return _hidden(ident, at)
    sender = _screened_sender(sender)
    screened = _LINK.sub("[link removed]", text)
    return {**_reference(ident, hidden=False), "at": at, "redacted": False, "sender": sender,
            "title": _LINK.sub("[link removed]", title)[:125] or "Received mail",
            "text": (screened if full else screened[:600]) or "No plain-text excerpt available.",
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
    body = {"display_name": f"{name.strip()} (Studio digital member)", "client_id": client_id}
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


def _classification(row, inbox_id, *, sent=False):
    """Distinguish a positive block from missing or inconclusive evidence."""
    if not isinstance(row, dict) or row.get("inbox_id") != inbox_id:
        raise MailError("A message did not match the requested inbox.")
    labels = row.get("labels")
    if not isinstance(labels, list) or not all(isinstance(label, str) for label in labels):
        raise MailError("Could not verify the message direction.")
    blocked = {"draft", "spam", "blocked", "unauthenticated", "trash", "agent-armor-held"}
    blocked.update({"received"} if sent else {"sent", "outbound"})
    if blocked.intersection(labels):
        return "blocked"
    armor = row.get("agent_armor")
    if armor is not None:
        if not isinstance(armor, dict):
            return None
        if armor.get("status") == "pending":
            raise MailError("AgentMail is still checking this inbox. Try again later.")
        if armor.get("status") != "complete":
            return None
        if armor.get("verdict") in ("review","block","blocked"):
            return "blocked"
        if armor.get("verdict") != "clear":
            return None
    return "clear" if ("sent" if sent else "received") in labels else None


def _received(row, inbox_id):
    return _classification(row, inbox_id) == "clear"


def _detail(credential, inbox_id, ident, *, check, at, sent=False):
    path = "/v0/inboxes/" + quote(_id(inbox_id), safe="") + "/messages/" + quote(_id(ident), safe="")
    message = _request(HOST, credential, path, **({"before_read":check} if check else {}))
    status = _classification(message, inbox_id, sent=sent)
    if status and (message.get("message_id") != ident or (not sent and _at(message.get("timestamp")) != at)):
        raise MailError("The requested AgentMail message could not be confirmed.")
    return message, status


def original_stamp(at, sender, text):
    """Pin one source before any display, excerpt or reply screening."""
    from .client_mail_send import _hash
    if not isinstance(text, str) or len(text) > _LOCAL_TEXT_LIMIT or not text.strip():
        raise MailError("The original plain text is unavailable.")
    try:
        return _hash(at, _claimed_sender(sender), text)
    except UnicodeError:
        raise MailError("Invalid mailbox text.") from None


def _message_stamp(at, sender, text):
    try:
        return original_stamp(at, sender, text)
    except MailError:
        return None  # A partial listing cannot identify an earlier body.


class MessageWithheld(MailError):
    """The same verified source now requires private handling."""


class MessageReclassified(MailError):
    """The provider no longer admits this exact message for action."""


def read_message(credential, inbox_id, *, expected, locator, content, direction, sender, at,
                 recipient=None, check=None):
    """Reopen a single pinned actor-local message. Return only screened plain text."""
    from . import client_mail_send as outbound
    if (direction not in ("incoming", "outgoing") or not isinstance(content, str)
            or not re.fullmatch(r"[0-9a-f]{64}", content)):
        raise MailError("Choose an original mailbox message.")
    _id(locator)
    owner = identity(credential, inbox_id, **({"check":check} if check else {}))
    address = _address(expected).lower()
    if owner["handle"].lower() != address:
        raise MailError("The inbox address changed.")
    sent = direction == "outgoing"
    message, status = _detail(credential, inbox_id, locator, check=check, at=at, sent=sent)
    if not status:
        raise MailError("The requested AgentMail message is unavailable.")
    if sent:
        # An accepted send has a local receipt time. Only the exact authored
        # body can be reopened, even when the provider includes quoted history.
        if (outbound._mailbox(message.get("from")) != address or _address(sender).lower() != address
                or message.get("cc") or message.get("bcc")
                or not outbound._one(message.get("to"), _address(recipient).lower())):
            raise MailError("The original correspondence changed.")
        text = message.get("text")
    else:
        sender = message.get("from")
        text = message.get("extracted_text") or message.get("text")
    if status == "blocked":
        if _local_private(message) and _message_stamp(at, sender, text) == content:
            raise MessageWithheld("The original correspondence is now restricted.")
        raise MessageReclassified("The requested AgentMail message is no longer available.")
    if original_stamp(at, sender, text) != content:
        raise MailError("The original correspondence changed.")
    item = _item(locator, at, message, sender=message.get("from"), text=text, private=_local_private, full=True)
    if item["redacted"]:
        raise MessageWithheld("The original correspondence is now restricted.")
    if len(item["text"]) > _LOCAL_TEXT_LIMIT:
        raise MailError("The original plain text is unavailable.")
    return item["text"]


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
    candidates = {}
    evidence = {}
    withdrawn = {}

    def record(ident, at, message):
        # Overlapping pages can disagree on a label while identifying the same original.
        stamp = _message_stamp(at, message.get("from"), message.get("extracted_text") or message.get("text"))
        if stamp:
            evidence.setdefault(ident, set()).add(stamp)
        return stamp

    def retire(ident, at):
        if ident in withdrawn and withdrawn[ident] != at or ident in candidates and candidates[ident][0] != at:
            raise MailError("Conflicting message times. Try checking this inbox again.")
        candidates.pop(ident, None)
        withdrawn[ident] = at
        if len(withdrawn) > _LIST_LIMIT * _LIST_PAGES:
            raise MailError("AgentMail has more mail than can be safely checked at once.")

    ascending,last = True,None
    for _ in range(_LIST_PAGES):
        data = _request(HOST, credential, path, params=params, **({"before_read":check} if check else {}))
        if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
            raise MailError("Could not verify the AgentMail message list.")
        for row in data["messages"]:
            status = _classification(row, inbox_id)
            if not status or status == "blocked" and not actor_local:
                continue
            try:
                at = _at(row.get("timestamp"))
                if at < since:
                    continue
                ident = _id(row.get("message_id"))
            except MailError:
                if status == "blocked":
                    continue  # No exact source to retire.
                raise
            if last is not None and at<last:
                ascending=False
            last=at
            if actor_local and not notification_only and private(row):
                record(ident, at, row)
            if status == "blocked" or ident in withdrawn:
                retire(ident, at)  # A later clear copy cannot undo a block.
            else:
                _candidate(candidates, ident, at, row,private=private)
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
            message = summary
            item = _hidden(ident, at)
        else:
            message, status = _detail(credential, inbox_id, ident, check=check, at=at)
            if status != "clear":
                if actor_local and status == "blocked":
                    retire(ident, at)
                    if private(message):
                        record(ident, at, message)
                continue
            text = message.get("extracted_text") or message.get("text")
            item = _item(ident, at, message, sender=message.get("from"), text=text, private=private)
            if actor_local:
                content = record(ident, at, message)
                if not item["redacted"] and _plain(text):
                    if not content:
                        raise MailError("The original plain text is unavailable.")
                    item.update(_locator=ident, _content=content)
        if ident in evidence:
            item["_evidence"] = tuple(sorted(evidence[ident]))
        items.append(org_outbound.screen(item, message, owner, summary))
    result = {**owner, "items": items}
    if withdrawn:
        markers = result["_withdrawn"] = []
        for ident, at in withdrawn.items():
            marker = dict(source=sha256(ident.encode()).hexdigest(), at=at)
            if ident in evidence:
                marker["_evidence"] = tuple(sorted(evidence[ident]))
            markers.append(marker)
    return result
