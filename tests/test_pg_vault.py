"""Synthetic credentials in a disposable PostgreSQL schema."""

import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from importlib.util import find_spec
import os
from threading import Barrier
from types import SimpleNamespace
from unittest import SkipTest, TestCase
from unittest.mock import patch

if not os.getenv("STUDIO_TEST_PG_URL") or not all(find_spec(name) for name in
                                                ("psycopg", "psycopg_pool", "cryptography")):
    raise SkipTest("Requires a disposable STUDIO_TEST_PG_URL and the cloud dependencies.")

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import psycopg

from studio.cloud_vault import Conflict, VaultError, Vault
from tests.pg_fixture import pg_pool


MASTER = base64.urlsafe_b64encode(bytes(range(224, 256))).decode()
OTHER = base64.urlsafe_b64encode(bytes(range(32))).decode()
SAMPLE = "sk-test-only-synthetic-1234ABCD"


class PostgresVaultTest(TestCase):
    def setUp(self):
        self.pool = self.enterContext(pg_pool(shared=True))

    def row(self):
        with self.pool.connection() as db:
            return db.execute("SELECT slot,revision,updated_at,nonce,ciphertext FROM studio_vault").fetchone()

    def test_edit_restart_mask_and_delete(self):
        vault = Vault(self.pool, MASTER)
        self.assertEqual(vault.metadata(), dict(configured=False, revision=0, updated_at=0, hint=""))
        self.assertIsNone(vault.read())
        with patch("studio.cloud_vault.time.time", return_value=1798000000):
            saved = vault.write(SAMPLE, 0)
        self.assertEqual(saved, dict(configured=True, revision=1, updated_at=1798000000, hint="••••ABCD"))
        second = Vault(self.pool, MASTER.rstrip("="))
        self.assertEqual(second.metadata(), saved)
        self.assertEqual(second.read(), SAMPLE)
        self.assertEqual(second.write("synthetic-second", 1)["revision"], 2)
        with self.assertRaises(Conflict):
            vault.write(None, 1)
        self.assertEqual(vault.read(), "synthetic-second")
        deleted = vault.write(None, 2)
        self.assertFalse(deleted["configured"])
        self.assertEqual(deleted["revision"], 3)
        self.assertEqual(deleted["hint"], "")
        self.assertIsNone(second.read())
        self.assertEqual(Vault(self.pool, MASTER).metadata(), deleted)
        with self.assertRaises(Conflict):
            second.write(SAMPLE, 2)
        self.assertEqual(second.write(SAMPLE, 3)["revision"], 4)

    def test_authenticated_encryption_uses_fresh_nonces_and_binds_metadata(self):
        vault = Vault(self.pool, MASTER)
        cipher = AESGCM(base64.urlsafe_b64decode(MASTER))
        nonces = set()
        for rev, value in enumerate((SAMPLE, SAMPLE, None, SAMPLE)):
            receipt = vault.write(value, rev)
            self.assertNotIn(SAMPLE, repr(receipt))
            slot, revision, updated_at, nonce, ciphertext = self.row()
            self.assertEqual(slot, "openai")
            self.assertEqual(len(nonce), 12)
            self.assertNotIn(nonce, nonces)
            nonces.add(nonce)
            self.assertNotIn(SAMPLE.encode(), ciphertext)
            aad = f"studio-cloud-v1:openai:{revision}:{updated_at}".encode()
            self.assertEqual(cipher.decrypt(nonce, ciphertext, aad), (value or "").encode())
            with self.assertRaises(InvalidTag):
                cipher.decrypt(nonce, ciphertext, aad.replace(b"openai", b"other"))

    def test_simultaneous_first_use_and_save_have_one_winner(self):
        ready = Barrier(6)

        def edit(index):
            ready.wait(timeout=10)
            vault = Vault(self.pool, MASTER)
            current = vault.metadata()["revision"]
            ready.wait(timeout=10)
            value = f"synthetic-{index}"
            try:
                vault.write(value, current)
            except Conflict:
                return None
            return value

        with ThreadPoolExecutor(max_workers=6) as pool:
            winners = [v for v in pool.map(edit, range(6)) if v is not None]
        self.assertEqual(len(winners), 1)
        vault = Vault(self.pool, MASTER)
        self.assertEqual(vault.metadata()["revision"], 1)
        self.assertEqual(vault.read(), winners[0])

    def test_first_launch_binds_one_master_key(self):
        ready = Barrier(2)

        def initialize(key):
            ready.wait(timeout=10)
            try:
                Vault(self.pool, key)
            except VaultError:
                return None
            return key

        with ThreadPoolExecutor(max_workers=2) as pool:
            winners = [key for key in pool.map(initialize, (MASTER, OTHER)) if key]
        self.assertEqual(len(winners), 1)
        vault = Vault(self.pool, winners[0])
        wrong, = {MASTER, OTHER} - set(winners)
        for revision, value in enumerate((None, SAMPLE, None)):
            if revision:
                vault.write(value, revision - 1)
            before = self.row()
            with self.assertRaises(VaultError) as error:
                Vault(self.pool, wrong)
            self.assertNotIn(wrong, str(error.exception))
            self.assertEqual(self.row(), before)

    def test_previously_opened_worker_cannot_overwrite_reencrypted_key(self):
        stale = Vault(self.pool, MASTER)
        stale.write(SAMPLE, 0)
        _, rev, updated, _, _ = self.row()
        nonce = os.urandom(12)
        cipher = AESGCM(base64.urlsafe_b64decode(OTHER))
        data = cipher.encrypt(nonce, SAMPLE.encode(), f"studio-cloud-v1:openai:{rev}:{updated}".encode())
        with self.pool.connection() as db:
            db.execute("UPDATE studio_vault SET nonce=%s,ciphertext=%s", (nonce, data))
        for value in ("synthetic-new", None):
            with self.assertRaises(VaultError):
                stale.write(value, rev)
        self.assertEqual(Vault(self.pool, OTHER).read(), SAMPLE)

    def test_damaged_or_missing_record_is_never_reset(self):
        vault = Vault(self.pool, MASTER)
        vault.write(SAMPLE, 0)
        for statement in ("UPDATE studio_vault SET revision=revision+1", "DELETE FROM studio_vault"):
            with self.pool.connection() as db:
                db.execute(statement)
            before = self.row()
            for action in (vault.read, vault.metadata, lambda: vault.write(None, 2), lambda: Vault(self.pool, MASTER)):
                with self.assertRaises(VaultError):
                    action()
            self.assertEqual(self.row(), before)

    def test_unexpected_slot_is_never_accepted_as_the_root_or_ignored(self):
        vault = Vault(self.pool, MASTER)
        vault.write(SAMPLE, 0)
        original = self.row()
        for statement in (
            "UPDATE studio_vault SET slot='unexpected'",
            "INSERT INTO studio_vault SELECT 'unexpected',revision,updated_at,nonce,ciphertext FROM studio_vault",
        ):
            with self.subTest(statement=statement), self.assertRaisesRegex(RuntimeError, "restore fixture"):
                with self.pool.connection() as db:
                    db.execute(statement)
                    for action in (
                        vault.read, vault.metadata, lambda: vault.write(None, 1),
                        lambda: Vault(self.pool, MASTER),
                    ):
                        with self.assertRaises(VaultError):
                            action()
                    raise RuntimeError("restore fixture")
            self.assertEqual(self.row(), original)

    def test_failure_after_update_rolls_back_and_redacts_diagnostics(self):
        vault = Vault(self.pool, MASTER)
        vault.write(SAMPLE, 0)
        before = self.row()

        @contextmanager
        def interrupted():
            with self.pool.connection() as db:
                yield db
                raise psycopg.OperationalError(SAMPLE)

        with patch.object(vault, "_pool", SimpleNamespace(connection=interrupted)):
            with self.assertRaises(VaultError) as error:
                vault.write(None, 1)
            self.assertNotIn(SAMPLE, str(error.exception))
        self.assertEqual(self.row(), before)
        self.assertEqual(vault.read(), SAMPLE)

    def test_outer_owner_transaction_controls_visibility_and_rollback(self):
        vault = Vault(self.pool, MASTER)
        saved = vault.write(SAMPLE, 0)
        with self.assertRaisesRegex(RuntimeError, "owner action interrupted"):
            with self.pool.connection():
                vault.write("synthetic-replacement", 1)
                self.assertEqual(vault.read(), "synthetic-replacement")
                with ThreadPoolExecutor(max_workers=1) as workers:
                    self.assertEqual(workers.submit(vault.read).result(timeout=5), SAMPLE)
                raise RuntimeError("owner action interrupted")
        self.assertEqual(vault.metadata(), saved)
        self.assertEqual(vault.read(), SAMPLE)

    def test_invalid_inputs_leave_valid_record_unchanged(self):
        with self.assertRaises(ValueError):
            Vault(self.pool, "")
        vault = Vault(self.pool, MASTER)
        vault.write(SAMPLE, 0)
        for value in ("", SAMPLE + "\n", SAMPLE + "ø", SAMPLE * 80, 8, b"test"):
            with self.assertRaises(ValueError) as error:
                vault.write(value, 1)
            self.assertNotIn(SAMPLE, str(error.exception))
        for revision in (True, None, -1, "1", 1.0):
            with self.assertRaises(ValueError):
                vault.write(None, revision)
        self.assertEqual(vault.metadata()["revision"], 1)
        self.assertEqual(vault.read(), SAMPLE)
