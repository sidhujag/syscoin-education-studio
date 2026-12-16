"""Shared Google sign-in state for short-lived Studio functions.

Store only digests of challenges, browser tokens and Google identities.
A worker's local configuration, never the browser or a saved role, decides
which principal a session represents.
"""

from contextlib import contextmanager
from hashlib import sha256
import json
import re
import secrets
import time

from . import cloud_identity as google
from .cloud_identity import (Denied, Unavailable, Principal,
                             FRESH_SECONDS, NONCE_SECONDS, SESSION_SECONDS)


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
    def __init__(self, client_id, owner, viewers, *, pool, clock=time.time):
        # Reuse the desktop host's exact configuration checks and normalized roles.
        policy = google.Identity(client_id, owner, viewers, clock=clock)
        self.client_id = policy.client_id
        self._roles = policy._roles
        self._names = {_digest(address): address for address in self._roles}
        # A different OAuth audience or permission set requires a new sign-in.
        self._scope = _digest(json.dumps([client_id, self._roles], sort_keys=True))
        self._pool, self._clock = pool, clock
        with self._db(write=True) as db:
            for statement in _SCHEMA:
                db.execute(statement)

    @contextmanager
    def _db(self, *, write=False):
        from psycopg import Error
        try:
            with self._pool.connection() as db:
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
            if db.execute("SELECT count(*) FROM studio_auth_challenges").fetchone()[0] >= google._MAX_CHALLENGES:
                raise Unavailable()
            nonce = secrets.token_urlsafe(32)
            db.execute("""INSERT INTO studio_auth_challenges(nonce,scope,issued,generation)
                          SELECT %s,%s,%s,coalesce(max(revoked),0) FROM studio_auth_accounts""",
                       (google._key(nonce), self._scope, now))
        return nonce

    def _session(self, db, key):
        if key is None:
            return None
        row = db.execute("""SELECT address, expires_at, fresh_until FROM studio_auth_sessions
                            WHERE token=%s AND scope=%s""", (key, self._scope)).fetchone()
        if row and row[0] in self._names and row[1] - SESSION_SECONDS <= int(self._clock()) < row[1]:
            return row
        return None

    def _consume(self, nonce, previous):
        key = google._key(nonce)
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
        return challenge, original

    def _claims(self, credential, nonce):
        if not isinstance(credential, str) or not 0 < len(credential) <= 16384 or not credential.isascii():
            raise Denied()
        claims = google._verify(credential, self.client_id)
        if (not isinstance(claims, dict) or claims.get("iss") not in google._ISSUERS
                or claims.get("aud") != self.client_id or claims.get("azp", self.client_id) != self.client_id
                or claims.get("email_verified") is not True or claims.get("nonce") != nonce):
            raise Denied()
        email = google._email(claims.get("email"))
        subject = claims.get("sub")
        domain = claims.get("hd")
        if (email not in self._roles or not isinstance(subject, str) or not re.fullmatch(r"[!-~]{1,255}", subject)
                or (not email.endswith("@gmail.com") and
                    not (isinstance(domain, str) and domain.isascii() and google._DOMAIN.fullmatch(domain.lower())))):
            raise Denied()
        return email, _digest(subject), claims.get("iat"), claims.get("exp")

    def login(self, credential, nonce, *, current=None):
        previous = google._key(current)
        challenge, original = self._consume(nonce, previous)
        email, subject, issued, expires = self._claims(credential, nonce)
        address = _digest(email)
        with self._db(write=True) as db:
            now = int(self._clock())
            if (type(issued) is not int or type(expires) is not int
                    or not issued <= now < min(expires, issued + FRESH_SECONDS)
                    or not challenge[0] <= now < challenge[0] + NONCE_SECONDS):
                raise Denied()
            if original:
                if original[0] != address or self._session(db, previous) != original:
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
                          )""", (address, google._MAX_SESSIONS_PER_ACCOUNT - 1))
            token = secrets.token_urlsafe(32)
            user = Principal(email, self._roles[email], now + SESSION_SECONDS,
                             min(expires, issued + FRESH_SECONDS))
            db.execute("""INSERT INTO studio_auth_sessions(token,scope,address,expires_at,fresh_until)
                          VALUES (%s,%s,%s,%s,%s)""",
                       (google._key(token), self._scope, address, user.expires_at, user.fresh_until))
        return token, user

    def validate(self, token, *, fresh=False):
        key = google._key(token)
        if key is None:
            return None
        with self._db() as db:
            row = self._session(db, key)
        if not row or (fresh and int(self._clock()) >= row[2]):
            return None
        email = self._names[row[0]]
        return Principal(email, self._roles[email], row[1], row[2])

    def logout(self, token, *, all_sessions=False):
        key = google._key(token)
        if key is None:
            return
        with self._db(write=True) as db:
            user = self._session(db, key)
            if not user:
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
