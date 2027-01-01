"""Durable worker files, independent of Studio, PostgreSQL and model providers."""
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from threading import Barrier
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_cloud, agent_mailbox, agent_memory
from studio.agent import Agent
from studio.agent_store import Slot, StoreError
from tests.agent_fixture import operator_directory


class PersonalStore(TestCase):
    def setUp(self):
        self.directory = operator_directory(self)
        self.key = os.urandom(32)
        self.slot = self.worker()

    def worker(self, name="sample"):
        return agent_cloud.Fleet(self.directory, self.key).slot(name)

    def test_missing_disk_or_slot_never_mints_a_replacement_identity(self):
        with self.assertRaises(FileNotFoundError), self.slot.transaction(write=True):
            self.fail("A missing worker was opened")
        self.assertFalse(self.slot.file.exists())
        with self.assertRaises(ValueError), self.slot.transaction(create=True):
            self.fail("Read-only creation should be refused")
        env = dict(AGENT_KEY=base64.b64encode(self.key).decode(), DATABASE_URL="unused")
        for path in ("", "relative", str(self.directory / "offline")):
            with self.subTest(path=path), patch.dict(os.environ, dict(env, AGENT_DATA_DIR=path),
                                                     clear=True), self.assertRaises(ValueError):
                with agent_cloud.deployment():
                    self.fail("A missing directory was accepted")
        self.assertEqual(list(self.directory.iterdir()), [])

    @skipUnless(hasattr(os, "O_DIRECTORY"), "Needs POSIX directory descriptors")
    def test_first_publication_syncs_directory_and_preserves_identity_on_failure(self):
        sync = os.fsync
        for fail in (False, True):
            for target in (self.directory / ("solo" + str(fail)), self.worker("managed" + str(fail))):
                with self.subTest(managed=isinstance(target, Slot), fail=fail):
                    seen = []

                    def observe(fd):
                        self.assertTrue(os.path.samestat(os.fstat(fd), self.directory.stat()))
                        seen.append(Agent(target).identity)
                        if fail:
                            raise OSError("disk sync failed")
                        sync(fd)

                    with patch("studio.agent_store.os.fsync", side_effect=observe):
                        if fail:
                            with self.assertRaisesRegex(StoreError, "Reopen"):
                                Agent.create(target, "Robin")
                        else:
                            Agent.create(target, "Robin")
                        with self.assertRaises(FileExistsError):
                            Agent.create(target, "Another")
                    self.assertEqual(seen, [Agent(target).identity])
                    self.assertEqual(Agent(target).name, "Robin")

    def test_concurrent_first_boot_has_one_winner(self):
        gate = Barrier(4, timeout=8)

        def start(i):
            gate.wait()
            try:
                return Agent.create(self.worker(), "Worker " + str(i)).identity
            except FileExistsError:
                return None

        with ThreadPoolExecutor(max_workers=4) as pool:
            winners = [name for name in pool.map(start, range(4)) if name]
        self.assertEqual(winners, [Agent(self.worker()).identity])
        self.assertEqual(list(self.directory.iterdir()), [self.slot.file])
        self.assertEqual(self.slot.file.stat().st_mode & 0o077, 0)

    def test_42_independent_files_survive_fresh_workers_and_case_folding(self):
        names = ["Ada", "ada", "a:1", "a.1"] + [f"worker-{i}" for i in range(38)]

        def start(name):
            a = Agent.create(self.worker(name), name)
            a.remember("Personal note for " + name)
            return a.identity

        with ThreadPoolExecutor(max_workers=5) as pool:
            identities = list(pool.map(start, names))
        self.assertEqual(len(set(identities)), len(names))
        self.assertEqual(len(list(self.directory.glob("*.sqlite3"))), len(names))
        for name, identity in zip(names, identities):
            slot = self.worker(name)
            self.assertEqual(Agent(slot).identity, identity)
            with slot.transaction() as db:
                self.assertEqual(db.execute("SELECT text FROM memories").fetchone()[0],
                                 "Personal note for " + name)
                self.assertFalse(db.execute("SELECT 1 FROM sqlite_schema WHERE name='studio_workspace'").fetchone())

    def test_read_only_view_and_rollback(self):
        Agent.create(self.slot, "Robin")
        with self.slot.transaction() as db:
            self.assertIs(db.row_factory, sqlite3.Row)
            self.assertTrue(db.in_transaction)
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA temp_store").fetchone()[0], 2)
            self.assertEqual(Path(db.execute("PRAGMA database_list").fetchone()[2]), self.slot.file)
            self.assertEqual(db.execute("PRAGMA query_only").fetchone()[0], 1)
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("UPDATE person SET name='Changed'")
            with self.assertRaises(sqlite3.Error):
                db.execute("ATTACH ':memory:' AS second")
        with self.assertRaises(sqlite3.ProgrammingError):
            db.execute("SELECT 1")
        with self.assertRaises(sqlite3.IntegrityError), self.slot.transaction(write=True) as db:
            db.execute("UPDATE person SET name='Changed'")
            db.execute("INSERT INTO checkpoints(goal,step,phase,value,receipt,recorded) VALUES('missing',1,'result','{}','',1)")
        with self.worker().transaction() as db:
            self.assertEqual(db.execute("SELECT name FROM person").fetchone()[0], "Robin")

    def test_concurrent_updates_and_independent_slot(self):
        a = Agent.create(self.slot, "Robin")
        other = Agent.create(self.worker("second"), "Sky")
        with self.slot.transaction(write=True) as writing:
            writing.execute("UPDATE person SET name='New name'")
            with self.worker().transaction() as reader:
                self.assertEqual(reader.execute("SELECT name FROM person").fetchone()[0], "Robin")
            with self.assertRaises(sqlite3.OperationalError), self.worker().transaction(write=True, nowait=True):
                self.fail("Writer bypassed the transaction")
            other.remember("Second slot can keep working")

        def add(i):
            Agent(self.worker()).remember("Note " + str(i))

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(add, range(16)))
        self.assertEqual(len(a.inspect()["memories"]), 16)
        self.assertEqual(len(other.inspect()["memories"]), 1)
        self.assertEqual(a.inspect()["person"]["name"], "New name")

    def test_failed_first_write_never_exposes_the_file(self):
        with self.assertRaisesRegex(ValueError, "cancelled"), self.slot.transaction(write=True, create=True) as db:
            db.execute("CREATE TABLE partial(x)")
            with self.assertRaises(FileNotFoundError), self.worker().transaction():
                self.fail("Partial initialization was visible")
            raise ValueError("cancelled")
        self.assertEqual(list(self.directory.iterdir()), [])
        Agent.create(self.worker(), "Reopened")

    def test_process_loss_rolls_back_unfinished_write(self):
        agent = Agent.create(self.slot, "Robin")
        agent.remember("Committed")
        # Exit with a live write transaction, leaving SQLite to recover the journal.
        result = subprocess.run([sys.executable, "-B", "-c", """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute('PRAGMA cache_size=2')
db.execute('BEGIN IMMEDIATE')
db.execute("UPDATE memories SET text='Uncommitted'")
db.execute('CREATE TABLE interrupted AS SELECT zeroblob(1048576) AS payload')
os._exit(76)
""", str(self.slot.file)], check=False, timeout=15)
        self.assertEqual(result.returncode, 76)
        restarted = Agent(self.worker())
        self.assertEqual(restarted.identity, agent.identity)
        self.assertEqual(restarted.inspect()["memories"][0]["text"], "Committed")
        with restarted.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_schema WHERE name='interrupted'").fetchone())
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_reopening_a_note_checks_withdrawals_without_scanning_other_transfers(self):
        agent = Agent.create(self.slot, "Robin")
        key = agent.remember("Look at the earlier design")
        with agent.store(write=True) as db:
            db.executemany("INSERT INTO selected VALUES(?,?,?,'','',1,?,'',1)",
                           ((f"op-{i}", "memory", f"ref-{i}", "withdrawn") for i in range(3000)))
            db.execute("INSERT INTO selected VALUES('own','memory',?,'','',1,'sent','',1)", (key,))
            for state in ("sent", "withdrawing", "withdrawn"):
                db.execute("UPDATE selected SET state=? WHERE operation='own'", (state,))
                # Bound the real query while allowing full freedom in the query plan.
                db.set_progress_handler(lambda: 1, 1000)
                try:
                    actual = agent_memory._seed(db, key)
                finally:
                    db.set_progress_handler(None, 0)
                self.assertEqual(actual, "Look at the earlier design" if state == "sent" else None)

    def test_recover_consistent_backup_without_running_a_second_worker(self):
        source = Agent.create(self.slot, "Robin")
        source.remember("Published before backup")
        restored = Slot(operator_directory(self), "sample", self.key)
        with source.store() as db, closing(sqlite3.connect(restored.file)) as copy:
            db.backup(copy)
        source.remember("Later work")
        reopened = Agent(restored)
        self.assertEqual(reopened.identity, source.identity)
        self.assertEqual([r["text"] for r in reopened.inspect()["memories"]], ["Published before backup"])
        self.assertEqual(len(source.inspect()["memories"]), 2)

    def test_wrong_operator_slot_and_symlink_preserve_original(self):
        original = Agent.create(self.slot, "Robin")
        bad = self.worker("other")
        shutil.copyfile(self.slot.file, bad.file)
        link = self.worker("link")
        link.file.symlink_to(self.slot.file)
        for slot in (Slot(self.directory, "sample", os.urandom(32)), bad, link):
            with self.subTest(name=slot.name), self.assertRaises(StoreError), slot.transaction(write=True):
                self.fail("Wrong slot was accepted")
        self.assertEqual(Agent(self.worker()).identity, original.identity)

    def test_unavailable_socket_read_is_immediate_and_retryable(self):
        Agent.create(self.slot, "Robin")
        with self.slot.transaction(nowait=True) as db:
            self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 0)
        with self.assertRaises(ValueError) as before:
            agent_mailbox.socket_snapshot(self.slot)  # No mailbox configured.
        for lock in ("IMMEDIATE", "EXCLUSIVE"):
            with self.subTest(lock=lock), closing(sqlite3.connect(self.slot.file)) as blocker:
                blocker.execute("BEGIN " + lock)
                if lock == "IMMEDIATE":
                    # Ordinary reads can still see the last committed state.
                    self.assertEqual(Agent(self.worker()).name, "Robin")
                with self.assertRaises(sqlite3.OperationalError) as error:
                    agent_mailbox.socket_snapshot(self.worker())
                self.assertEqual(error.exception.sqlite_errorcode, sqlite3.SQLITE_BUSY)
            with self.assertRaises(ValueError) as after:
                agent_mailbox.socket_snapshot(self.worker())
            self.assertEqual(str(after.exception), str(before.exception))

    def test_unreadable_file_does_not_stop_a_healthy_sibling(self):
        self.slot.file.write_bytes(b"not a database")
        good = Agent.create(self.worker("healthy"), "Healthy")
        report = agent_cloud.Fleet(self.directory, self.key).tick(["sample", "healthy"])
        self.assertEqual(report["sample"], "check slot")
        self.assertEqual(report["healthy"], "idle")
        self.assertEqual(Agent(self.worker("healthy")).identity, good.identity)
        self.assertEqual(self.slot.file.read_bytes(), b"not a database")
