"""One stopped, synthetic workspace in a disposable loopback PostgreSQL schema."""
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
import json
import os
from threading import Barrier
import time
from unittest import TestCase
from unittest.mock import Mock, patch

from tests.pg_fixture import pg_pool
from studio import cloud, cloud_personal_slots as profiles, org_pods, org_store
from studio.agent import Agent
from studio.agent_postgres import StoreError


class PersonalSlots(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, STUDIO_INITIAL_ROSTER="demo"))
        self.pool = self.enterContext(pg_pool())
        self.config = cloud.Config("https://studio.example.invalid", "synthetic.apps.googleusercontent.com", "owner@example.invalid", (),
                                   self.new_root(), "test-model", deployment="build-one")
        self.service = cloud.Service(self.config, self.pool)
        self.workspace = self.service.swarm.db_path

    @staticmethod
    def new_root():
        return base64.urlsafe_b64encode(os.urandom(32)).decode()

    def status(self):
        return profiles.status(self.service)

    def prepare(self, token=None, authorize=lambda: True):
        return profiles.change(self.service, dict(preview=self.status()["preview"] if token is None else token),
                               authorize=authorize)

    def test_preview_and_prepare_without_work_or_private_material(self):
        with self.workspace.org_database(write=True) as db:
            org_pods.configure(db, "engineering", revision=0, voice="ash", recall=3)
            org_store.event(db, 100, "owner", "message", "Secret subject", "Secret question",
                            peer="engineering", notify=True)
            org_store.remember(db, 101, "engineering", "personal", org_store.member(db, "engineering"),
                               "note", "Secret title", "Secret text", "Personal reflection")
            roster = dict(db.execute("SELECT id,name FROM org_members WHERE active=1"))
            control = tuple(org_store.settings(db))
        self.assertEqual(len(roster), 42)
        revision = self.workspace.revision()
        before = self.status()
        self.assertEqual(set(before), {"members", "paused", "missing", "blocked", "reason", "preview"})
        self.assertEqual((before["members"], before["paused"], before["missing"], before["blocked"]), (42, 0, 42, 0))
        self.assertRegex(before["preview"], r"^[0-9a-f]{64}$")
        self.assertEqual(self.status(), before)
        self.assertEqual(self.workspace.revision(), revision)
        with self.pool.connection() as pg:
            self.assertIsNone(pg.execute("SELECT to_regclass('agent_snapshots')").fetchone()[0])
        with patch.object(Agent, "run", side_effect=AssertionError("no worker")), \
             patch.object(self.service.vault, "read", side_effect=AssertionError("no keys")):
            after = self.prepare(before["preview"])
        self.assertEqual(after, dict(members=42, missing=0, blocked=0, paused=42, created=42, preview="", reason=""))
        with self.workspace.org_database() as db:
            self.assertEqual(tuple(org_store.settings(db)), control)
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE body='Secret question'").fetchone()[0], 1)
            self.assertFalse(db.execute("SELECT 1 FROM org_portable_access").fetchone())
            space = db.execute("SELECT id FROM org_portable_space").fetchone()[0]
        cold = cloud.Service(self.config, self.pool)
        self.assertEqual(dict(profiles.status(cold), created=42), after)
        identities = set()
        for actor, name in roster.items():
            agent = Agent(profiles.slot(cold, actor))
            identities.add(agent.identity)
            self.assertEqual((agent.actor, agent.name), (actor, name))
            with agent.store() as personal:
                self.assertEqual(personal.execute("SELECT paused FROM person").fetchone()[0], 1)
                meta = json.loads(personal.execute("SELECT migration FROM device").fetchone()[0])
                self.assertEqual(meta["space"], space)
                if actor == "engineering":
                    self.assertEqual(meta["baseline"], dict(voice="ash", recall=3))
                    self.assertEqual(meta["revision"], 1)
                for table in ("memories", "goals", "selected", "agent_model_runs"):
                    self.assertFalse(personal.execute(f"SELECT 1 FROM {table}").fetchone())
                self.assertCountEqual([row[0] for row in personal.execute("SELECT route FROM agent_model_grants")],
                                      ["local:extractive", "bm25:passages"])
                self.assertFalse(personal.execute("SELECT 1 FROM sqlite_master WHERE name='personal_connections'").fetchone())
        self.assertEqual(len(identities), 42)
        surface = json.dumps([before, after, profiles.status(cold)])
        for secret in (*identities, self.config.encryption, self.workspace.record_namespace, space, "Secret", "engineering"):
            self.assertNotIn(secret, surface)

    def test_exact_preview_and_owner_freshness(self):
        token = self.status()["preview"]
        for data in ({}, None, {"preview": 3}, {"preview": token, "actor": "rpc"}, {"preview": token + "0"}):
            with self.assertRaises(ValueError):
                profiles.change(self.service, data, authorize=lambda: True)
        with self.assertRaises(PermissionError):
            self.prepare(token, authorize=lambda: False)
        with self.pool.connection():
            # The handler may catch this exception inside another PG transaction.
            with self.assertRaises(PermissionError):
                self.prepare(token, authorize=Mock(side_effect=[True, False]))
        self.assertEqual(self.status()["preview"], token)
        with self.pool.connection() as pg:
            self.assertIsNone(pg.execute("SELECT to_regclass('agent_snapshots')").fetchone()[0])
        with self.workspace.org_database(write=True) as db:
            org_pods.configure(db, "rpc", revision=0, voice="ash", recall=3)
        with self.assertRaises(org_store.Conflict):
            self.prepare(token)
        token = self.status()["preview"]
        with self.workspace.org_database(write=True) as db:
            db.execute("UPDATE org_members SET name='New Name' WHERE id='rpc'")
        with self.assertRaises(org_store.Conflict):
            self.prepare(token)
        token = self.status()["preview"]
        with self.workspace.org_database(write=True) as db:
            db.execute("UPDATE org_control SET epoch=epoch+1")
        with self.assertRaises(org_store.Conflict):
            self.prepare(token)
        self.assertEqual(self.status()["missing"], 42)

    def test_stopped_and_all_turns_drained(self):
        token = self.status()["preview"]
        with self.workspace.org_database(write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
        self.assertEqual(self.status()["preview"], "")
        with self.assertRaises(org_store.Conflict):
            self.prepare(token)
        now = int(time.time())
        with self.workspace.org_database(write=True) as db:
            db.execute("UPDATE org_control SET enabled=0")
            db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                VALUES('rpc',1,?,?,'test-model','interrupted')""", (now, now + 60))
        self.assertFalse(self.status()["preview"])
        with self.assertRaises(org_store.Conflict):
            self.prepare(token)
        with self.workspace.org_database(write=True) as db:
            db.execute("UPDATE org_turns SET finished_at=?", (now,))
        self.assertEqual(self.status()["preview"], token)
        self.assertEqual(self.prepare(token)["created"], 42)

    def test_interrupted_batch_rolls_back_and_resumes(self):
        token = self.status()["preview"]
        version = self.workspace.revision()
        original = profiles._create
        count = 0
        def interrupt(*args):
            nonlocal count
            original(*args)
            count += 1
            if count == 17:
                raise OSError("simulated interruption")
        with patch.object(profiles, "_create", side_effect=interrupt), self.assertRaises(OSError):
            self.prepare(token)
        self.assertEqual(count, 17)
        self.assertEqual(self.workspace.revision(), version)
        self.assertEqual(self.status()["preview"], token)
        with self.pool.connection() as pg:
            self.assertIsNone(pg.execute("SELECT to_regclass('agent_snapshots')").fetchone()[0])
        with self.pool.connection() as pg, pg.transaction(force_rollback=True):
            self.assertEqual(self.prepare(token)["created"], 42)
            self.assertEqual(self.status()["paused"], 42)
        self.assertEqual(self.status()["preview"], token)
        self.assertEqual(self.prepare(token)["created"], 42)

    def test_lost_commit_receipt_reopens_without_reissuing(self):
        token = self.status()["preview"]
        original = self.pool.connection

        @contextmanager
        def lose_reply():
            outer = getattr(self.pool.local, "connection", None) is None
            with original() as pg:
                yield pg
            if outer:
                raise OSError("lost reply after commit")

        with patch.object(self.pool, "connection", lose_reply), self.assertRaises(OSError):
            self.prepare(token)
        cold = cloud.Service(self.config, self.pool)
        self.assertEqual(profiles.status(cold)["paused"], 42)
        identity = Agent(profiles.slot(cold, "rpc")).identity
        revision = self.workspace.revision()
        with self.assertRaises(org_store.Conflict):
            self.prepare(token)
        self.assertEqual(self.workspace.revision(), revision)
        self.assertEqual(Agent(profiles.slot(self.service, "rpc")).identity, identity)

    def test_simultaneous_previews_and_commits(self):
        peer = cloud.Service(self.config, self.pool)
        barrier = Barrier(2)
        def issue(service):
            token = profiles.status(service)["preview"]
            barrier.wait(timeout=10)
            try:
                return profiles.change(service, {"preview": token}, authorize=lambda: True)["created"]
            except org_store.Conflict:
                return "refresh"
        with ThreadPoolExecutor(2) as executor:
            self.assertCountEqual(executor.map(issue, [self.service, peer]), [42, "refresh"])
        self.assertEqual(self.status()["paused"], 42)
        with self.pool.connection() as pg:
            self.assertEqual(pg.execute("SELECT count(*),max(revision) FROM agent_snapshots").fetchone(), (42, 1))

    def test_new_member_and_simulated_reader_stay_separate(self):
        old = self.status()["preview"]
        with self.workspace.org_database(write=True) as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES('rpc')")
        with self.assertRaises(org_store.Conflict):
            self.prepare(old)
        self.assertEqual(self.prepare()["created"], 41)
        with self.assertRaises(FileNotFoundError):
            Agent(profiles.slot(self.service, "rpc"))
        identity = Agent(profiles.slot(self.service, "engineering")).identity
        with self.workspace.org_database(write=True) as db:
            db.execute("DELETE FROM org_reading WHERE member_id='rpc'")
        self.assertEqual(self.status()["missing"], 1)
        self.assertEqual(self.prepare()["created"], 1)
        self.assertEqual(Agent(profiles.slot(self.service, "engineering")).identity, identity)
        self.assertNotEqual(Agent(profiles.slot(self.service, "rpc")).identity, identity)

    def test_used_slots_and_unrecognized_images_are_never_replaced(self):
        self.prepare()
        one = Agent(profiles.slot(self.service, "engineering"))
        two = Agent(profiles.slot(self.service, "coordinator"))
        one.resume()
        one.pause()
        two.remember("My private choice")
        with self.workspace.org_database(write=True) as db:
            db.execute("DELETE FROM org_hosted_personal WHERE actor='rpc'")
            org_store.hire(db, int(time.time()), org_store.member(db, "engineering"), "staff",
                           "Carla Test", "Document fixes", "Global", owner=True)
        status = self.status()
        self.assertEqual((status["blocked"], status["missing"], status["paused"]), (3, 1, 39))
        self.assertEqual(status["preview"], "")
        self.assertNotIn("private choice", json.dumps(status))
        with self.assertRaises(org_store.Conflict):
            self.prepare("0"*64)
        self.assertEqual(Agent(profiles.slot(self.service, "coordinator")).recall("private choice")[0]["text"],
                         "My private choice")
        self.assertEqual(Agent(profiles.slot(self.service, "engineering")).identity, one.identity)

    def test_wrong_key_and_damaged_ciphertext_are_held(self):
        self.prepare()
        old = profiles.slot(self.service, "engineering")
        self.service.config = replace(self.config, encryption=self.new_root())
        wrong = profiles.slot(self.service, "engineering")
        self.assertEqual(old._slot, wrong._slot)
        with self.assertRaises(StoreError):
            Agent(wrong)
        self.assertEqual(self.status()["blocked"], 42)
        self.service.config = self.config
        with self.pool.connection() as pg:
            pg.execute("DELETE FROM agent_snapshot_blocks WHERE slot=%s AND ordinal=0", (old._slot,))
        self.assertEqual(self.status()["blocked"], 1)
        self.assertFalse(self.status()["preview"])
        with self.assertRaises(StoreError):
            Agent(old)

    def test_older_personal_migration_or_existing_grant_prevents_a_second_copy(self):
        from studio.agent_connector import Studio
        before = self.status()["preview"]
        old = Agent.migrate(profiles.slot(self.service, "rpc"), self.workspace, "rpc")
        old.pause()
        Studio(self.workspace, "rpc").authorize(old, kinds=["read"], expires=int(time.time()) + 300)
        self.assertEqual(self.status()["blocked"], 1)
        with self.assertRaises(org_store.Conflict):
            self.prepare(before)
        self.assertEqual(old.identity, Agent(profiles.slot(self.service, "rpc")).identity)
        self.assertEqual(self.status()["missing"], 41)
