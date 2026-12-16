"""Private cloud OpenAI credential. The owner API gates edits and explicit reveals."""

import base64
from contextlib import closing, contextmanager
import os
from pathlib import Path
import re
import sqlite3
import stat
from threading import Lock
import time

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class Conflict(ValueError):
    """An owner edit was based on a superseded revision."""


class VaultError(RuntimeError):
    """The vault is unavailable or cannot be authenticated."""


_SLOT = "openai"
_INITIALIZE = Lock()
_KEY_ERROR = "CLOUD_VAULT_KEY must be 32 bytes encoded as URL-safe base64."
_INVALID = "Cannot authenticate the credential vault. Check CLOUD_VAULT_KEY and the vault file."


def _cipher(master_key):
    if not isinstance(master_key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}=?", master_key):
        raise ValueError(_KEY_ERROR)
    padded = master_key.rstrip("=") + "="
    key = base64.urlsafe_b64decode(padded)
    if base64.urlsafe_b64encode(key).decode("ascii") != padded:
        raise ValueError(_KEY_ERROR)
    return AESGCM(key)


def _check_directory(path):
    folder = path.lstat()
    if not stat.S_ISDIR(folder.st_mode) or folder.st_uid != os.geteuid() or folder.st_mode & 0o022:
        raise VaultError("Use an owner-controlled directory for the credential vault.")


def _identity(path):
    _check_directory(path.parent)
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1
            or info.st_mode & 0o077):
        raise VaultError("Use a private vault file in an owner-controlled directory.")
    return info.st_dev, info.st_ino


def _aad(revision, updated_at):
    return f"studio-cloud-v1:{_SLOT}:{revision}:{updated_at}".encode("ascii")


def _metadata(value, revision, updated_at):
    hint = ""
    if value:
        hint = "••••" + (value[-4:] if len(value) >= 8 else "")
    return {"configured": value is not None, "revision": revision, "updated_at": updated_at, "hint": hint}


class Vault:
    def __init__(self, path, master_key):
        self._cipher = _cipher(master_key)
        self._path = Path(path).absolute()
        # Serialize first use. An existing empty file could be a truncated vault.
        with _INITIALIZE:
            self._open()

    def _open(self):
        try:
            self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            _check_directory(self._path.parent)
            try:
                fd = os.open(self._path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                created = False
            else:
                os.close(fd)
                created = True
            self._identity = _identity(self._path)
        except OSError:
            raise VaultError("Cannot open the private credential vault.") from None
        with self._database(write=created) as db:
            if created:
                db.execute("""CREATE TABLE vault(slot TEXT PRIMARY KEY, revision INTEGER NOT NULL,
                            updated_at INTEGER NOT NULL, nonce BLOB NOT NULL, ciphertext BLOB NOT NULL)""")
                # Authenticate even the empty state so a wrong master key cannot take over after deletion.
                db.execute("INSERT INTO vault VALUES(?,?,?,?,?)", (_SLOT, 0, 0, *self._seal(None, 0, 0)))
            self._load(db)

    @contextmanager
    def _database(self, *, write=False):
        try:
            if _identity(self._path) != self._identity:
                raise VaultError("Credential vault was replaced. Reopen it before continuing.")
            with closing(sqlite3.connect(self._path.as_uri() + "?mode=rw", uri=True,
                                         isolation_level=None)) as db, db:
                db.execute("PRAGMA trusted_schema=OFF")
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        except InvalidTag:
            raise VaultError(_INVALID) from None
        except (OSError, sqlite3.Error):
            raise VaultError("Cannot access the private credential vault.") from None

    def _seal(self, value, revision, updated_at):
        nonce = os.urandom(12)
        data = (value or "").encode("ascii")
        return nonce, self._cipher.encrypt(nonce, data, _aad(revision, updated_at))

    def _load(self, db):
        row = db.execute("SELECT revision,updated_at,nonce,ciphertext FROM vault WHERE slot=?", (_SLOT,)).fetchone()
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
        with self._database(write=True) as db:
            # Authenticate under the write lock even if this worker previously read the key.
            if self._load(db)[1] != revision:
                raise Conflict("The credential changed. Refresh before saving.")
            revision += 1
            now = int(time.time())
            db.execute("UPDATE vault SET revision=?,updated_at=?,nonce=?,ciphertext=? WHERE slot=?",
                       (revision, now, *self._seal(value, revision, now), _SLOT))
            return _metadata(value, revision, now)
