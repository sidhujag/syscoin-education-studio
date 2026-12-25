"""A rolled-back local method can settle its original Studio transfer receipt."""
import os
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_tools
from studio.agent import Agent
from tests import seeded_roster
from tests.test_agent_cooperation import charter, OBJECTIVE
from tests.test_agent_connector import EXAMPLES


@skipUnless(find_spec("wasmtime"), "Install the tools extra")
class TransferReceipt(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.terms = dict(include_update=False)
        self.prepare()
        challenge = charter(self.root, create=True, **self.terms)
        self.a = challenge.people["auxpow"].agent
        self.host = self.a._studio
        self.reader = challenge.people["protocol"].agent
        self.tool = self.a.synthesize("crate", EXAMPLES, objective=OBJECTIVE)
        self.operation = self.a.share("tool", self.tool["id"], version=self.tool["version"])

    def prepare(self):
        pass

    def lose_ack_and_rollback(self, *, commit):
        send = self.host.send
        receipts = []

        def lose(*args):
            if commit:
                receipts.append(send(*args))
            raise TimeoutError("Original transfer acknowledgement lost.")

        with patch.object(self.host, "send", side_effect=lose) as sent:
            self.assertEqual(self.a.sync()[0]["state"], "unknown")
            sent.assert_called_once()
        self.assertEqual(self.a.rollback_tool(self.tool["id"], self.tool["version"], reason="Retire local version."), 0)
        with self.a.store() as db:
            self.assertFalse(agent_tools.discover(db, self.a.actor))
        return receipts[0] if receipts else None

    def local(self, agent):
        with agent.store() as db:
            return dict(db.execute("SELECT * FROM selected WHERE operation=?", (self.operation,)).fetchone())

    def remote(self):
        with self.host._db() as db:
            return [tuple(r) for r in db.execute("SELECT state,kind,revision,digest,receipt FROM org_portable_operations WHERE operation=?",
                                                (self.operation,))]

    def reconnect(self):
        cold = Agent(self.a.path)
        with patch.object(self.host, "send", side_effect=AssertionError("Do not resend a rolled-back method.")) as send:
            result = cold.connect(self.host)
            send.assert_not_called()
        return cold, result

    def test_original_shared_receipt_survives_local_rollback_and_reconnect(self):
        expected = self.lose_ack_and_rollback(commit=True)
        self.assertEqual((expected["state"], expected["review"]), ("shared", "pending"))
        self.assertEqual(self.host.receipt(self.a._binding, self.local(self.a)), expected)
        before = self.remote()
        self.assertFalse(self.reader._studio.methods(self.reader._binding))
        cold, receipts = self.reconnect()
        self.assertEqual(receipts, [expected])
        self.assertFalse(cold.sync())
        self.assertEqual(self.local(cold)["state"], "shared")
        self.assertEqual(self.remote(), before)
        self.assertFalse(self.reader._studio.methods(self.reader._binding))
        with cold.store() as db:
            self.assertFalse(agent_tools.discover(db, cold.actor))
        with self.assertRaises(ValueError):
            cold.share("tool", self.tool["id"], version=self.tool["version"])

    def test_missing_receipt_never_authorizes_new_transfer(self):
        self.lose_ack_and_rollback(commit=False)
        cold, receipts = self.reconnect()
        self.assertEqual(receipts[0]["state"], "held")
        self.assertEqual(self.local(cold)["state"], "held")
        self.assertEqual(self.remote(), [])

    def test_new_grant_generation_cannot_rebase_original_transfer(self):
        self.lose_ack_and_rollback(commit=True)
        before = self.remote()
        self.host.bump(self.a)
        cold, receipts = self.reconnect()
        self.assertEqual(receipts[0]["state"], "held")
        self.assertIsNone(self.host.receipt(cold._binding, self.local(cold)))
        self.assertEqual(self.remote(), before)

    def test_mismatched_selection_cannot_claim_original_receipt(self):
        expected = self.lose_ack_and_rollback(commit=True)
        original = self.local(self.a)["digest"]
        before = self.remote()
        with self.a.store(write=True) as db:
            db.execute("UPDATE selected SET digest=? WHERE operation=?", ("0" * 64, self.operation))
        cold, receipts = self.reconnect()
        self.assertEqual(receipts[0]["state"], "held")
        self.assertEqual(self.remote(), before)
        with cold.store(write=True) as db:
            db.execute("UPDATE selected SET digest=? WHERE operation=?", (original, self.operation))
        _, receipts = self.reconnect()
        self.assertEqual(receipts, [expected])
        self.assertEqual(self.remote(), before)

    def test_newer_withdrawal_wins_even_after_exact_receipt_read(self):
        expected = self.lose_ack_and_rollback(commit=True)
        read = self.host.receipt

        def withdraw_after_read(*args):
            receipt = read(*args)
            self.assertEqual(receipt, expected)
            owner = Agent(self.a.path)
            owner.connect(self.host, reconcile=False)
            self.assertTrue(owner.withdraw(self.operation))
            return receipt

        with patch.object(self.host, "receipt", side_effect=withdraw_after_read) as lookup:
            cold, receipts = self.reconnect()
            lookup.assert_called_once()
        self.assertEqual(receipts[0]["state"], "withdrawn")
        self.assertEqual(self.local(cold)["state"], "withdrawn")
        self.assertEqual(self.remote()[0][0], "withdrawn")
        self.assertFalse(cold.sync())


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable PostgreSQL")
class PostgresTransferReceipt(TransferReceipt):
    def prepare(self):
        from studio.agent_cloud import Fleet
        from studio.pg_workspace import Workspace
        from tests.pg_fixture import pg_pool

        self.enterContext(seeded_roster.workspace())
        self.terms.update(workspace=Workspace(self.enterContext(pg_pool()), Path(__file__).resolve().parents[1] / "sources"),
                          slots=Fleet(self.enterContext(pg_pool()), os.urandom(32)))
