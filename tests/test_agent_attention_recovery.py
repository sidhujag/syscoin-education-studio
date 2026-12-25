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

    def test_empty_wake_skips_terminal_work_history_but_preserves_current_allocation(self):
        from contextlib import contextmanager
        from studio import agent_iterative, agent_messages
        f=self.f
        a=f.agent
        a.continuation(dict(route=fixture.ROUTE,effort="low",steps=4,budget_micros=0,
                            observation_sources=["studio_chat"],observation_wake=True))
        goal=a.goal("Completed ordinary task.")
        f.model.return_value=f.choice("answer","Done.")
        self.assertEqual(a.run(goal=goal)["state"],"completed")
        f.model.reset_mock()
        def measure():
            ticks=[]
            original=a.store
            @contextmanager
            def counted(*args,**kwargs):
                with original(*args,**kwargs) as db:
                    db.set_progress_handler(lambda:ticks.append(1) or 0,100)
                    try:
                        yield db
                    finally:
                        db.set_progress_handler(None,0)
            with patch.object(a,"store",counted):
                result=attention.wake(a)
            self.assertEqual(result,"idle")
            f.model.assert_not_called()
            return len(ticks)
        small=measure()
        with a.store(write=True) as db:
            # Duplicate only the real terminal ordinary goal shape, not its
            # model receipt or any observation. There is no unresolved work.
            db.execute("""WITH RECURSIVE h(n) AS(SELECT 1 UNION ALL SELECT n+1 FROM h WHERE n<50000)
                INSERT INTO goals(id,objective,brief,memories,context,tool,arguments,step,phase,state,reason,result,created)
                SELECT 'old-'||n,objective,brief,memories,context,tool,arguments,step,phase,state,reason,result,created
                FROM h CROSS JOIN goals WHERE id=?""",(goal,))
            db.execute("""WITH RECURSIVE h(n) AS(SELECT 1 UNION ALL SELECT n+1 FROM h WHERE n<50000)
                INSERT INTO agent_goal_loops(goal,config,route,effort,offer,claim)
                SELECT 'old-'||n,config,route,effort,offer,claim
                FROM h CROSS JOIN agent_goal_loops WHERE goal=?""",(goal,))
            db.execute("ANALYZE")
        self.assertLessEqual(measure(),small+20)
        def compare_plan():
            with a.store() as db:
                base=json.loads(agent_iterative._standing(db)["config"])
                def check():
                    return attention._plan(db,a,fixture.ROUTE,base["routes"][fixture.ROUTE],automatic=True)
                actual=check()
                # The previous planner has exactly the same body after the
                # optional existence shortcut.
                with patch.object(attention,"_pending_exists",return_value=True):
                    expected=check()
                self.assertEqual(actual,expected)
                return actual
        first=f.f.dm("Current signed observation.")
        f.catch()
        self.assertTrue(compare_plan())
        with a.store(write=True) as db:
            scope=agent_messages._scope(db)
            body=json.loads(db.execute("SELECT payload FROM arrival_observations WHERE event=?",(first,)).fetchone()[0])
            agent_messages._store_observations(db,scope,[dict(body,id=10000+i,at=body["at"]+i)
                for i in range(12000)],replay=True)
        self.assertTrue(compare_plan())
        self.assertEqual(attention.wake(a),"ready")
        self.assertIsNone(compare_plan())  # An existing allocation still blocks.
        f.model.assert_not_called()

    def test_empty_pending_does_not_settle_or_replay_unknown_receipt(self):
        f=self.f
        old,original=self.lost(paid=False)
        f.agent.consume_observations([f.qualified(original)],retain=False)
        self.assertEqual(attention.wake(Agent(f.agent.path)),"idle")
        with f.agent.store() as db:
            self.assertEqual(agent_inference.receipt(db,f.agent.actor,old["request_id"])["state"],"unknown")
        later=f.f.dm("Later signed observation.")
        f.catch()
        self.assertEqual(attention.wake(Agent(f.agent.path)),"idle")
        self.assertEqual(f.model.call_count,1)

    def test_reconciled_zero_charge_failure_allows_later_consideration(self):
        self.recover(paid=False)

    def test_reconciled_paid_failure_does_not_resurface_original_inputs(self):
        self.recover(paid=True)


class LocalAttentionRecovery(RecoveryChecks,TestCase):
    postgres=False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable loopback PostgreSQL")
class PostgresAttentionRecovery(RecoveryChecks,TestCase):
    postgres=True
