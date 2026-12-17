"""Receive-only BotsInbox adapter for an already connected owner tenant.

Caller controls member assignments. A verified tenant address alone does not
establish which digital member the owner authorized to use that address.
"""

from hashlib import sha256
import re
import unicodedata
from urllib.parse import quote

from . import org_mail as mail
from .org_mail import MailError

HOST = "api.botsinbox.com"
_PAGE = 50


def _inboxes(credential):
    data = mail._request(HOST, credential, "/v0/inboxes")
    if isinstance(data, dict) and (data.get("has_more") or data.get("next_page_token")):
        raise MailError("Could not confirm a complete BotsInbox address list.")
    rows = data.get("inboxes") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise MailError("Could not verify the BotsInbox account's addresses.")
    accounts, addresses = {}, set()
    for row in rows:
        if not isinstance(row, dict) or type(row.get("active")) not in (bool, int) or row["active"] not in (0, 1):
            raise MailError("Could not verify a BotsInbox address.")
        ident = mail._id(row.get("id"))
        address = mail._address(row.get("address"))
        if not address.endswith("@botsinbox.com") or ident in accounts or address.lower() in addresses:
            raise MailError("The BotsInbox address list is ambiguous.")
        accounts[ident] = address if row["active"] else None
        addresses.add(address.lower())
    return accounts, addresses


def identity(credential, inbox_id):
    """Verify an active immutable ID against this tenant's authorized inboxes."""
    mail._id(inbox_id)
    accounts, _ = _inboxes(credential)
    if not accounts.get(inbox_id):
        raise MailError("Could not verify this active BotsInbox address.")
    return {"account_id": inbox_id, "handle": accounts[inbox_id]}


def provision(credential, member_id, name, client_id, *, local_part=None, check=None, before_write=None):
    """Create only an explicitly chosen alias. A previous default is recoverable on retry.

    Studio accepts 3–32 lowercase ASCII letters, digits or single internal
    hyphens. A conflict never authorizes a replacement address or a second POST.
    """
    mail._member(member_id, name, client_id)
    recovering = local_part is None
    if recovering:
        # Older callers could omit the alias. Look up an existing receipt after
        # an interruption, but never create a synthesized address on a miss.
        stem = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
        stem = re.sub("[^a-z0-9]+", "-", stem).strip("-")[:12].rstrip("-") or "member"
        tag = sha256(f"{client_id}\0{member_id}".encode()).hexdigest()[:12]
        local_part = f"studio-{stem}-{tag}"
    if (not isinstance(local_part, str) or not 3 <= len(local_part) <= 32
            or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", local_part)):
        raise MailError("Use 3–32 lowercase letters or digits with optional single internal hyphens.")
    address = local_part + "@botsinbox.com"
    accounts, addresses = _inboxes(credential)
    for ident, active in accounts.items():
        if active == address:
            return {"account_id": ident, "handle": address}
    if recovering:
        raise MailError("Choose an individual mailbox alias before creating an inbox.")
    if address in addresses:
        raise MailError("The selected BotsInbox address is unavailable.")
    if check:
        check()
    if before_write:
        before_write()
    created = mail._request(HOST, credential, "/v0/inboxes", body={"local_part": local_part})
    if not isinstance(created, dict) or created.get("address") != address:
        raise MailError("BotsInbox did not confirm the requested address.")
    if check:
        check()
    owner = identity(credential, created.get("id"))
    if owner["handle"] != address:
        raise MailError("Could not confirm the requested address in this BotsInbox account.")
    return owner


def _received(row, owner):
    if not isinstance(row, dict):
        raise MailError("Invalid BotsInbox message.")
    if (row.get("inbox_id", owner["account_id"]) != owner["account_id"]
            or row.get("to_addr", owner["handle"]) != owner["handle"]):
        raise MailError("The message does not belong to this BotsInbox address.")
    if row.get("test") or row.get("spam") or row.get("blocked"):
        return False
    # BotsInbox is receive-only. Refuse conflicting direction metadata.
    return row.get("direction", "received") in ("incoming", "inbound", "received")


def _time(row):
    return mail._at(row.get("received_at"))


def _possible_invitation(row):
    code = row.get("extracted_code")
    return (not row.get("prompt_injection_suspected") and row.get("has_attachments") in (True, 1)
            and (code in (None, "") or re.fullmatch(r"[0-9]{8,9}", str(code)) is not None))


def _calendar_link(summary, message, text):
    """Only the owner may see this URL. No body, dial-in number, PIN or sender."""
    attachments = message.get("attachments")
    if (not isinstance(text, str) or len(text) > 32768 or not _possible_invitation(message)
            or not isinstance(attachments, list)
            or not any(isinstance(a, dict) and isinstance(a.get("content_type"), str)
                       and a["content_type"].split(";")[0].strip().lower() == "text/calendar"
                       for a in attachments)):
        return ""
    url = mail._meeting(text)
    plain = mail._LINK.sub("", mail._plain(text))
    pin = re.search(r"\b(?:phone|dial(?:[ -]?in)?)\b.{0,160}?(\bpin\s*[:#-]?\s*[0-9][0-9 .-]*[0-9])",
                    plain, re.IGNORECASE)
    if not url or not pin or not re.search(r"\b(?:join|google meet)\b", plain, re.IGNORECASE):
        return ""
    # The issuer may extract only eight digits from a nine-digit dial PIN.
    # Any code in either response must fit that exact PIN, never another field.
    digits = re.sub(r"\D", "", pin.group(1))
    if len(digits) not in (8, 9) or any(
            code not in (None, "") and str(code) not in digits
            for code in (summary.get("extracted_code"), message.get("extracted_code"))):
        return ""
    other = plain[:pin.start(1)] + " " + plain[pin.end():]
    if mail._PRIVATE.search(other) or any(mail._PRIVATE.search(mail._plain(row.get("subject")))
                                          for row in (summary, message)):
        return ""
    return url


def read(credential, inbox_id, *, since=None, check=None, expected=None):
    """Read an inclusive, oldest-first batch. Never advance past an unknown gap."""
    since = mail._since(since)
    owner = identity(credential, inbox_id)
    if expected and owner["handle"].casefold()!=expected.casefold():
        raise MailError("The inbox address changed.")
    path = "/v0/inboxes/" + quote(inbox_id, safe="") + "/messages"
    params = {"limit": _PAGE}
    if since:
        params["since"] = mail._after(since)
    if check:
        check()
    data = mail._request(HOST, credential, path, params=params)
    if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
        raise MailError("Could not verify the BotsInbox message list.")
    # Newest-first listings document only a forward cursor. A full page may
    # conceal older mail. Keep the previous watermark and surface the gap.
    rows = data["messages"]
    if (data.get("has_more") or data.get("next_page_token")
            or (len(rows) >= _PAGE and not any(_time(row) < since for row in rows if isinstance(row, dict)))):
        raise MailError("The BotsInbox listing may be incomplete. Review older mail before resuming.")
    candidates = {}
    for row in rows:
        if _received(row, owner) and (at := _time(row)) >= since:
            mail._candidate(candidates, row.get("id"), at, row)
    items = []
    for ident, (at, summary) in mail._oldest(candidates, since):
        withheld = summary is None or mail._private(summary)
        if withheld and (summary is None or not _possible_invitation(summary)):
            items.append(mail._hidden(ident, at))
            continue
        if check:
            check()
        message = mail._request(HOST, credential, "/v0/messages/" + quote(ident, safe=""))
        if not _received(message, owner):
            continue
        if (message.get("id") != ident or _time(message) != at
                or message.get("from_addr") != summary.get("from_addr")):
            raise MailError("The requested BotsInbox message could not be confirmed.")
        # The scoped listing supplies the immutable message ID. Neither the
        # summary nor the detail contract requires an explicit inbox_id.
        if "inbox_id" not in message and "inbox_id" not in summary and not summary.get("from_addr"):
            raise MailError("Could not confirm this message's BotsInbox recipient.")
        text = message.get("body_text_clean") or message.get("text_body") or message.get("body_text")
        if url := _calendar_link(summary, message, text):
            items.append({**mail._hidden(ident, at), "calendar": True, "title": "Google Meet invitation",
                          "text": "Invitation details withheld for owner review.", "url": url})
        elif withheld:
            items.append(mail._hidden(ident, at))
        else:
            items.append(mail._item(ident, at, message, sender=message.get("from_addr"), text=text))
    return {**owner, "items": items}
