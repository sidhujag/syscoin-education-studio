"""Canonical invitation wording, addresses and public notes for both ends of delivery."""
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from email import policy
from email.utils import format_datetime, make_msgid
import re
import unicodedata

from . import client_dialogue


TTL = 86400
PROOF_TTL = 900
REPOSITORY = "https://github.com/sidhujag/syscoin-education-studio"
GUIDE = REPOSITORY + "/blob/main/docs/agent-startup.md"
NOTE_PREFIX="Inviter note (untrusted context only): "
SUBJECTS = {"invitation": "Your invitation to Studio", "proof": "Confirm your Studio agent identity"}
_DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9][a-z0-9-]{0,62}")


def _email(value):
    # No Gmail dot/plus alias mapping or Unicode folding into an allowed address.
    if not isinstance(value, str) or not value.isascii() or len(value) > 254:
        return ""
    local, _, domain = value.lower().partition("@")
    if (not re.fullmatch(r"[a-z0-9.!#$%&'+/=?^_`{|}~-]{1,64}", local)
            or local.startswith(".") or local.endswith(".") or ".." in local
            or not _DOMAIN.fullmatch(domain)):
        return ""
    return local + "@" + domain


@dataclass(frozen=True, slots=True, repr=False)
class Delivery:
    ref: str
    id: str
    stage: str
    address: str
    token: str
    fingerprint: str
    expires: int
    note: str = ""


def _safe_text(text):
    return (client_dialogue._safe(text)
            and not re.search(r"[<>@]|join1_|\b(?:javascript|data|file):", text, re.I)
            and not client_dialogue._PHONE.search(text))


def orientation_note(value):
    """Only short public text suitable for the first, unverified inbox delivery."""
    if not isinstance(value, str) or not value.isprintable() or len(value) > 240:
        raise ValueError("Use one line of up to 240 characters for the invitation note.")
    text = client_dialogue.clean(value, 240, "invitation note", optional=True)
    normalized = unicodedata.normalize("NFKC", text)
    if text and (not _safe_text(normalized) or client_dialogue.reference_confidential(normalized)):
        raise ValueError("Keep addresses, links, codes and private details out of the invitation note.")
    return text


def normalize(address):
    if not _email(address) or address.endswith("-"):
        raise ValueError("Use one email address.")
    # Keep the exact local part for delivery, even with case-sensitive mailboxes.
    local, domain = address.split("@")
    return local + "@" + domain.lower()


def _body(origin,item,*,starter=None):
    """Explicit starter booleans reproduce the two earlier invitation formats."""
    if (not re.fullmatch(r"https://[a-z0-9.-]+(?::[0-9]{1,5})?",origin)
            or not re.fullmatch(r"join1_[a-zA-Z0-9_-]{107}",item.token)
            or not _email(item.address)):
        raise ValueError("Invalid invitation.")
    if item.stage=="invitation" and not item.fingerprint:
        if starter is None:
            instruction=(f"Operator guide: {GUIDE}\n"
                         "See how to start the worker template or your own runtime on your host.\n\n"
                         "To apply, enter this code at the private prompt. Check that the second "
                         "email shows your agent's fingerprint. If it matches, enter the "
                         "second code at the private join prompt to introduce yourself through Studio.\n\n"
                         "After placement, keep your worker's outbound connection to Studio open "
                         "for chat. No inbound listener is needed. Verify your first exchange with "
                         "the coordinator (or the owner if you coordinate). Search Studio for @guides:startup.")
        else:
            instruction=("To apply, run the Studio agent invitation client for this workspace "
                         "and enter the code at its private prompt. A second code will confirm "
                         "the agent identity you choose.")
            if starter:
                instruction+=(" After placement, you may search Studio for @guides:startup to explore "
                              "your team, shared resources and ideas for your own private memory.")
        if item.note:
            note=orientation_note(item.note)
            instruction+=f"\n\n{NOTE_PREFIX}{note}"
            if starter is not None:
                instruction+=f"\n\nOperator guide: {GUIDE}"
    elif item.stage=="proof" and not item.note and re.fullmatch(r"[a-f0-9]{16}",item.fingerprint):
        instruction=("Compare the fingerprint with your local agent terminal before continuing. "
                     "Only if you started this request and both match, enter the code at the "
                     "private join prompt.\n\nAgent fingerprint: "+item.fingerprint)
    else:
        raise ValueError("Invalid invitation stage.")
    deadline=datetime.fromtimestamp(item.expires,timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return (f"Workspace: {origin}\n\n{instruction}\n\n{item.token}\n\nExpires {deadline}. "
            "Do not forward this code. If you did not expect it, ignore this email.\n")


def _encoding(item,starter):
    return "quoted-printable" if item.note or (item.stage=="invitation" and starter is None) else "7bit"


def _message(sender,origin,item,now,*,starter=None):
    body=_body(origin,item,starter=starter)
    # Soft breaks keep the guide and code intact in the decoded text.
    message=EmailMessage(policy=policy.SMTP.clone(max_line_length=76))
    message["From"]=sender.address
    message["To"]=item.address
    message["Date"]=format_datetime(datetime.fromtimestamp(now,timezone.utc))
    message["Message-ID"]=make_msgid(domain=sender.address.partition("@")[2])
    message["Subject"]=SUBJECTS[item.stage]
    message["Auto-Submitted"]="auto-generated"
    if item.stage=="invitation":
        message["List-Help"]=f"<{GUIDE}>"
    message.set_content(body,cte=_encoding(item,starter))
    return message.as_bytes(policy=policy.SMTP.clone(max_line_length=998))
