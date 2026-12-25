"""Shared inbox transport, provider errors and validation. No workspace or key storage."""
from contextlib import closing
from datetime import datetime, timezone
from http.client import HTTPException, HTTPSConnection
import json
import re
from urllib.parse import urlencode


HOST = "api.agentmail.to"
_MAX_SIZE = 1_250_000
_EMAIL = re.compile(r"[A-Za-z0-9_+%.-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")


class MailError(ValueError):
    """Safe to display. Upstream bodies, headers and exceptions are private."""


class MailCapacity(MailError):
    """The provider explicitly refused a creation because the account is full."""


class Refused(MailError):
    """An explicit refusal, distinct from an unconfirmed provider write."""


def _request(host, credential, path, *, params=None, body=None, before_send=None, before_read=None, connect=None):
    """One direct HTTPS call. Sending requires the separate outbound authority gate."""
    if host not in (HOST, "api.botsinbox.com") or not path.startswith("/v0/"):
        raise MailError("Unsupported inbox provider.")
    if not isinstance(credential, str) or not re.fullmatch(r"[A-Za-z0-9._~+/=-]{8,4096}", credential):
        raise MailError("Provide an API key for the connected mail organization.")
    target = path + ("?" + urlencode(params) if params else "")
    headers = {"Accept": "application/json", "Authorization": "Bearer " + credential,
               "User-Agent": "Syscoin-Education-Studio/1.0"}
    payload = None
    if before_read is not None and (host != HOST or not callable(before_read) or body is not None
                                    or before_send is not None):
        raise MailError("Unsupported guarded inbox read.")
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
        with closing((connect or HTTPSConnection)(host, timeout=10)) as client:
            client.set_debuglevel(0)
            if before_send is not None or before_read is not None:
                client.connect()
                client.auto_open = False
                guard = before_send if before_send is not None else before_read
                decision = guard()
                if before_read is not None and decision is False:
                    raise MailError("The inbox permission changed.")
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
