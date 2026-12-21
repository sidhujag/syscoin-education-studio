"""Private AgentMail receipt binding and single-recipient plain-text transport.

The caller owns consent, grants, loop ceilings, Stop and the durable dispatch
claim. A screened inquiry permits considering a response, never a campaign.
"""
from hashlib import sha256
import json
import re
from urllib.parse import quote

from . import org_mail as mail, text_rules
from .org_mail import Refused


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


def _installed(db, table):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()


def suppress(db, row, digest):
    """A recipient preference follows the native account, even after relinking."""
    if row["provider"].partition(":")[0] == "agentmail":
        db.execute("CREATE TABLE IF NOT EXISTS org_mail_optouts(digest TEXT PRIMARY KEY) WITHOUT ROWID")
        db.execute("INSERT OR IGNORE INTO org_mail_optouts VALUES(?)", (digest,))


def _identity(row):
    return _hash(row["member_id"], row["provider"], row["account_id"], row["handle"].lower())


def record(db, row, source, item, added):
    """Only a newly inserted notification gets authority. A later disagreement withdraws it."""
    origin = item.get("_origin")
    if origin and added:
        db.execute("""CREATE TABLE IF NOT EXISTS org_mail_origins(
            notice INTEGER PRIMARY KEY REFERENCES org_notifications(id) ON DELETE CASCADE,
            identity TEXT NOT NULL, message_id TEXT NOT NULL, thread TEXT NOT NULL, binding TEXT NOT NULL)""")
        db.execute("""INSERT INTO org_mail_origins SELECT id,?,?,?,? FROM org_notifications
            WHERE member_id=? AND channel='email' AND source=? AND NOT redacted AND calendar=0""",
            (_identity(row), *origin, row["member_id"], source))
    elif not added and _installed(db, "org_mail_origins"):
        db.execute("""DELETE FROM org_mail_origins WHERE notice IN (SELECT id FROM org_notifications
            WHERE channel='email' AND member_id=? AND source=?) AND binding!=?""",
            (row["member_id"], source, origin[2] if origin else ""))


def account(db, actor, *, verified_at=None):
    """One active AgentMail slot. Outgoing correspondence also requires a recent, settled poll."""
    return db.execute("""SELECT a.*,p.revision FROM org_accounts a JOIN org_members m ON m.id=a.member_id
        JOIN org_mail_pool p ON p.provider=a.provider AND p.enabled=1 AND p.revision>0
        WHERE a.channel='email' AND a.member_id=? AND m.active AND a.provider IN ('agentmail','agentmail:'||m.id)
        AND a.key_ref=a.provider AND a.issue='' AND NOT EXISTS(SELECT 1 FROM org_reading WHERE member_id=m.id)
        AND (?2 IS NULL OR (a.lease IS NULL AND a.checked_at>?2-300 AND a.checked_at<=?2))""",
        (actor, verified_at)).fetchone()


def _senders(db, account, addresses):
    """Check only the requested opt-out keys for this account in the same transaction."""
    allowed = {}
    if not account:
        return allowed
    for address in addresses:
        try:
            name = mail._address(address).lower()
        except ValueError:
            continue
        if not _loop(name, account["handle"]):
            allowed[address] = name
    if allowed and _installed(db, "org_mail_optouts"):
        keys = {name: _hash(account["account_id"], name) for name in set(allowed.values())}
        denied = {row[0] for row in db.execute("""SELECT digest FROM org_mail_optouts
            WHERE digest IN (SELECT value FROM json_each(?))""", (json.dumps(list(keys.values())),))}
        if denied:
            return {s: name for s, name in allowed.items() if keys[name] not in denied}
    return allowed


def blocked(db, actor, address):
    return not _senders(db, account(db, actor), [address])


def replies(db, actor, now):
    """For internal queue selection only. Keep native IDs and account details server-side."""
    row = account(db, actor)
    if not row or not _installed(db, "org_mail_origins"):
        return []
    rows = db.execute("""SELECT n.id,n.at,o.message_id,n.sender,n.title,n.body,n.source,o.thread,o.binding,n.calendar
        FROM org_notifications n JOIN org_mail_origins o ON o.notice=n.id
        WHERE n.member_id=? AND n.channel='email' AND NOT n.redacted AND n.calendar=0 AND o.identity=?
        AND n.at BETWEEN ? AND ? ORDER BY n.at DESC,n.id DESC""",
        (actor, _identity(row), now-7*86400, now)).fetchall()
    allowed = _senders(db, row, {r["sender"] for r in rows})
    return [dict(r, sender=allowed[r["sender"]], calendar=False) for r in rows
            if r["sender"] in allowed and r["sender"].lower() == allowed[r["sender"]]
            and r["source"] == "v2:"+sha256(r["message_id"].encode()).hexdigest()]


def _verify(credential, inbox_id, expected, recipient, source, binding):
    owner = mail.identity(credential, inbox_id)
    if owner["handle"].lower() != expected:
        raise Refused("The verified inbox changed.")
    base = "/v0/inboxes/" + quote(inbox_id, safe="") + "/messages/"
    if not source:
        return base, None
    message = mail._request(mail.HOST, credential, base + quote(mail._id(source), safe=""))
    if message.get("message_id") != source or not mail._received(message, inbox_id):
        raise Refused("The original message is unavailable.")
    item = mail._item(source, mail._at(message["timestamp"]), message, sender=message.get("from"),
                      text=message.get("extracted_text") or message.get("text"))
    origin = screen(item, message, owner).get("_origin")
    if not origin or item["sender"].lower() != recipient or binding != origin[2]:
        raise Refused("The original message or recipient changed.")
    return base, origin[1]


def send(credential, inbox_id, *, expected, to, subject, text, message_id="", consent_id="",
         binding="", before_send):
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
        path, thread = _verify(credential, inbox_id, expected, recipient, source, binding)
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
            return ident
    except Refused:
        raise
    except (ValueError, TypeError, KeyError, AttributeError):
        if not dispatched:
            raise Refused("Could not authorize the mail request.") from None
    raise mail.MailError("The mail provider did not confirm the send.")
