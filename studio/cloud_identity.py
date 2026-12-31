"""Shared Google sign-in state for short-lived Studio functions.

Store only digests of challenges, browser tokens and Google identities.
Configured roles and current channel membership decide which principal
a session represents. The browser cannot supply a role.
"""

from contextlib import contextmanager
from hashlib import sha256
import json
import re
import secrets
import time

from dataclasses import dataclass
from functools import partial
import hashlib

from .client_invites import _DOMAIN, _email


NONCE_SECONDS = 300
FRESH_SECONDS = 300
SESSION_SECONDS = 8 * 60 * 60
_MAX_CHALLENGES = 1024
_MAX_SESSIONS_PER_ACCOUNT = 8
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
_CLIENT = re.compile(r"[a-zA-Z0-9_-]{1,255}\.apps\.googleusercontent\.com")
_ISSUERS = ("accounts.google.com", "https://accounts.google.com")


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


def _key(token):
    if isinstance(token, str) and _TOKEN.fullmatch(token):
        return hashlib.sha256(token.encode("ascii")).digest()


def _verify(credential, client_id):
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


_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS studio_auth_accounts(
           address BYTEA PRIMARY KEY, subject BYTEA UNIQUE NOT NULL,
           revoked BIGINT NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS studio_auth_challenges(
           nonce BYTEA PRIMARY KEY, scope BYTEA NOT NULL,
           issued BIGINT NOT NULL, generation BIGINT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS studio_auth_sessions(
           id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
           token BYTEA UNIQUE NOT NULL, scope BYTEA NOT NULL,
           address BYTEA NOT NULL REFERENCES studio_auth_accounts(address),
           expires_at BIGINT NOT NULL, fresh_until BIGINT NOT NULL)""",
)


def _digest(value):
    return sha256(value.encode("ascii")).digest()


class Identity:
    def __init__(self, client_id, owner, viewers, *, pool, clock=time.time, participant=None):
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
        self._names = {_digest(address): address for address in self._roles}
        # A different OAuth audience or permission set requires a new sign-in.
        self._scope = _digest(json.dumps([client_id, self._roles], sort_keys=True))
        self.participant = participant
        self._pool, self._clock = pool, clock
        with self._db(write=True) as db:
            for statement in _SCHEMA:
                db.execute(statement)

    @contextmanager
    def _db(self, *, write=False):
        from psycopg import Error
        from .pg_store import Pool
        try:
            open_db = self._pool.session_read if not write and isinstance(self._pool, Pool) else self._pool.connection
            with open_db() as db:
                if write:
                    # Serialize the small auth mutations, including concurrent cold
                    # starts and cap checks. Normal session reads need no lock.
                    db.execute("""SELECT pg_advisory_xact_lock(
                        hashtext(current_schema()::text), hashtext('studio_auth'))""")
                yield db
        except (Error, OSError):
            raise Unavailable() from None

    def nonce(self):
        """Issue a one-time GIS challenge shared by all instances."""
        with self._db(write=True) as db:
            now = int(self._clock())
            db.execute("DELETE FROM studio_auth_challenges WHERE issued<=%s", (now - NONCE_SECONDS,))
            if db.execute("SELECT count(*) FROM studio_auth_challenges").fetchone()[0] >= _MAX_CHALLENGES:
                raise Unavailable()
            nonce = secrets.token_urlsafe(32)
            db.execute("""INSERT INTO studio_auth_challenges(nonce,scope,issued,generation)
                          SELECT %s,%s,%s,coalesce(max(revoked),0) FROM studio_auth_accounts""",
                       (_key(nonce), self._scope, now))
        return nonce

    def _session(self, db, key):
        if key is None:
            return None
        row = db.execute("""SELECT address, expires_at, fresh_until, scope
                            FROM studio_auth_sessions WHERE token=%s""", (key,)).fetchone()
        if row and row[1] - SESSION_SECONDS <= int(self._clock()) < row[1]:
            return row
        return None

    def _grant(self, address):
        """Resolve membership only after returning the connection to the auth pool."""
        email = self._names.get(address)
        if email:
            return email, self._roles[email], self._scope
        if self.participant is None:
            return None
        try:
            person = self.participant(address.hex())
        except Exception:
            raise Unavailable() from None
        if not isinstance(person, str) or not re.fullmatch(r"human-[0-9a-f]{32}", person):
            return None
        # Leaving the last channel retires this public ID. Reinviting the same
        # Google account can never validate a cookie from an earlier membership.
        return person, "participant", _digest(f"participant:{self._scope.hex()}:{person}")

    def _principal(self, row):
        if row:
            grant = self._grant(row[0])
            if grant and grant[2] == row[3]:
                return Principal(grant[0], grant[1], row[1], row[2])
        return None

    def _consume(self, nonce, previous):
        key = _key(nonce)
        if key is None:
            raise Denied()
        # Commit the deletion even if a later claim fails, and never hold a
        # connection or an auth lock while fetching Google's certificates.
        with self._db(write=True) as db:
            challenge = db.execute("""DELETE FROM studio_auth_challenges WHERE nonce=%s AND scope=%s
                                      RETURNING issued,generation""", (key, self._scope)).fetchone()
            original = self._session(db, previous) if challenge else None
        if not challenge or not challenge[0] <= int(self._clock()) < challenge[0] + NONCE_SECONDS:
            raise Denied()
        return challenge, original if self._principal(original) else None

    def _claims(self, credential, nonce):
        if not isinstance(credential, str) or not 0 < len(credential) <= 16384 or not credential.isascii():
            raise Denied()
        claims = _verify(credential, self.client_id)
        if (not isinstance(claims, dict) or claims.get("iss") not in _ISSUERS
                or claims.get("aud") != self.client_id or claims.get("azp", self.client_id) != self.client_id
                or claims.get("email_verified") is not True or claims.get("nonce") != nonce):
            raise Denied()
        email = _email(claims.get("email"))
        subject = claims.get("sub")
        domain = claims.get("hd")
        if (not email or not isinstance(subject, str) or not re.fullmatch(r"[!-~]{1,255}", subject)
                or (not email.endswith("@gmail.com") and
                    not (isinstance(domain, str) and domain.isascii() and _DOMAIN.fullmatch(domain.lower())))):
            raise Denied()
        return email, _digest(subject), claims.get("iat"), claims.get("exp")

    def login(self, credential, nonce, *, current=None):
        previous = _key(current)
        challenge, original = self._consume(nonce, previous)
        email, subject, issued, expires = self._claims(credential, nonce)
        address = _digest(email)
        grant = self._grant(address)
        if not grant:
            raise Denied()
        name, role, scope = grant
        with self._db(write=True) as db:
            now = int(self._clock())
            if (type(issued) is not int or type(expires) is not int
                    or not issued <= now < min(expires, issued + FRESH_SECONDS)
                    or not challenge[0] <= now < challenge[0] + NONCE_SECONDS):
                raise Denied()
            if original:
                if original[0] != address or original[3] != scope or self._session(db, previous) != original:
                    raise Denied()
                db.execute("DELETE FROM studio_auth_sessions WHERE token=%s", (previous,))

            # The first approved login pins both directions. Never update the
            # binding on a disagreement or when an address has been reassigned.
            db.execute("""INSERT INTO studio_auth_accounts(address,subject)
                          VALUES (%s,%s) ON CONFLICT DO NOTHING""", (address, subject))
            if not db.execute("""SELECT 1 FROM studio_auth_accounts
                                 WHERE address=%s AND subject=%s AND revoked<=%s""",
                              (address, subject, challenge[1])).fetchone():
                raise Denied()

            # The serial ID gives deterministic eviction even within a second.
            db.execute("DELETE FROM studio_auth_sessions WHERE expires_at<=%s", (now,))
            db.execute("""DELETE FROM studio_auth_sessions WHERE id IN (
                            SELECT id FROM studio_auth_sessions WHERE address=%s ORDER BY id DESC OFFSET %s
                          )""", (address, _MAX_SESSIONS_PER_ACCOUNT - 1))
            token = secrets.token_urlsafe(32)
            user = Principal(name, role, now + SESSION_SECONDS, min(expires, issued + FRESH_SECONDS))
            db.execute("""INSERT INTO studio_auth_sessions(token,scope,address,expires_at,fresh_until)
                          VALUES (%s,%s,%s,%s,%s)""",
                       (_key(token), scope, address, user.expires_at, user.fresh_until))
        if role == "participant":
            # Channel membership can change during the auth transaction.
            try:
                if self.validate(token, fresh=True) != user:
                    raise Denied()
            except (Denied, Unavailable):
                with self._db(write=True) as db:
                    db.execute("DELETE FROM studio_auth_sessions WHERE token=%s", (_key(token),))
                raise
        return token, user

    def validate(self, token, *, fresh=False):
        key = _key(token)
        if key is None:
            return None
        with self._db() as db:
            row = self._session(db, key)
        user = self._principal(row)
        if not user:
            return None
        if user.role == "participant":
            # A logout or rotation during the workspace lookup also wins.
            with self._db() as db:
                if self._session(db, key) != row:
                    return None
        return None if fresh and int(self._clock()) >= user.fresh_until else user

    def confirm_current_commit(self, token, expected, pg):
        """Fence the exact ordinary session committing an authorized workspace edit."""
        if (expected.role not in ("participant","viewer")
                or getattr(self._pool.local, "connection", None) is not pg or pg.autocommit):
            return False
        key = _key(token)
        with self._db() as db:
            original = self._session(db,key)
        # Membership resolves the workspace, so do it before acquiring
        # studio_auth. The caller already holds the workspace writer lock.
        if self._principal(original)!=expected:
            return False
        with self._db(write=True) as db:
            return self._session(db,key)==original

    def confirm_owner_commit(self, token, expected, pg, *, fresh=True):
        """Recheck one owner session inside the transaction committing its edit."""
        # The workspace and controls locks are already held. The auth lock
        # must belong to that same transaction, not a short-lived checkout.
        if (expected.role != "owner" or getattr(self._pool.local, "connection", None) is not pg
                or pg.autocommit):
            return False
        with self._db(write=True) as db:
            row = self._session(db, _key(token))
            return bool(row and row[0] in self._names and self._principal(row) == expected
                        and (not fresh or int(self._clock()) < expected.fresh_until))

    def logout(self, token, *, all_sessions=False):
        key = _key(token)
        if key is None:
            return
        with self._db() as db:
            user = self._session(db, key)
        if not self._principal(user):
            return
        with self._db(write=True) as db:
            if self._session(db, key) != user:
                return
            if all_sessions:
                # A challenge doesn't yet identify the user. Increment a shared
                # generation, but apply the cutoff only to this account. This
                # also fences in-flight logins, even with identical timestamps.
                db.execute("""UPDATE studio_auth_accounts SET revoked=(
                                SELECT max(revoked)+1 FROM studio_auth_accounts
                              ) WHERE address=%s""", (user[0],))
                db.execute("DELETE FROM studio_auth_sessions WHERE address=%s", (user[0],))
            else:
                db.execute("DELETE FROM studio_auth_sessions WHERE token=%s", (key,))
