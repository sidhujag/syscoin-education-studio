"""BotsInbox account selection and inbox creation for Studio and independent operators."""
from hashlib import sha256
import re
import unicodedata

from . import client_mail as mail
from .client_mail import MailError


HOST = "api.botsinbox.com"
_PAGE = 50


def _inboxes(credential, *, transport=mail):
    data = transport._request(HOST, credential, "/v0/inboxes")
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


def identity(credential, inbox_id, *, lookup=_inboxes):
    """Verify an active immutable ID against this tenant's authorized inboxes."""
    mail._id(inbox_id)
    accounts, _ = lookup(credential)
    if not accounts.get(inbox_id):
        raise MailError("Could not verify this active BotsInbox address.")
    return {"account_id": inbox_id, "handle": accounts[inbox_id]}


def provision(credential, member_id, name, client_id, *, local_part=None, check=None, before_write=None,
              lookup=_inboxes, transport=mail):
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
    accounts, addresses = lookup(credential)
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
    created = transport._request(HOST, credential, "/v0/inboxes", body={"local_part": local_part})
    if not isinstance(created, dict) or created.get("address") != address:
        raise MailError("BotsInbox did not confirm the requested address.")
    if check:
        check()
    owner = identity(credential, created.get("id"), lookup=lookup)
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
