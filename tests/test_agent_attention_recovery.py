"""Recover automatic local attention without retrying its original inference."""
import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, agent_cloud, agent_inference, agent_local, agent_observation_turn as attention
from studio.agent import Agent
from tests import test_agent_observation_attention as fixture, test_peer_placement


class RecoveryChecks:
    def setUp(self):
        f = self.f = fixture.Attention()
        self.addCleanup(f.doCleanups)
        if self.postgres:
            from tests.pg_fixture import pg_pool
            pool=self.enterContext(pg_pool())
            fleet=agent_cloud.Fleet(pool,os.urandom(32))
            # Same real signed placement and inbox, but a fresh encrypted
            # PostgreSQL personal slot rather than an offline SQLite file.
            def submit(team,name):
                from studio import org_arrivals
                with team.db() as db:
                    token=org_arrivals.invite(db,team.now,batch=team.batch)
                agent=Agent.create(fleet.slot("worker"),name)
                result=agent_arrival.join(agent,token,dict(test_peer_placement.PROFILE,name=name),team.exchange)
                self.assertEqual(result["state"],"submitted")
                return agent
            with patch.object(test_peer_placement.Placement,"submit",submit):
                f.setUp()
        else:
            f.setUp()

    def lost(self, *, paid):
        f=self.f
        a=f.agent
        if paid:
            # The fixture's existing synthetic priced route never reaches a
            # provider: all model responses and Studio packets are local.
            f.paid_attention(goal_budget=100000)
        else:
            a.continuation(dict(route=fixture.ROUTE,effort="low",steps=4,budget_micros=0,
                               observation_sources=["studio_chat"],observation_wake=True))
        original=f.f.dm("Original unconfirmed local observation.")
        f.catch()
        self.assertEqual(attention.wake(a),"ready")
        f.model.side_effect=TimeoutError("Missing original provider receipt.")
        old=a.run()
        self.assertEqual(old["state"],"unknown")
        self.assertEqual(f.model.call_count,1)
        return old,original

    def recover(self, *, paid):
        f=self.f
        old,original=self.lost(paid=paid)
        later=f.f.dm("A later independent observation.")
        f.catch()
        cold=Agent(f.agent.path)
        self.assertEqual(attention.wake(cold),"idle")
        self.assertEqual(f.model.call_count,1)
        # A trusted receipt settles the actual original request, not another
        # inference. A cold standing wake may choose unrelated new input.
        with cold.store(write=True) as db:
            receipt=agent_inference.reconcile(db,cold.actor,old["request_id"],now=agent_local.now(),
                evidence="confirmed-original-model-failure",spent_micros=100 if paid else 0)
            self.assertEqual(receipt["state"],"failed")
        self.assertEqual(attention.wake(Agent(cold.path)),"ready")
        self.assertEqual(f.model.call_count,1)
        exposed=[]
        def answer(route,prompt,**kwargs):
            exposed.extend(item["id"] for item in json.loads(prompt)["local_observations"])
            return f.choice("answer","Local consideration complete.",consider=[])
        f.model.side_effect=answer
        self.assertEqual(Agent(cold.path).run()["state"],"completed")
        self.assertEqual(f.model.call_count,2)
        # Existing zero-charge policy permits new compositions. A paid
        # failure retains its exact old input fence, even while the old goal
        # has not yet been manually recovered.
        expected=[f.qualified(later)] if paid else [f.qualified(original),f.qualified(later)]
        self.assertEqual(exposed,expected)
        self.assertEqual(attention.wake(Agent(cold.path)),"idle")
        # The original goal still supports explicit, no-dispatch receipt
        # recovery and has not had its operation replaced by this wake.
        self.assertEqual(Agent(cold.path).run(goal=old["goal"])["state"],"failed")
        self.assertEqual(f.model.call_count,2)
        self.assertEqual(cold.observations()["pending"],2)

    def test_reconciled_zero_charge_failure_allows_later_consideration(self):
        self.recover(paid=False)

    def test_reconciled_paid_failure_does_not_resurface_original_inputs(self):
        self.recover(paid=True)


class LocalAttentionRecovery(RecoveryChecks,TestCase):
    postgres=False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable loopback PostgreSQL")
class PostgresAttentionRecovery(RecoveryChecks,TestCase):
    postgres=True
