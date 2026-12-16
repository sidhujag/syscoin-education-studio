"""Credential routing in isolated loopback PostgreSQL schemas, without provider calls."""

import base64
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
import os
from threading import Barrier
from unittest import SkipTest, TestCase
from unittest.mock import patch

if not os.getenv("STUDIO_TEST_PG_URL") or not all(find_spec(name) for name in
                                                ("psycopg", "psycopg_pool", "cryptography")):
    raise SkipTest("Requires a disposable STUDIO_TEST_PG_URL and the cloud dependencies.")

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from studio.cloud_vault import Conflict, VaultError
from studio.pg_vault import Vault
from tests.pg_fixture import pg_pool


MASTER = base64.urlsafe_b64encode(bytes(range(32))).decode()
DEFAULT = "sk-synthetic-default-1234"
SLOTS = ("openai", "engineering", "marketing", "developers", "community")


class SectorRoutes(TestCase):
    def setUp(self):
        self.pool = self.enterContext(pg_pool())

    def stored(self):
        with self.pool.connection() as db:
            return db.execute("SELECT slot,revision,updated_at,nonce,ciphertext FROM studio_vault ORDER BY slot").fetchall()

    def test_legacy_default_is_preserved_byte_for_byte_on_reads(self):
        # Recreate an existing default-only deployment independently of the new writer.
        nonce = os.urandom(12)
        cipher = AESGCM(base64.urlsafe_b64decode(MASTER))
        sealed = cipher.encrypt(nonce, DEFAULT.encode(), b"studio-cloud-v1:openai:17:901")
        with self.pool.connection() as db:
            db.execute("""CREATE TABLE studio_vault(slot TEXT PRIMARY KEY, revision BIGINT NOT NULL,
                          updated_at BIGINT NOT NULL, nonce BYTEA NOT NULL, ciphertext BYTEA NOT NULL)""")
            db.execute("INSERT INTO studio_vault VALUES('openai',17,901,%s,%s)", (nonce, sealed))
        before = self.stored()
        vault = Vault(self.pool, MASTER)
        self.assertEqual(vault.read(), DEFAULT)
        self.assertEqual(vault.for_sector("studio"), DEFAULT)
        routes = vault.routes()
        self.assertEqual(tuple(routes), SLOTS)
        self.assertEqual(routes["openai"], vault.metadata())
        self.assertEqual(routes["openai"]["revision"], 17)
        for slot in SLOTS[1:]:
            self.assertIsNone(vault.read(slot))
            self.assertEqual(vault.for_sector(slot), DEFAULT)
            self.assertEqual(routes[slot], dict(configured=False, updated_at=0, revision=17, hint=""))
        self.assertEqual(self.stored(), before)
        vault.write("synthetic-team", 17, "marketing")
        self.assertEqual(vault.metadata(), dict(configured=True, updated_at=901, revision=18, hint="••••1234"))
        self.assertEqual(Vault(self.pool, MASTER).read(), DEFAULT)

    def test_all_sectors_remain_distinct_across_restarts_and_edits(self):
        vault = Vault(self.pool, MASTER)
        values = {slot: "sk-synthetic-" + slot + f"-{i:04d}" for i, slot in enumerate(SLOTS)}
        for i, (slot, key) in enumerate(values.items()):
            with patch("studio.pg_vault.time.time", return_value=1000 + i):
                receipt = vault.write(key, i, slot=slot)
            self.assertEqual(receipt, dict(configured=True, revision=i+1, updated_at=1000+i, hint=f"••••{i:04d}"))
        reopened = Vault(self.pool, MASTER)
        routes = reopened.routes()
        self.assertEqual(reopened.metadata(), routes["openai"])
        self.assertEqual(reopened.for_sector("studio"), values["openai"])
        for i, (slot, key) in enumerate(values.items()):
            self.assertEqual(reopened.read(slot), key)
            if slot != "openai":
                self.assertEqual(reopened.for_sector(slot), key)
            self.assertEqual(routes[slot], dict(configured=True, revision=5, updated_at=1000+i, hint=f"••••{i:04d}"))
            self.assertNotIn(key, repr(routes))
        reopened.write(DEFAULT, 5)
        self.assertEqual(vault.for_sector("studio"), DEFAULT)
        self.assertEqual(vault.for_sector("developers"), values["developers"])
        with patch("studio.pg_vault.time.time", return_value=2000):
            receipt = vault.write(None, 6, "engineering")
        self.assertEqual(receipt, dict(configured=False, revision=7, updated_at=2000, hint=""))
        self.assertEqual(reopened.routes()["engineering"], receipt)
        self.assertIsNone(reopened.read("engineering"))
        self.assertEqual(reopened.for_sector("engineering"), DEFAULT)
        reopened.write(None, 7)
        self.assertIsNone(vault.for_sector("engineering"))
        self.assertIsNone(vault.for_sector("studio"))
        self.assertEqual(vault.for_sector("marketing"), values["marketing"])

    def test_keys_are_bound_to_slots_and_worker_reads_only_the_requested_team(self):
        vault = Vault(self.pool, MASTER)
        vault.write(DEFAULT, 0)
        for i, team in enumerate(SLOTS[1:], start=1):
            vault.write("synthetic-" + team, i, team)
        cipher = AESGCM(base64.urlsafe_b64decode(MASTER))
        rows = self.stored()
        self.assertEqual(len({row[3] for row in rows}), len(SLOTS))
        for slot, revision, updated, nonce, sealed in rows:
            if slot == "openai":
                continue
            aad = f"studio-cloud-v1:{slot}:{revision}:{updated}".encode()
            self.assertEqual(cipher.decrypt(nonce, sealed, aad), ("synthetic-" + slot).encode())
            with self.assertRaises(InvalidTag):
                cipher.decrypt(nonce, sealed, aad.replace(slot.encode(), b"studio"))
        with patch.object(vault, "_open", wraps=vault._open) as decrypt:
            self.assertEqual(vault.for_sector("marketing"), "synthetic-marketing")
        touched = {call.args[0] for call in decrypt.call_args_list}
        self.assertEqual(touched, {row[3] for row in rows if row[0] in ("openai", "marketing")})
        self.assertEqual(self.stored(), rows)

    def test_unknown_targets_and_duplicate_credentials_leave_revision_unchanged(self):
        vault = Vault(self.pool, MASTER)
        vault.write(DEFAULT, 0)
        vault.write("synthetic-team", 1, "developers")
        before = self.stored()
        for slot in (None, "", "studio", "other", {}, "Marketing"):
            with self.assertRaises(ValueError):
                vault.read(slot)
            with self.assertRaises(ValueError):
                vault.write(None, 2, slot)
        for sector in ("other", None, "openai"):
            with self.assertRaises(ValueError):
                vault.for_sector(sector)
        for target, value in (("marketing", DEFAULT), ("community", "synthetic-team"), ("openai", "synthetic-team")):
            with self.assertRaises(ValueError) as error:
                vault.write(value, 2, target)
            self.assertNotIn(value, str(error.exception))
        self.assertEqual(self.stored(), before)
        vault.write(None, 2, "developers")
        self.assertEqual(vault.write("synthetic-team", 3, "community")["revision"], 4)

    def test_one_global_revision_serializes_simultaneous_writes_to_different_slots(self):
        vault = Vault(self.pool, MASTER)
        barrier = Barrier(len(SLOTS))

        def update(slot):
            writer = Vault(self.pool, MASTER)
            revision = writer.metadata()["revision"]
            barrier.wait(timeout=10)
            try:
                writer.write("synthetic-" + slot, revision, slot)
            except Conflict:
                return None
            return slot

        with ThreadPoolExecutor(max_workers=len(SLOTS)) as workers:
            winners = [slot for slot in workers.map(update, SLOTS) if slot]
        self.assertEqual(len(winners), 1)
        routes = vault.routes()
        self.assertEqual([slot for slot in SLOTS if routes[slot]["configured"]], winners)
        self.assertEqual({entry["revision"] for entry in routes.values()}, {1})
        with self.assertRaises(Conflict):
            vault.write(None, 0)

    def test_missing_or_corrupt_override_never_falls_back_to_default(self):
        vault = Vault(self.pool, MASTER)
        vault.write(DEFAULT, 0)
        vault.write("synthetic-team", 1, "engineering")
        original = self.stored()
        for sql in ("DELETE FROM studio_vault WHERE slot='engineering'",
                    "UPDATE studio_vault SET slot='marketing' WHERE slot='engineering'",
                    "UPDATE studio_vault SET revision=revision+1 WHERE slot='engineering'",
                    "UPDATE studio_vault SET ciphertext=set_byte(ciphertext,0,get_byte(ciphertext,0)#1) "
                    "WHERE slot='engineering'"):
            with self.subTest(sql=sql), self.assertRaisesRegex(RuntimeError, "restore fixture"):
                with self.pool.connection() as db:
                    db.execute(sql)
                    for action in (lambda: vault.for_sector("engineering"), lambda: vault.read("engineering"),
                                   vault.routes, vault.metadata, lambda: vault.write(None, 2, "engineering"),
                                   lambda: Vault(self.pool, MASTER)):
                        with self.assertRaises(VaultError):
                            action()
                    raise RuntimeError("restore fixture")
            self.assertEqual(self.stored(), original)

    def test_owner_rollback_restores_both_anchor_and_team(self):
        vault = Vault(self.pool, MASTER)
        vault.write(DEFAULT, 0)
        before = self.stored()
        with self.assertRaisesRegex(RuntimeError, "cancel"):
            with self.pool.connection():
                vault.write("synthetic-team", 1, "community")
                self.assertEqual(vault.for_sector("community"), "synthetic-team")
                raise RuntimeError("cancel")
        self.assertEqual(self.stored(), before)
        self.assertIsNone(vault.read("community"))
        self.assertEqual(vault.for_sector("community"), DEFAULT)
