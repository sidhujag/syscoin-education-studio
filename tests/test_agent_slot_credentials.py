"""Operator slots retain readable history while credentials stay bound to their owners."""
from base64 import urlsafe_b64encode
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_arrival as wire, agent_cloud as cloud, agent_hiring as hiring
from studio import agent_store, client_stream, sdk
from studio.agent import Agent


ORIGIN = wire.https("https://studio.example.invalid").studio_origin


class SlotCredentials(TestCase):
    def setUp(self):
        for operation in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(operation, side_effect=AssertionError("Offline only")))
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.root = os.urandom(32)
        self.fleet = cloud.Fleet(self.directory, self.root)
        self.agent = Agent.create(self.fleet.slot("one"), "Rowan")
        self.workspace = os.urandom(32).hex()

    def reopen(self, name="one"):
        return Agent(cloud.Fleet(self.directory, self.root).slot(name))

    def place(self):
        public = wire.public_key(self.agent)
        with self.agent.store(write=True) as db:
            db.execute("""UPDATE arrival_link SET workspace=?, reference=?, origin=?,
                id=1, state='placed', member='writer'""", (self.workspace, os.urandom(16).hex(), ORIGIN))
        return public

    def test_cold_signer_and_stream_use_the_same_key_and_history_stays_readable(self):
        key = self.place()
        with self.agent.store() as db:
            row = wire._link(db)
            raw = wire._signer(db, row).private_bytes_raw()
            self.assertNotEqual(row["signer"], raw)
        question = "Compare copper and silver conductors."
        self.agent.goal(question)
        worker = self.reopen()
        self.assertEqual(wire.public_key(worker, create=False), key)
        self.assertEqual(client_stream.snapshot(worker).public_key, key)
        packet = wire._request(worker, "status", {}, "", observe=True)
        self.assertEqual(wire._verify(key, b"request", packet)["identity"], worker.identity)
        target = self.directory / "transfer"
        worker.export(target)
        data = worker.path.file.read_bytes()
        self.assertIn(question.encode(), data)
        for secret in (self.root, raw):
            self.assertNotIn(secret, data)
            self.assertNotIn(secret.hex().encode(), data)
            self.assertNotIn(secret.hex().encode(), target.read_bytes())
        another = Agent.create(self.fleet.slot("two"), "Kai")
        with another.store() as db, self.assertRaises(agent_store.StoreError):
            wire._signer(db, row)

    def test_managed_file_requires_its_slot_even_before_first_signing(self):
        file = self.agent.path.file
        with self.assertRaises(agent_store.StoreError):
            Agent(file)
        for options in (dict(write=True), dict(detached=True)):
            with self.assertRaises(agent_store.StoreError), agent_store.database(file, **options):
                self.fail("A managed file was opened as an unkeyed file")
        self.assertEqual(wire.public_key(self.reopen(), create=False), "")
        key = wire.public_key(self.agent)
        self.assertEqual(wire.public_key(self.reopen(), create=False), key)

    def test_file_agent_and_sdk_keep_their_own_standalone_signers(self):
        worker = Agent.create(self.directory / "local", "Kai")
        client = sdk.Client.create(self.directory / "signing", Mock())
        for local in (worker, client):
            key = wire.public_key(local)
            with local.store() as db:
                raw = wire._link(db)["signer"]
                self.assertEqual(len(raw), 32)
                self.assertEqual(wire._public(wire.Ed25519PrivateKey.from_private_bytes(raw)), key)
        self.assertEqual(sdk.Client(client.path, client.transport).public_key, client.public_key)
        with self.assertRaises(ValueError):
            cloud.put_secret(worker, "paid", "openai", "unavailable-to-files")

    def test_credential_rotation_and_reinstall_preserve_binding(self):
        secret = "private-provider-secret-for-this-test"
        cloud.put_secret(self.agent, "work", "openai", secret)
        def saved():
            with self.agent.store() as db:
                row = db.execute("SELECT value FROM personal_connections WHERE label='work'").fetchone()
                return row[0], cloud.connection_generation(db, "work", "openai")
        before, generation = saved()
        self.assertNotIn(secret.encode(), self.agent.path.file.read_bytes())
        self.assertTrue(cloud.use_secret(self.reopen(), "work", "openai", lambda value: value == secret))
        cloud.put_secret(self.agent, "work", "openai", secret)
        self.assertEqual(saved(), (before, generation))
        with self.assertRaises(ValueError):
            cloud.put_secret(self.agent, "work", "anthropic", secret, replace=True)
        cloud.put_secret(self.agent, "work", "openai", secret + "-new", replace=True)
        self.assertNotEqual(saved()[1], generation)
        self.assertTrue(cloud.forget_secret(self.agent, "work", "openai"))
        cloud.put_secret(self.agent, "work", "openai", secret)
        with self.agent.store(write=True) as db:
            self.assertFalse(cloud.secret_current(self.agent, db, "work", "openai", secret, generation))
            db.execute("UPDATE personal_connections SET value=? WHERE label='work'", (before,))
        with self.assertRaises(agent_store.StoreError):
            cloud.use_secret(self.reopen(), "work", "openai", self.fail)

    def test_pending_invitation_reopens_once_and_is_cleared_on_conclusion(self):
        self.place()
        config = hiring.Settings(parent="one", origin=ORIGIN, max_agents=1, self_start=True,
                                 grants=(dict(route="llama:local", calls=4, port=8080),))
        profile = dict(name="Kai", role="Reviewer", region="Global",
                       qualifications="I review product copy.", introduction="I can check instructions.")
        child = hiring.prepare_private(self.agent, config, "offer", profile, current=lambda: True, fleet=self.fleet)
        raw = bytes.fromhex(self.workspace) + os.urandom(48)
        token = wire._INVITE + urlsafe_b64encode(raw).decode("ascii").rstrip("=")
        issue = Mock(return_value=dict(state="invited", invitation=token, expires=1800000000))
        for _ in range(2):
            self.assertEqual(hiring._stage_private(self.reopen(), config, "offer", self.reopen(child.path.name),
                                                   issue, lambda: True, expected=token), "invited")
        issue.assert_called_once()
        self.assertNotIn(token.encode(), child.path.file.read_bytes())
        with child.store() as db:
            self.assertEqual(hiring._offer(db, "offer")["invitation"], token)
        self.assertEqual(hiring._conclude(child, dict(operation="offer"), "declined"), "declined")
        with child.store() as db:
            self.assertEqual(hiring._offer(db, "offer")["invitation"], "")
