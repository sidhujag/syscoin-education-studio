"""Private AgentMail receipt binding and single-recipient plain-text transport.

The caller owns consent, grants, loop ceilings, Stop and the durable dispatch
claim. A screened inquiry permits considering a response, never a campaign.
"""
from hashlib import sha256
import json
import re
from urllib.parse import quote

from . import client_agentmail as mail, text_rules
from .client_mail import Refused


_AUTOMATED = re.compile(r"^(?:no[._-]?reply|do[._-]?not[._-]?reply|mailer[._-]?daemon|postmaster|"
                        r"bounces?|auto[._-]?(?:reply|response))(?:[+._-]|$)", re.I)
_STOP = re.compile(
    r"\b(?:(?<!not )(?<!n't )(?<!n’t )(?<!dont )(?<!never )(?:unsubscribe|opt[ -]?out|remove me|take me off|"
    r"stop (?:sending|contacting|e-?mailing|mailing|messaging))|"
    r"(?:do not|don['’]?t|never) (?:contact|e-?mail|message|send|write)|"
    r"(?:dar|da|dad|de|den)me de baja|"
    r"no (?:me|nos) (?:escrib(?:a[ns]?|[aá]is)|(?:env[ií]|contact|mand)[eé](?:[ns]|is)?|"
    r"vuelva[ns]? a (?:escribir|contactar|enviar|mandar))|"
    r"(?:(?<!no )dej(?:ad?|en?) de|no vuelva[ns]? a) "
    r"(?:(?:enviar|mandar|escribir|contactar)(?:me|nos)|(?:enviar|mandar) (?:e-?mails?|correos?|mensajes?))|"
    r"(?:(?:ya )?no (?:m[aá]s|(?:quiero|deseo|queremos|deseamos)(?: (?:seguir )?recibir)?(?: m[aá]s)?)"
    r"|(?<!no )(?:quiero|deseo|queremos|deseamos) dejar de recibir|^dejar de recibir)"
    r"(?: sus| tus| este tipo de| ning[uú]n)? (?:e-?mails?|correos?|mensajes?))\b"
    r"|^(?:please[ ,]+)?stop(?:[ .,!]+(?:now|please|thanks))?[ .,!]*$", re.I)
# A direct request can name the mail itself. Avoid matching questions about
# stopping a node, an email service or a filter that stops incoming mail.
_STOP_MAIL = re.compile(
    r"(?:(?:^|[.!?,;:] *|\b(?:please|kindly) )(?:(?:can|could|would|will) you )?"
    r"(?:(?:please|kindly) )?(?:stop|cease|discontinue)|\bno (?:more|further)|"
    r"\b(?:don['’]?t|do not|no longer) (?:want|wish)(?: to (?:keep )?receiv(?:e|ing))?) "
    r"(?:(?:all|any|these|those|your|the|further|future|more|marketing|promotional|unsolicited) ){0,4}"
    # The request ends at the noun. It can be qualified by any sender,
    # address or topic. Exclude delivery problems and infrastructure work.
    r"(?:e[-‐]?mail(?:s| messages?| communications?| notifications?)?|mail|messages?|communications?|correspondence|contact)\b"
    r"(?! (?:(?:from )?(?:going|getting|landing|ending|being|bouncing)|to (?:go|get|land|end|be|bounce))\b)"
    r"(?! (?:forwarding|routing|filtering|service|server|relay|filters?|delivery|queue|daemon|sync)\b)", re.I)
_AUTO_SUBJECT = re.compile(r"^(?:automated? (?:reply|response)|automatic reply|out of (?:the )?office|"
                           r"delivery status notification|undeliverable|returned mail|mail delivery failed)\b", re.I)


def _hash(*fields):
    return sha256(json.dumps(fields, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def _mailbox(value):
    """One explicit mailbox. Never flatten a list or infer from a display name."""
    if isinstance(value, str) and value.isprintable():
        display = re.fullmatch(r'[^<>@,;]*<([^<>]+)>', value)
        return mail._address(display[1] if display else value).lower()
    raise Refused("A single mailbox is required.")


def _one(values, mailbox):
    return isinstance(values, list) and len(values) == 1 and _mailbox(values[0]) == mailbox


def _stop(row):
    body = row.get("extracted_text") or row.get("text") or row.get("preview")
    first = body.strip().partition("\n")[0] if isinstance(body, str) else ""
    for text in map(mail._plain, (row.get("subject"), first, body)):
        if _STOP.search(text) or _STOP_MAIL.search(text):
            return True
    # Collapsing whitespace can join a greeting or signature to a complete request.
    return isinstance(body, str) and "\n" in body and any(
        _STOP_MAIL.search(mail._plain(line)) for line in body.splitlines() if line)


def _loop(sender, owner):
    local, domain = sender.lower().split("@")
    here, ours = owner.lower().split("@")
    return bool(_AUTOMATED.match(local) or (domain == ours and local.split("+")[0] == here.split("+")[0]))


def _route(row, sender, owner):
    """Delivery alone need not authenticate the From domain. Ignore raw auth headers."""
    auth = row.get("authentication_results")
    domain = sender.split("@")[1]
    if not isinstance(auth, dict) or not any(
            auth.get(k) == "pass" and auth.get(k+"_domain", "").lower() == domain
            for k in ("dmarc", "dkim", "spf")):
        return False
    if (_loop(sender, owner) or not _one(row["to"], owner)
            or row.get("cc") or row.get("bcc") or (row.get("reply_to") not in (None, []) and not _one(row["reply_to"], sender))
            or _AUTO_SUBJECT.search(mail._plain(row.get("subject"))) or not mail._plain(
                row.get("extracted_text") or row.get("text"))):
        return False
    headers = row.get("headers", {})
    lower = {k.lower(): v.strip() for k, v in headers.items()}
    return (len(lower) == len(headers)
            and not any(k.startswith("list-") or k in ("x-autoreply", "x-autorespond", "x-auto-response-suppress")
                        for k in lower)
            and lower.get("auto-submitted", "no").lower() == "no"
            and lower.get("precedence", "").lower() not in ("bulk", "list", "junk", "auto_reply")
            and lower.get("return-path") != "<>"
            and all(_mailbox(lower[k]) == sender for k in ("from", "reply-to", "sender") if k in lower)
            and not {"bounce", "bounced", "rejected", "failed", "auto-reply", "bulk", "complaint"}.intersection(
                label.lower() for label in row["labels"]))


def screen(item, message, owner, summary=None):
    """Attach private routing facts to the adapter's internal notification only."""
    try:
        sender = _mailbox(message["from"])
        account, address = owner["account_id"], owner["handle"].lower()
        if _stop(message) or (summary and _stop(summary)):
            item["_optout"] = _hash(account, sender)
        # _item exposes a URL only for a recognized Meet invitation. Keep
        # opt-outs, but never mint or revalidate an ordinary mail binding.
        elif (not item["redacted"] and not item.get("url") and not item.get("calendar")
              and item["sender"].lower() == sender
              and mail._received(message, account) and _route(message, sender, address)
              and (not summary or (_mailbox(summary.get("from", message["from"])) == sender
                                   and _route({**message, **summary}, sender, address)))):
            ident = mail._id(message["message_id"])
            thread = _hash(account, mail._id(message["thread_id"]))
            binding = _hash(account, address, ident, thread, sender, item["at"], message.get("subject"),
                            message.get("text"), message.get("extracted_text"))
            item["_origin"] = (ident, thread, binding)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        pass  # Missing routing evidence never impedes normal inbound screening.
    return item


def _verify(credential, inbox_id, expected, recipient, source, binding, check=None):
    owner = mail.identity(credential, inbox_id, **({"check":check} if check else {}))
    if owner["handle"].lower() != expected:
        raise Refused("The verified inbox changed.")
    base = "/v0/inboxes/" + quote(inbox_id, safe="") + "/messages/"
    if not source:
        return base, None
    message = mail._request(mail.HOST, credential, base + quote(mail._id(source), safe=""),
                            **({"before_read":check} if check else {}))
    if message.get("message_id") != source or not mail._received(message, inbox_id):
        raise Refused("The original message is unavailable.")
    item = mail._item(source, mail._at(message["timestamp"]), message, sender=message.get("from"),
                      text=message.get("extracted_text") or message.get("text"),private=mail._local_private)
    origin = screen(item, message, owner).get("_origin")
    if not origin or item["sender"].lower() != recipient or binding != origin[2]:
        raise Refused("The original message or recipient changed.")
    return base, origin[1]


def send(credential, inbox_id, **options):
    """Return the accepted message ID without exposing provider metadata."""
    return _send_receipt(credential, inbox_id, **options)["message_id"]


def _send_receipt(credential, inbox_id, *, expected, to, subject, text, message_id="", consent_id="",
                  binding="", before_send, check=None):
    """One authorized AgentMail POST. A receipt confirms API acceptance, never delivery.

    The worker must recheck blocked(), permission and the same eligible source
    inside before_send. An exception other than Refused after dispatch is ambiguous.
    """
    source = message_id or consent_id
    try:
        expected = mail._address(expected).lower()
        recipient = mail._address(to).lower()
        if (not callable(before_send) or _loop(recipient, expected)
                or not isinstance(message_id, str) or not isinstance(consent_id, str) or (message_id and consent_id)
                or bool(source) != bool(binding) or not isinstance(subject, str) or not isinstance(text, str)
                or not text.strip() or len(text) > 6000 or len(subject) > 200 or not subject.isprintable()
                or (not message_id and not subject.strip()) or text_rules.CONTROLS.search(text)
                or text_rules.SECRET.search(subject+" "+text) or text_rules.INLINE_SECRET.search(subject+" "+text)):
            raise Refused("Choose one permitted recipient and a plain-text message.")
        path, thread = _verify(credential, inbox_id, expected, recipient, source, binding, check)
    except (ValueError, TypeError, KeyError, AttributeError):
        raise Refused("Could not verify the inbox, original message and recipient.") from None
    payload = dict(to=[to], text=text, track_opens=False)
    if message_id:
        path += quote(message_id, safe="") + "/reply"
        payload["reply_all"] = False
    else:
        path += "send"
        payload["subject"] = subject

    dispatched = False

    def authorize():
        nonlocal dispatched
        decision = before_send()
        if decision is not None and decision is not True:
            raise Refused("The send permission changed.")
        dispatched = True

    try:
        receipt = mail._request(mail.HOST, credential, path, body=payload, before_send=authorize)
        ident, topic = mail._id(receipt["message_id"]), mail._id(receipt["thread_id"])
        if (dispatched and ident != source and receipt.get("inbox_id", inbox_id) == inbox_id
                and (not message_id or _hash(inbox_id, topic) == thread)):
            return receipt
    except Refused:
        raise
    except (ValueError, TypeError, KeyError, AttributeError):
        if not dispatched:
            raise Refused("Could not authorize the mail request.") from None
    raise mail.MailError("The mail provider did not confirm the send.")
