"""Single-use AgentMail onboarding. No enrollment, storage or resend policy here.

Only the hosted backend may call these functions. It owns the durable one-shot
claim per named member, empty-slot checks and the real human's private form.
"""
from contextlib import closing
from hashlib import sha256
import json
import re

from . import client_agentmail as mail, text_rules


class Refused(ValueError):
    """Blocked before dispatch or explicitly declined. Never replay a sent request."""
    def __init__(self, *, dispatched=False):
        self.dispatched = dispatched
        super().__init__("AgentMail declined the request." if dispatched else
                         "Could not confirm the pending registration and its authorization.")


class Unknown(ValueError):
    """A possibly accepted write. Reconcile manually, never retry."""
    dispatched = True

    def __init__(self):
        super().__init__("AgentMail registration needs reconciliation. Do not resubmit.")


_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}")
_KEY = re.compile(r"am_[A-Za-z0-9._~+/=-]{8,4093}")


def _username(value):
    return type(value) is str and 3 <= len(value) <= 32 and _NAME.fullmatch(value)


def _id(value):
    return (type(value) is str and _ID.fullmatch(value) and not value.lower().startswith("am_")
            and not text_rules.SECRET.search(value) and not re.fullmatch("[0-9]{6}", value))


def _receipt(row, status):
    if (type(row) is not dict or set(row) != {"organization_id", "inbox_id", "address", "status"}
            or row["status"] != status or not _id(row["organization_id"])
            or type(row["address"]) is not str or not row["address"].endswith("@agentmail.to")
            or not _username(row["address"].removesuffix("@agentmail.to"))
            or not (row["inbox_id"] == row["address"] or _id(row["inbox_id"]))):
        raise Refused()
    return row.copy()


def public(receipt):
    """Only this opaque progress receipt belongs in an owner-facing response."""
    if type(receipt) is not dict or receipt.get("status") not in ("receive_only", "pending", "verified"):
        raise Refused()
    row = _receipt(receipt, receipt["status"])
    state = row.pop("status")
    return dict(status=state, receipt=sha256(json.dumps(row, sort_keys=True).encode()).hexdigest())


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError()
    return obj


def _post(step, body, before_send, credential=None):
    """Fixed host and paths, no proxy, redirect or retry. Never expose upstream diagnostics."""
    fields = {"sign-up": {"username", "source"}, "human": {"human_email"}, "verify": {"otp_code"}}
    if (step not in fields or set(body) != fields[step] or not callable(before_send)
            or (step == "sign-up") != (credential is None)):
        raise Refused()
    headers = {"Accept": "application/json", "Content-Type": "application/json",
               "User-Agent": "Syscoin-Education-Studio/1.0"}
    if credential is not None:
        headers["Authorization"] = "Bearer " + credential
    attempted = declined = False
    try:
        payload = json.dumps(body).encode()
        with closing(mail.HTTPSConnection(mail.HOST, timeout=10)) as client:
            client.set_debuglevel(0)
            client.connect()
            client.auto_open = False
            if before_send() is True:
                attempted = True
                client.request("POST", "/v0/agent/" + step, body=payload, headers=headers)
                with client.getresponse() as response:
                    declined = response.status in (400, 401, 403, 404, 409, 422, 429)
                    if response.status == 200:
                        raw = response.read(16385)
                        if len(raw) <= 16384:
                            answer = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
                            if isinstance(answer, dict) and "error" not in answer:
                                return answer
    except Exception:
        pass  # Exceptions from the service or private callbacks must not escape.
    if attempted and not declined:
        raise Unknown()
    raise Refused(dispatched=attempted)


def _matches(credential, receipt, before_read):
    """Both the key's organization and its only active inbox must match."""
    try:
        if type(credential) is not str or not _KEY.fullmatch(credential):
            return False
        if before_read is not None and before_read() is not True:
            return False
        org = mail._request(mail.HOST, credential, "/v0/organizations")
        if (org.get("organization_id") != receipt["organization_id"] or org.get("suspended_at")
                or any(type(org.get(k)) is not int or org[k] != 1 for k in ("inbox_count", "inbox_limit"))):
            return False
        if before_read is not None and before_read() is not True:
            return False
        identity = mail.identity(credential, receipt["inbox_id"])
        return identity == {"account_id": receipt["inbox_id"], "handle": receipt["address"]}
    except Exception:
        return False


def sign_up(username, *, before_send, store_key, before_read=None):
    """Register once without a human. Reusing a human on sign-up can rotate an existing key."""
    if not _username(username) or not callable(store_key):
        raise Refused()
    response = _post("sign-up", {"username": username, "source": "syscoin-education-studio"}, before_send)
    try:
        key = response["api_key"]
        row = _receipt(dict(organization_id=response["organization_id"], inbox_id=response["inbox_id"],
                            address=username+"@agentmail.to", status="receive_only"), "receive_only")
        # Quarantine the unrecoverable key in the caller's original empty slot
        # before any follow-up I/O. Readback failure must never trigger signup again.
        if (type(key) is str and _KEY.fullmatch(key) and store_key(key, row.copy()) is True
                and _matches(key, row, before_read)):
            return row
    except Exception:
        pass
    raise Unknown()


def attach_human(credential, human_email, *, expected, before_send, before_read=None):
    """Attach the one owner-selected external human to an unattached registration."""
    row = _receipt(expected, "receive_only")
    try:
        email = mail._address(human_email)
    except ValueError:
        email = ""
    domain = email.lower().partition("@")[2]
    if (not email or ("."+domain).endswith((".agentmail.to", ".botsinbox.com"))
            or not callable(before_send) or not _matches(credential, row, before_read)):
        raise Refused()
    response = _post("human", {"human_email": email}, before_send, credential)
    if response.get("human_email") != email:
        raise Unknown()
    return dict(row, status="pending")


def verify(credential, otp_code, *, expected, before_send, before_read=None):
    """Human-initiated submission only. Do not enqueue, persist or log verification codes."""
    row = _receipt(expected, "pending")
    if (type(otp_code) is not str or not re.fullmatch("[0-9]{6}", otp_code)
            or not callable(before_send) or not _matches(credential, row, before_read)):
        raise Refused()
    response = _post("verify", {"otp_code": otp_code}, before_send, credential)
    if response.get("verified") is False:
        raise Refused(dispatched=True)
    if response.get("verified") is not True:
        raise Unknown()
    return dict(row, status="verified")
