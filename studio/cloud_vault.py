"""PostgreSQL storage for Studio's default and sector-specific OpenAI credentials."""

from contextlib import contextmanager
from hashlib import sha256
import json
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
_TEAMS = ("engineering", "marketing", "developers", "community")
SLOTS = (_SLOT, *_TEAMS)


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


def _root_aad(revision, updated_at, teams):
    # Legacy default-only vaults keep their original bytes. Once routes exist,
    # authenticate every encrypted row so a missing override cannot look unset.
    aad = _aad(revision, updated_at)
    if not teams:
        return aad
    records = [(slot, rev, updated, nonce.hex(), data.hex())
               for slot, (rev, updated, nonce, data) in sorted(teams.items())]
    encoded = json.dumps(records, separators=(",", ":")).encode("ascii")
    return aad + b":routes:" + sha256(encoded).digest()


def _team_aad(slot, revision, updated_at):
    return f"studio-cloud-v1:{slot}:{revision}:{updated_at}".encode("ascii")


def _check_slot(slot):
    if slot not in SLOTS:
        raise ValueError("Choose a Studio credential slot.")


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
        if lock:
            # Read the rows in a new statement after acquiring the global lock.
            # A concurrent writer may have inserted a team while we waited.
            db.execute("SELECT slot FROM studio_vault WHERE slot=%s FOR UPDATE", (_SLOT,))
        teams = {}
        for slot, rev, updated, nonce, data in db.execute(
                "SELECT slot,revision,updated_at,nonce,ciphertext FROM studio_vault"):
            if (slot not in SLOTS or type(rev) is not int or rev < 0 or type(updated) is not int or updated < 0
                    or not isinstance(nonce, bytes) or len(nonce) != 12 or not isinstance(data, bytes)
                    or not 16 <= len(data) <= 1016):
                raise VaultError(_INVALID)
            teams[slot] = (rev, updated, nonce, data)
        row = teams.pop(_SLOT, None)
        if row is None:
            raise VaultError(_INVALID)
        revision, updated_at, nonce, ciphertext = row
        default = self._open(nonce, ciphertext, _root_aad(revision, updated_at, teams))
        return default, revision, updated_at, teams

    def _team(self, teams, slot):
        if slot not in teams:
            return None
        rev, updated, nonce, data = teams[slot]
        return self._open(nonce, data, _team_aad(slot, rev, updated))

    def metadata(self):
        with self._database() as db:
            default, revision, updated, _ = self._load(db)
            return _metadata(default, revision, updated)

    def routes(self):
        """Return masked credentials from a single revision, including unset slots."""
        with self._database() as db:
            default, revision, updated, teams = self._load(db)
            result = {_SLOT: _metadata(default, revision, updated)}
            for slot in _TEAMS:
                result[slot] = _metadata(self._team(teams, slot), revision, teams[slot][1] if slot in teams else 0)
            return result

    def read(self, slot=_SLOT):
        """Exact credential for explicit owner reveal, never an inherited value."""
        _check_slot(slot)
        with self._database() as db:
            default, _, _, teams = self._load(db)
            return default if slot == _SLOT else self._team(teams, slot)

    def for_sector(self, sector):
        """Resolve the route once before dispatch. Provider errors never change routes."""
        if sector == "studio":
            return self.read()
        if sector not in _TEAMS:
            raise ValueError("Choose a Studio sector.")
        with self._database() as db:
            default, _, _, teams = self._load(db)
            return self._team(teams, sector) or default

    def write(self, value, revision, slot=_SLOT):
        _check_slot(slot)
        if type(revision) is not int or revision < 0:
            raise ValueError("Provide the current vault revision.")
        if value is not None and (not isinstance(value, str) or not re.fullmatch(r"[\x21-\x7e]{1,1000}", value)):
            raise ValueError("Provide a single OpenAI API key without whitespace.")
        with self._database() as db:
            # Authenticate the latest ciphertext while holding the row lock, including on deletion.
            default, current, updated, teams = self._load(db, lock=True)
            if current != revision:
                raise Conflict("The credential changed. Refresh before saving.")
            values = {_SLOT: default, **{name: self._team(teams, name) for name in teams}}
            if value is not None and any(key == value for name, key in values.items() if name != slot):
                raise ValueError("This credential is already assigned to another Studio slot.")
            now = int(time.time())
            next_revision = revision + 1
            if slot == _SLOT:
                default, updated = value, now
            else:
                # A deleted key has an authenticated empty record and retains its edit time.
                sealed = self._seal(value, _team_aad(slot, next_revision, now))
                teams[slot] = (next_revision, now, *sealed)
                db.execute("""INSERT INTO studio_vault(slot,revision,updated_at,nonce,ciphertext)
                              VALUES(%s,%s,%s,%s,%s) ON CONFLICT(slot) DO UPDATE SET
                              revision=excluded.revision,updated_at=excluded.updated_at,
                              nonce=excluded.nonce,ciphertext=excluded.ciphertext""", (slot, *teams[slot]))
            sealed = self._seal(default, _root_aad(next_revision, updated, teams))
            changed = db.execute("""UPDATE studio_vault SET revision=%s,updated_at=%s,nonce=%s,ciphertext=%s
                                 WHERE slot=%s AND revision=%s""",
                                 (next_revision, updated, *sealed, _SLOT, revision))
            if changed.rowcount != 1:
                raise Conflict("The credential changed. Refresh before saving.")
            return _metadata(value, next_revision, now)
