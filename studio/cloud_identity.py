"""Google Identity Services for a single hosted Studio process.

The HTTP layer owns origin checks and cookies. It must supply the nonce from
its HttpOnly challenge cookie, never a nonce or role asserted by the client.
Only the first binding of an allowed email to a Google subject is durable.
A process restart discards all browser sessions and outstanding challenges.
"""

from contextlib import closing
from dataclasses import dataclass
from functools import partial
import hashlib
import re
import secrets
import sqlite3
import threading
import time


NONCE_SECONDS = 300
FRESH_SECONDS = 300
SESSION_SECONDS = 8 * 60 * 60
_MAX_CHALLENGES = 1024
_MAX_SESSIONS_PER_ACCOUNT = 8
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
_CLIENT = re.compile(r"[a-zA-Z0-9_-]{1,255}\.apps\.googleusercontent\.com")
_ISSUERS = ("accounts.google.com", "https://accounts.google.com")
_DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9][a-z0-9-]{0,62}")


class Denied(ValueError):
    """All failed identity checks share the same public response."""

    def __init__(self):
        super().__init__("Google sign-in was not accepted.")


class Unavailable(RuntimeError):
    """Neither a failed key lookup nor a failed binding may grant access."""

    def __init__(self):
        super().__init__("Sign-in is temporarily unavailable.")


@dataclass(frozen=True, slots=True)
class Principal:
    email: str
    role: str
    expires_at: int
    fresh_until: int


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


def _key(token):
    if isinstance(token, str) and _TOKEN.fullmatch(token):
        return hashlib.sha256(token.encode("ascii")).digest()


def _verify(credential, client_id):
    # Keep the optional cloud dependencies out of the local desktop service.
    try:
        import requests
        from google.auth import exceptions
        from google.auth.transport.requests import Request
        from google.oauth2 import id_token
    except ImportError:
        raise Unavailable() from None
    try:
        # The library fetches Google's certificates. The credential is
        # verified locally and is never sent to a token inspection endpoint.
        with requests.Session() as http:
            http.trust_env = False
            request = partial(Request(session=http), timeout=5, allow_redirects=False)
            return id_token.verify_oauth2_token(credential, request, audience=client_id)
    except (exceptions.TransportError, OSError):
        raise Unavailable() from None
    except (exceptions.GoogleAuthError, ValueError, TypeError, KeyError, AttributeError,
            RecursionError, OverflowError):
        # Library diagnostics can contain input. Never propagate them.
        raise Denied() from None


class Identity:
    def __init__(self, client_id, owner, viewers, *, bindings_path=None, clock=time.time):
        if not isinstance(client_id, str) or not _CLIENT.fullmatch(client_id):
            raise ValueError("Configure one Google Web client ID.")
        self.client_id = client_id
        if not isinstance(viewers, (list, tuple, set, frozenset)):
            raise ValueError("Configure a list of viewer email addresses.")
        owner = _email(owner)
        allowed = {_email(viewer) for viewer in viewers}
        if not owner or "" in allowed or owner in allowed:
            raise ValueError("Configure a single owner and distinct viewer addresses.")
        self._roles = {owner: "owner", **dict.fromkeys(allowed, "viewer")}
        self._clock = clock
        self._lock = threading.Lock()
        self._challenges = {}
        self._sessions = {}
        self._generation = 0
        self._revoked = {}
        self._bindings_path = bindings_path
        self._bindings = {}

    def _bind(self, email, subject):
        """Refuse a reassigned address or a subject changing to another allowed role."""
        address = hashlib.sha256(email.encode("ascii")).digest()
        account = hashlib.sha256(subject.encode("ascii")).digest()
        if address in self._bindings:
            if self._bindings[address] != account:
                raise Denied()
            return
        if account in self._bindings.values():
            raise Denied()
        if self._bindings_path is not None:
            try:
                with closing(sqlite3.connect(self._bindings_path, timeout=2)) as db, db:
                    db.execute("""CREATE TABLE IF NOT EXISTS cloud_google_accounts(
                        address BLOB PRIMARY KEY NOT NULL, account BLOB UNIQUE NOT NULL)""")
                    db.execute("INSERT INTO cloud_google_accounts VALUES (?, ?) ON CONFLICT DO NOTHING",
                               (address, account))
                    if not db.execute("SELECT 1 FROM cloud_google_accounts WHERE address=? AND account=?",
                                      (address, account)).fetchone():
                        raise Denied()
            except sqlite3.Error:
                raise Unavailable() from None
        self._bindings[address] = account

    def nonce(self):
        """Return a single-use challenge for both the GIS widget and its browser cookie."""
        with self._lock:
            now = int(self._clock())
            self._challenges = {k: v for k, v in self._challenges.items() if v[0] + NONCE_SECONDS > now}
            if len(self._challenges) >= _MAX_CHALLENGES:
                raise Unavailable()
            nonce = secrets.token_urlsafe(32)
            self._challenges[_key(nonce)] = (now, self._generation)
            return nonce

    def login(self, credential, nonce, *, current=None):
        """Consume a challenge once, including on failure. Rotate a current session in place."""
        previous = _key(current)
        with self._lock:
            now = int(self._clock())
            challenge = self._challenges.pop(_key(nonce), None)
            if not challenge or not challenge[0] <= now < challenge[0] + NONCE_SECONDS:
                raise Denied()
            original = self._sessions.get(previous)
            if original and now >= original.expires_at:
                original = None
        if not isinstance(credential, str) or not 0 < len(credential) <= 16384 or not credential.isascii():
            raise Denied()
        # No session lock while the verifier fetches public certificates.
        claims = _verify(credential, self.client_id)
        if (not isinstance(claims, dict) or claims.get("iss") not in _ISSUERS
                or claims.get("aud") != self.client_id or claims.get("azp", self.client_id) != self.client_id
                or claims.get("email_verified") is not True or claims.get("nonce") != nonce):
            raise Denied()
        email = _email(claims.get("email"))
        subject = claims.get("sub")
        domain = claims.get("hd")
        # Google is authoritative for Gmail and managed Workspace accounts.
        # A verified external mailbox alone may have changed owners.
        if (email not in self._roles or not isinstance(subject, str) or not re.fullmatch(r"[!-~]{1,255}", subject)
                or (not email.endswith("@gmail.com") and
                    not (isinstance(domain, str) and domain.isascii() and _DOMAIN.fullmatch(domain.lower())))):
            raise Denied()
        issued, expires = claims.get("iat"), claims.get("exp")
        with self._lock:
            now = int(self._clock())
            if (type(issued) is not int or type(expires) is not int
                    or not issued <= now < min(expires, issued + FRESH_SECONDS)
                    or not challenge[0] <= now < challenge[0] + NONCE_SECONDS
                    or challenge[1] < self._revoked.get(email, 0)):
                raise Denied()
            if original and (original.email != email or original.expires_at <= now
                             or self._sessions.get(previous) is not original):
                raise Denied()
            self._bind(email, subject)
            self._sessions.pop(previous, None)
            self._sessions = {k: v for k, v in self._sessions.items() if v.expires_at > now}
            same = [k for k, v in self._sessions.items() if v.email == email]
            if len(same) >= _MAX_SESSIONS_PER_ACCOUNT:
                del self._sessions[same[0]]
            token = secrets.token_urlsafe(32)
            principal = Principal(email, self._roles[email], now + SESSION_SECONDS,
                                  min(expires, issued + FRESH_SECONDS))
            self._sessions[_key(token)] = principal
            return token, principal

    def validate(self, token, *, fresh=False):
        """A fresh session requires a recent Google assertion, never just recent activity."""
        with self._lock:
            key = _key(token)
            user = self._sessions.get(key)
            now = int(self._clock())
            if not user or not user.expires_at - SESSION_SECONDS <= now < user.expires_at:
                self._sessions.pop(key, None)
                return None
            return user if not fresh or now < user.fresh_until else None

    def logout(self, token, *, all_sessions=False):
        """Revoke only this browser, or this account's sessions and pending logins."""
        with self._lock:
            user = self._sessions.pop(_key(token), None)
            if all_sessions and user and int(self._clock()) < user.expires_at:
                self._generation += 1
                self._revoked[user.email] = self._generation
                self._sessions = {k: v for k, v in self._sessions.items() if v.email != user.email}
