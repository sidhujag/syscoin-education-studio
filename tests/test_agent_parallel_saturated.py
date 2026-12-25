"""Optional lane discovery stops only at proven payer saturation."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_inference as ai, agent_models, agent_parallel
from studio.agent import Agent
from tests.test_agent_cli_person import PersonChecks


class Cases:
    def setUp(self):
        PersonChecks.setUp(self)
        self.agent = Agent.create(PersonChecks.location(self,"worker"),"Worker")
        for name in ("HTTPConnection","HTTPSConnection"):
            self.enterContext(patch.object(agent_models,name,side_effect=AssertionError("Offline only.")))

    def goals(self,count,label="Question"):
        return [self.agent.goal(f"{label} {i}",text="Local evidence.",local_only=True) for i in range(count)]

    def choose(self, expected, inspected):
        with patch.object(agent_parallel,"_offer",wraps=agent_parallel._offer) as offers, \
                patch.object(agent_models,"complete") as model:
            chosen=agent_parallel.choose(self.agent,4)
            self.assertEqual([item.goal for item in chosen],expected)
            self.assertEqual(offers.call_count,inspected)
            model.assert_not_called()
        with self.agent.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs").fetchone())
        return chosen

    def test_only_payer_saturated_before_large_ready_queue(self):
        with self.agent.store(write=True) as db:
            ai.grant(db,self.agent.actor,calls=1)
        # Genuine local goals, not fabricated pending model receipts. The
        # native large queue and sealed PG both use the production driver.
        ids=self.goals(256 if self.postgres else 12000)
        chosen,=self.choose(ids[:1],1)
        self.assertEqual(chosen.run(),"completed")
        self.assertEqual(agent_parallel.choose(self.agent,4),[])
        with self.agent.store() as db:
            row,=db.execute("SELECT route,state,dispatches,cost FROM agent_model_runs")
            self.assertEqual(tuple(row),("local:extractive","completed",1,0))

    def multiple(self, *, unseen=False):
        with self.agent.store(write=True) as db:
            ai.grant(db,self.agent.actor,calls=1)
            ai.grant(db,self.agent.actor,route="bm25:passages",payer="review",calls=1)
            if unseen:
                # This current grant is never selected by the queued
                # objectives. Its payer must not be assumed saturated.
                ai.grant(db,self.agent.actor,route="llama:demo",payer="unused",private=True,calls=1)
        self.agent.prefer("bm25:passages",objective="Review")
        first=self.goals(64)[0]
        other=self.agent.goal("Review",text="Other evidence.",local_only=True)
        self.goals(64,"After")
        self.choose([first,other],129 if unseen else 65)

    def test_later_distinct_payer_keeps_its_original_lane(self):
        self.multiple()

    def test_unseen_grant_keeps_discovery_conservative(self):
        self.multiple(unseen=True)

    def test_zero_cost_route_still_fills_offered_call_capacity(self):
        with self.agent.store(write=True) as db:
            ai.grant(db,self.agent.actor,calls=1000)
        self.choose(self.goals(8)[:4],4)


class Native(Cases,TestCase):
    postgres=False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable PostgreSQL")
class Postgres(Cases,TestCase):
    postgres=True
