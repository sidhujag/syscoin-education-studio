"""Exact managed session recovery after SDK setup. No live network."""
import os
from unittest import TestCase, skipUnless

from studio import agent_cloud, agent_inference as ai, agent_managed as managed
from studio.agent import Agent
from tests import test_agent_managed as fixture
from tests.test_agent_model_pool import MODEL


class Recovery:
    def setUp(self):
        pool = self.enterContext(self.pool()) if self.postgres else None
        self.s = s = fixture.Sessions()
        self.addCleanup(s.doCleanups)
        s.setUp()
        if pool is not None:
            self.fleet = agent_cloud.Fleet(pool, b"b"*32)
            s.agent = Agent.create(self.fleet.slot("managed-recovery"), "Recovery")
        self.agent = s.agent
        s.grant()

    def pool(self):
        from tests.pg_fixture import pg_pool
        return pg_pool()

    def _revoked(self, lost):
        s = self.s
        s.lose = lost
        self.assertEqual(s.use()["state"], "waiting")
        if lost:
            self.assertFalse(managed.status(self.agent, "sample")["session"])
        before = list(s.wire)

        def revoke_then_client(**kw):
            with self.agent.store(write=True) as db:
                ai.revoke(db, self.agent.actor, MODEL)
            return s.client(**kw)

        s.api.side_effect = revoke_then_client
        state = s.settle()
        self.assertEqual(s.wire, before)
        self.assertEqual(state, "unknown")
        self.assertEqual(s.window(), (1, 80000, 1))
        self.assertEqual(len(s.records), 1)
        s.api.side_effect = s.client
        self.assertEqual(s.settle(), "unknown")
        self.assertEqual(s.wire, before)

    def test_revoked_exact_session_during_client_setup(self):
        self._revoked(False)

    def test_revoked_lost_creation_during_client_setup(self):
        self._revoked(True)

    def test_replaced_lease_before_recovery_never_reads_old_job(self):
        s = self.s
        self.assertEqual(s.use()["state"], "waiting")
        before = list(s.wire)
        successor = []

        def replace_then_client(**kw):
            s.now += 91
            successor.append(managed._claim(self.agent))
            return s.client(**kw)

        s.api.side_effect = replace_then_client
        self.assertEqual(s.settle(), "unknown")
        self.assertEqual(s.wire, before)
        self.assertEqual(len(successor), 1)
        self.assertIsNotNone(successor[0])
        self.assertEqual(s.window(), (1, 80000, 1))
        s.api.side_effect = s.client
        managed._step(self.agent, successor[0])
        self.assertEqual(managed.status(self.agent, "sample")["state"], "completed")
        self.assertEqual(s.window(), (1, 30000, 0))
        self.assertEqual(sum(v == "POST" for v, _, _ in s.wire), 1)

    def test_pause_during_client_setup_allows_original_receipt_only(self):
        s = self.s
        self.assertEqual(s.use()["state"], "waiting")

        def pause_then_client(**kw):
            self.agent.pause()
            return s.client(**kw)

        s.api.side_effect = pause_then_client
        self.assertEqual(s.settle(), "failed")
        self.assertEqual([v for v, _, _ in s.wire], ["POST", "GET"])
        self.assertEqual(s.window(), (1, 30000, 0))
        self.assertEqual(s.use(), {"state": "held"})


    def test_cancel_during_client_setup_allows_original_receipt_only(self):
        s = self.s
        self.assertEqual(s.use()["state"], "waiting")

        def cancel_then_client(**kw):
            self.assertTrue(managed.cancel(self.agent, "sample")["cancel"])
            return s.client(**kw)

        s.api.side_effect = cancel_then_client
        self.assertEqual(s.settle(), "failed")
        self.assertEqual([v for v, _, _ in s.wire], ["POST", "GET"])
        self.assertEqual(s.window(), (1, 30000, 0))
        self.assertEqual(s.use(), {"state": "held"})


@skipUnless(fixture.openai, "Requires the installed OpenAI SDK.")
class SealedFixtureRecovery(Recovery, TestCase):
    postgres = False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL") and fixture.openai, "Requires isolated loopback PostgreSQL.")
class PostgresRecovery(Recovery, TestCase):
    postgres = True
