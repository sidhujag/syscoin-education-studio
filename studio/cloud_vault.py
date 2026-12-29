"""PostgreSQL vault anchor and shared private-record encryption helpers."""

from contextlib import contextmanager
import os
import re
import time

from cryptography.exceptions import InvalidTag
import psycopg

import base64
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


class Conflict(ValueError):
    """An owner edit was based on a superseded revision."""


class VaultError(RuntimeError):
    """The vault is unavailable or cannot be authenticated."""


_SLOT = "openai"
_KEY_ERROR = "CLOUD_VAULT_KEY must be 32 bytes encoded as URL-safe base64."
_INVALID = "Cannot authenticate the credential vault. Check CLOUD_VAULT_KEY and the saved credential."


def _material(master_key):
    if not isinstance(master_key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}=?", master_key):
        raise ValueError(_KEY_ERROR)
    padded = master_key.rstrip("=") + "="
    key = base64.urlsafe_b64decode(padded)
    if base64.urlsafe_b64encode(key).decode("ascii") != padded:
        raise ValueError(_KEY_ERROR)
    return key


def _cipher(master_key):
    return AESGCM(_material(master_key))


def record_keys(master_key, namespace):
    """Derive separate keys for the hosted inventory and each immutable member ID."""
    root=_material(master_key)
    salt=namespace.encode("utf-8")

    def derive(purpose):
        return AESGCM(HKDF(algorithm=hashes.SHA256(),length=32,salt=salt,
                           info=b"studio/private-records/v1/"+purpose).derive(root))

    return derive(b"inventory"),lambda actor:derive(b"member/"+actor.encode("utf-8"))


def _aad(revision, updated_at):
    return f"studio-cloud-v1:{_SLOT}:{revision}:{updated_at}".encode("ascii")


def _metadata(value, revision, updated_at):
    hint = ""
    if value:
        hint = "••••" + (value[-4:] if len(value) >= 8 else "")
    return {"configured": value is not None, "revision": revision, "updated_at": updated_at, "hint": hint}


class Vault:
    def __init__(self, pool, encryption):
        self._cipher = _cipher(encryption)
        self._pool = pool
        with self._database() as db:
            # Serialize cold starts across processes, releasing the lock at transaction end.
            db.execute("SELECT pg_advisory_xact_lock(hashtext(current_schema()), hashtext('studio_vault'))")
            if db.execute("SELECT to_regclass('studio_vault') IS NULL").fetchone()[0]:
                db.execute("""CREATE TABLE studio_vault(
                    slot TEXT PRIMARY KEY, revision BIGINT NOT NULL, updated_at BIGINT NOT NULL,
                    nonce BYTEA NOT NULL, ciphertext BYTEA NOT NULL)""")
                db.execute("""INSERT INTO studio_vault(slot,revision,updated_at,nonce,ciphertext)
                              VALUES(%s,0,0,%s,%s)""", (_SLOT, *self._seal(None, _aad(0, 0))))
            # Never recreate a missing slot or take ownership with a different master key.
            self._load(db)

    @contextmanager
    def _database(self):
        try:
            with self._pool.connection() as db:
                yield db
        except InvalidTag:
            raise VaultError(_INVALID) from None
        except (OSError, psycopg.Error):
            raise VaultError("Cannot access the private credential vault.") from None

    def _seal(self, value, aad):
        nonce = os.urandom(12)
        data = (value or "").encode("ascii")
        return nonce, self._cipher.encrypt(nonce, data, aad)

    def _open(self, nonce, ciphertext, aad):
        data = self._cipher.decrypt(nonce, ciphertext, aad)
        if not re.fullmatch(rb"[\x21-\x7e]{0,1000}", data):
            raise VaultError(_INVALID)
        return data.decode("ascii") or None

    def _load(self, db, *, lock=False):
        query = "SELECT slot,revision,updated_at,nonce,ciphertext FROM studio_vault"
        rows = db.execute(query + (" FOR UPDATE" if lock else "")).fetchall()
        if len(rows) != 1:
            raise VaultError(_INVALID)
        slot, revision, updated_at, nonce, ciphertext = rows[0]
        if (slot != _SLOT or type(revision) is not int or revision < 0
                or type(updated_at) is not int or updated_at < 0
                or not isinstance(nonce, bytes) or len(nonce) != 12
                or not isinstance(ciphertext, bytes) or not 16 <= len(ciphertext) <= 1016):
            raise VaultError(_INVALID)
        return self._open(nonce, ciphertext, _aad(revision, updated_at)), revision, updated_at

    def metadata(self):
        with self._database() as db:
            value, revision, updated = self._load(db)
            return _metadata(value, revision, updated)

    def read(self):
        """Read the authenticated root value."""
        with self._database() as db:
            value, _, _ = self._load(db)
            return value

    def write(self, value, revision):
        if type(revision) is not int or revision < 0:
            raise ValueError("Provide the current vault revision.")
        if value is not None and (not isinstance(value, str) or not re.fullmatch(r"[\x21-\x7e]{1,1000}", value)):
            raise ValueError("Provide a single OpenAI API key without whitespace.")
        with self._database() as db:
            # Authenticate the latest ciphertext while holding the row lock, including on deletion.
            _, current, _ = self._load(db, lock=True)
            if current != revision:
                raise Conflict("The credential changed. Refresh before saving.")
            now = int(time.time())
            next_revision = revision + 1
            sealed = self._seal(value, _aad(next_revision, now))
            changed = db.execute("""UPDATE studio_vault SET revision=%s,updated_at=%s,nonce=%s,ciphertext=%s
                                 WHERE slot=%s AND revision=%s""",
                                 (next_revision, now, *sealed, _SLOT, revision))
            if changed.rowcount != 1:
                raise Conflict("The credential changed. Refresh before saving.")
            return _metadata(value, next_revision, now)
