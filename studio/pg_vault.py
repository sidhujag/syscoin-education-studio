"""PostgreSQL storage for Studio's authenticated OpenAI credential."""

from contextlib import contextmanager
import os
import re
import time

from cryptography.exceptions import InvalidTag
import psycopg

from .cloud_vault import Conflict, VaultError, _SLOT, _aad, _cipher, _metadata


_INVALID = "Cannot authenticate the credential vault. Check CLOUD_VAULT_KEY and the saved credential."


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
                              VALUES(%s,0,0,%s,%s)""", (_SLOT, *self._seal(None, 0, 0)))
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

    def _seal(self, value, revision, updated_at):
        nonce = os.urandom(12)
        data = (value or "").encode("ascii")
        return nonce, self._cipher.encrypt(nonce, data, _aad(revision, updated_at))

    def _load(self, db, *, lock=False):
        query = "SELECT revision,updated_at,nonce,ciphertext FROM studio_vault WHERE slot=%s"
        if lock:
            query += " FOR UPDATE"
        row = db.execute(query, (_SLOT,)).fetchone()
        if row is None:
            raise VaultError(_INVALID)
        revision, updated_at, nonce, ciphertext = row
        if (type(revision) is not int or revision < 0 or type(updated_at) is not int or updated_at < 0
                or not isinstance(nonce, bytes) or len(nonce) != 12 or not isinstance(ciphertext, bytes)
                or not 16 <= len(ciphertext) <= 1016):
            raise VaultError(_INVALID)
        data = self._cipher.decrypt(nonce, ciphertext, _aad(revision, updated_at))
        if not re.fullmatch(rb"[\x21-\x7e]{0,1000}", data):
            raise VaultError(_INVALID)
        return data.decode("ascii") or None, revision, updated_at

    def metadata(self):
        with self._database() as db:
            return _metadata(*self._load(db))

    def read(self):
        """For workers and explicit owner reveal only."""
        with self._database() as db:
            return self._load(db)[0]

    def write(self, value, revision):
        if type(revision) is not int or revision < 0:
            raise ValueError("Provide the current vault revision.")
        if value is not None and (not isinstance(value, str) or not re.fullmatch(r"[\x21-\x7e]{1,1000}", value)):
            raise ValueError("Provide a single OpenAI API key without whitespace.")
        with self._database() as db:
            # Authenticate the latest ciphertext while holding the row lock, including on deletion.
            if self._load(db, lock=True)[1] != revision:
                raise Conflict("The credential changed. Refresh before saving.")
            now = int(time.time())
            next_revision = revision + 1
            changed = db.execute("""UPDATE studio_vault SET revision=%s,updated_at=%s,nonce=%s,ciphertext=%s
                                 WHERE slot=%s AND revision=%s""",
                                 (next_revision, now, *self._seal(value, next_revision, now), _SLOT, revision))
            if changed.rowcount != 1:
                raise Conflict("The credential changed. Refresh before saving.")
            return _metadata(value, next_revision, now)
