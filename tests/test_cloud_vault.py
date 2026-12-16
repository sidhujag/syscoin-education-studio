"""Synthetic credentials and disposable files. No service, account or provider."""

import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from importlib.util import find_spec
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import SkipTest, TestCase
from unittest.mock import patch

if find_spec("cryptography") is None:
    raise SkipTest("The cloud vault requires the optional cryptography package.")

from studio.cloud_vault import Conflict, Vault, VaultError


MASTER = base64.urlsafe_b64encode(bytes(range(224, 256))).decode()
OTHER = base64.urlsafe_b64encode(bytes(range(32))).decode()
SAMPLE = "sk-synthetic-local-1234ABCD"


def sql(path, statement, params=()):
    with closing(sqlite3.connect(path)) as db, db:
        return db.execute(statement, params).fetchall()


class CloudVaultTest(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "private #1" / "vault?.sqlite"

    def test_restart_mask_replace_and_delete(self):
        vault = Vault(self.path, MASTER)
        self.assertEqual(vault.metadata(), dict(configured=False, revision=0, updated_at=0, hint=""))
        self.assertIsNone(vault.read())
        with patch("studio.cloud_vault.time.time", return_value=1798000000):
            saved = vault.write(SAMPLE, 0)
        self.assertEqual(saved, dict(configured=True, revision=1, updated_at=1798000000, hint="••••ABCD"))
        reopened = Vault(self.path, MASTER.rstrip("="))
        self.assertEqual(reopened.metadata(), saved)
        self.assertEqual(reopened.read(), SAMPLE)
        self.assertEqual(reopened.write("synthetic-next", 1)["revision"], 2)
        with self.assertRaises(Conflict):
            vault.write(None, 1)
        self.assertEqual(vault.read(), "synthetic-next")
        deleted = vault.write(None, 2)
        self.assertEqual(deleted["revision"], 3)
        self.assertFalse(deleted["configured"])
        self.assertEqual(deleted["hint"], "")
        self.assertEqual(Vault(self.path, MASTER).metadata(), deleted)
        self.assertIsNone(reopened.read())
        with self.assertRaises(Conflict):
            reopened.write(SAMPLE, 2)
        self.assertEqual(vault.write(SAMPLE, 3)["revision"], 4)

    def test_nonce_changes_and_plaintext_stays_out_of_storage(self):
        vault = Vault(self.path, MASTER)
        records = []
        for revision, value in enumerate((SAMPLE, SAMPLE, None, SAMPLE)):
            receipt = vault.write(value, revision)
            self.assertNotIn(SAMPLE, repr(receipt))
            self.assertNotIn(MASTER, repr(vault))
            (nonce, ciphertext), = sql(self.path, "SELECT nonce,ciphertext FROM vault")
            self.assertEqual(len(nonce), 12)
            self.assertEqual(len(ciphertext), len(value or "") + 16)
            records.append((nonce, ciphertext))
            for path in self.path.parent.iterdir():
                raw = path.read_bytes()
                for secret in (SAMPLE, MASTER, "••••ABCD"):
                    self.assertNotIn(secret.encode(), raw)
        self.assertEqual(len({n for n, _ in records}), len(records))
        self.assertEqual(len({c for _, c in records}), len(records))

    def test_concurrent_edits_have_one_winner(self):
        barrier = Barrier(8)

        def edit(index):
            writer = Vault(self.path, MASTER)
            current = writer.metadata()["revision"]
            value = f"synthetic-{index}"
            barrier.wait(timeout=10)
            try:
                writer.write(value, current)
            except Conflict:
                return None
            return value

        with ThreadPoolExecutor(max_workers=8) as pool:
            winners = [s for s in pool.map(edit, range(8)) if s]
        self.assertEqual(len(winners), 1)
        vault = Vault(self.path, MASTER)
        self.assertEqual(vault.metadata()["revision"], 1)
        self.assertEqual(vault.read(), winners[0])

    def test_invalid_master_has_no_environment_or_file_fallback(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": SAMPLE, "CLOUD_VAULT_KEY": MASTER}):
            for invalid in (None, "", " " + MASTER, MASTER + "=", MASTER[:-2], "+" + MASTER[1:],
                            MASTER[:-2] + "B=", b"0" * 32):
                with self.assertRaises(ValueError) as error:
                    Vault(self.path, invalid)
                self.assertNotIn(MASTER, str(error.exception))
            self.assertFalse(self.path.exists())
            self.assertIsNone(Vault(self.path, MASTER).read())

    def test_invalid_input_never_echoes_or_replaces_credentials(self):
        vault = Vault(self.path, MASTER)
        vault.write(SAMPLE, 0)
        for invalid in ("", 8, b"key", SAMPLE + "\n", " " + SAMPLE, SAMPLE + "ø", SAMPLE * 80):
            with self.assertRaises(ValueError) as error:
                vault.write(invalid, 1)
            self.assertNotIn(SAMPLE, str(error.exception))
        for revision in (True, -1, None, "1", 1.0):
            with self.assertRaises(ValueError):
                vault.write(None, revision)
        self.assertEqual(vault.read(), SAMPLE)
        self.assertEqual(vault.metadata()["revision"], 1)

    def test_wrong_master_fails_even_on_empty_and_deleted_records(self):
        vault = Vault(self.path, MASTER)
        for revision, value in enumerate((None, SAMPLE, None)):
            if revision:
                vault.write(value, revision - 1)
            before = self.path.read_bytes()
            with self.assertRaises(VaultError) as error:
                Vault(self.path, OTHER)
            self.assertNotIn(OTHER, str(error.exception))
            self.assertEqual(self.path.read_bytes(), before)
            self.assertEqual(vault.read(), value)

    def test_restart_never_reinitializes_a_truncated_vault(self):
        vault = Vault(self.path, MASTER)
        vault.write(SAMPLE, 0)
        self.path.write_bytes(b"")
        with self.assertRaises(VaultError):
            vault.read()
        with self.assertRaises(VaultError):
            Vault(self.path, MASTER)
        self.assertEqual(self.path.read_bytes(), b"")

    def test_pending_worker_cannot_overwrite_after_master_rotation(self):
        stale = Vault(self.path, MASTER)
        stale.write(SAMPLE, 0)
        # Simulate a separate owner re-encryption, preserving the same revision.
        rotated = self.root / "rotated.sqlite"
        Vault(rotated, OTHER).write(SAMPLE, 0)
        row, = sql(rotated, "SELECT updated_at,nonce,ciphertext FROM vault")
        sql(self.path, "UPDATE vault SET updated_at=?,nonce=?,ciphertext=?", row)
        for value in ("synthetic-replacement", None):
            with self.assertRaises(VaultError):
                stale.write(value, 1)
        self.assertEqual(Vault(self.path, OTHER).read(), SAMPLE)

    def test_damaged_record_fails_closed_even_for_edits(self):
        for field, statement in enumerate(("UPDATE vault SET revision=revision+1",
                                           "UPDATE vault SET updated_at=updated_at+1",
                                           "UPDATE vault SET slot='other'",
                                           "UPDATE vault SET nonce=zeroblob(12)",
                                           "UPDATE vault SET ciphertext=zeroblob(32)",
                                           "DELETE FROM vault")):
            with self.subTest(statement=statement):
                path = self.root / str(field)
                vault = Vault(path, MASTER)
                vault.write(SAMPLE, 0)
                sql(path, statement)
                for action in (vault.read, vault.metadata, lambda: vault.write(None, 1), lambda: Vault(path, MASTER)):
                    with self.assertRaises(VaultError):
                        action()

    def test_permissions_links_replacement_and_removal(self):
        vault = Vault(self.path, MASTER)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.path.parent.stat().st_mode & 0o777, 0o700)
        vault.write(SAMPLE, 0)
        self.path.chmod(0o644)
        with self.assertRaises(VaultError):
            vault.read()
        with self.assertRaises(VaultError):
            Vault(self.path, MASTER)
        self.path.chmod(0o600)
        link = self.root / "linked"
        link.symlink_to(self.path)
        with self.assertRaises(VaultError):
            Vault(link, MASTER)
        backup = self.root / "backup"
        backup.hardlink_to(self.path)
        with self.assertRaises(VaultError):
            vault.write(None, 1)
        self.path.unlink()
        with self.assertRaises(VaultError):
            vault.read()
        self.assertFalse(self.path.exists())
        Vault(self.path, MASTER).write("synthetic-next", 0)
        with self.assertRaises(VaultError):
            vault.write(None, 1)
        self.assertEqual(Vault(backup, MASTER).read(), SAMPLE)

    def test_does_not_create_files_in_a_shared_or_linked_directory(self):
        self.path.parent.mkdir(mode=0o700)
        link = self.root / "link"
        link.symlink_to(self.path.parent, target_is_directory=True)
        with self.assertRaises(VaultError):
            Vault(link / self.path.name, MASTER)
        self.path.parent.chmod(0o777)
        with self.assertRaises(VaultError):
            Vault(self.path, MASTER)
        self.assertFalse(self.path.exists())

    def test_failed_update_and_foreign_database_are_preserved(self):
        vault = Vault(self.path, MASTER)
        vault.write(SAMPLE, 0)
        with patch.object(vault, "_seal", side_effect=OSError("offline failure")), self.assertRaises(VaultError):
            vault.write("synthetic-next", 1)
        self.assertEqual(vault.read(), SAMPLE)
        foreign = self.root / "unrelated.sqlite"
        foreign.touch(mode=0o600)
        sql(foreign, "CREATE TABLE example(id INTEGER)")
        before = foreign.read_bytes()
        with self.assertRaises(VaultError):
            Vault(foreign, MASTER)
        self.assertEqual(foreign.read_bytes(), before)
