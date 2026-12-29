"""A personal snapshot reads loop display policies once, not once per goal."""
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_inference as ai, agent_iterative, agent_models
from studio.agent import Agent


ROUTE = "llama:inspect-fixture"


class InspectPolicies(TestCase):
    postgres = False

    def test_retained_ordinary_and_loop_goals_share_one_read_only_projection(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        if self.postgres:
            from studio.agent_postgres import Postgres
            from tests.pg_fixture import pg_pool
            pool = self.enterContext(pg_pool())
            path, restored_path = (Postgres(pool, name, os.urandom(32)) for name in ("original","restored"))
        else:
            path, restored_path = directory/"original", directory/"restored"
        a = Agent.create(path,"Synthetic Worker")
        original = Agent.store

        def inspect(worker, *, person_only=False):
            sql = []
            @contextmanager
            def observed(self, write=False):
                assert not write, "Inspection must not write."
                with original(self,write=write) as db:
                    db.execute("PRAGMA query_only=ON")
                    db.set_trace_callback(sql.append)
                    try:
                        yield db
                    finally:
                        db.set_trace_callback(None)
            with patch.object(Agent,"store",observed):
                result = worker.inspect(person_only=person_only)
            policies = [query for query in sql if "agent_goal_loops" in query]
            spend = [query for query in sql if "sum(max(coalesce(r.cost,0),coalesce(r.reserve,0)))" in query]
            self.assertLessEqual(len(spend),1)
            return result, policies

        self.assertEqual(inspect(a)[1],[])
        with a.store(write=True) as db:
            ai.grant(db,a.actor,route=ROUTE,payer="own",calls=64,private=True)
        # Actual independently completed ordinary goals, in one repeated
        # objective, with synthetic local model responses and real receipts.
        provider = self.enterContext(patch.object(agent_models,"complete",return_value=("Ready.",(10,4))))
        goals = []
        for i in range(24):
            goal = a.goal("Check the local build.",text=f"Check observation {i}.")
            self.assertEqual(a.run(goal=goal,route=ROUTE)["state"],"completed")
            goals.append(goal)
        self.assertEqual(provider.call_count,24)
        with a.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_goal_loops'").fetchone())
            schema = db.execute("PRAGMA schema_version").fetchone()[0]
        before, ordinary_probes = inspect(a)
        self.assertEqual([g["id"] for g in before["goals"]],goals)
        self.assertTrue(all(g["state"]=="completed" and "loop" not in g for g in before["goals"]))
        self.assertEqual(before["costs"]["Check the local build."]["attempts"],24)
        with a.store() as db:
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],schema)
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_goal_loops'").fetchone())

        # Genuine ready and terminal local loop authorities. Their exact
        # distinct config, progress and reserved cost remain per-goal.
        loop = dict(route=ROUTE,effort="low",steps=5,budget_micros=0)
        pending = a.goal("Local iteration",text="Check a value.",loop=loop)
        terminal = a.goal("Finished iteration",text="Check another value.",loop=dict(loop,steps=3))
        provider.return_value = ('{"action":"answer","text":"Complete.","next":"keep"}',(30,8))
        self.assertEqual(a.run(goal=terminal,steps=1)["state"],"completed")
        retained = [a.goal("Retained iteration",text=f"Check observation {i}.",loop=loop) for i in range(24)]
        mixed, mixed_probes = inspect(a)
        by_id = {g["id"]:g for g in mixed["goals"]}
        self.assertEqual([by_id[g] for g in goals],before["goals"])
        self.assertEqual(by_id[pending]["state"],"ready")
        self.assertEqual(by_id[terminal]["state"],"completed")
        self.assertEqual(by_id[pending]["loop"],dict(step_limit=5,remaining_steps=5,budget_micros=0,
            reserved_micros=0,next_route=ROUTE,next_effort="low"))
        self.assertEqual(by_id[terminal]["loop"]["remaining_steps"],2)
        self.assertEqual(by_id[terminal]["loop"]["reserved_micros"],0)
        self.assertTrue(all(by_id[key]["loop"]==by_id[pending]["loop"] for key in retained))
        self.assertEqual(inspect(a,person_only=True), (dict(person=mixed["person"]),[]))
        self.assertEqual(inspect(Agent(path))[0],mixed)

        # Transfer preserves original goal/history, not private loop grants.
        # Inspect the real restored image as well as an older no-table image.
        archive = directory/"backup.json"
        a.export(archive)
        restored = Agent.restore(restored_path,archive)
        snapshot, restored_probes = inspect(restored)
        transferred = {g["id"]:g for g in snapshot["goals"]}
        self.assertEqual(transferred[pending]["state"],"held")
        self.assertIn("authorization is unavailable",transferred[pending]["reason"])
        self.assertNotIn("loop",transferred[pending])
        self.assertEqual(transferred[terminal]["state"],"completed")
        self.assertEqual(provider.call_count,25)
        self.assertEqual(len(ordinary_probes),1)
        self.assertEqual(len(mixed_probes),2)
        self.assertEqual(len(restored_probes),2)


class InspectSpend(TestCase):
    def test_grouped_reserved_cost_matches_individual_receipt_sums(self):
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        self.assertEqual(agent_iterative._spent_by_goal(db,"actor",["g1"]),{})
        db.executescript("""CREATE TABLE agent_model_steps(actor,usage_ref,goal,task,root);
            CREATE TABLE agent_model_runs(actor,usage_ref,cost,reserve);
            CREATE INDEX agent_model_chain ON agent_model_steps(actor,goal,root);""")
        rows=[("actor","a","g1",7,2),("actor","b","g1",3,9),("actor","c","g1",None,4),
              ("actor","d","g2",8,None),("actor","e","g2",None,None),
              ("other","f","g1",500,500),("actor","g","unselected",99,100)]
        db.executemany("INSERT INTO agent_model_steps VALUES(?,?,?,NULL,NULL)",
                       ((actor,ref,goal) for actor,ref,goal,_,_ in rows))
        db.executemany("INSERT INTO agent_model_runs VALUES(?,?,?,?)",
                       ((actor,ref,cost,reserve) for actor,ref,_,cost,reserve in rows))
        db.execute("INSERT INTO agent_model_steps VALUES('actor','missing','g3',NULL,NULL)")
        goals=["g1","g2","g3","g4"]
        actual=agent_iterative._spent_by_goal(db,"actor",goals)
        self.assertEqual(actual,{"g1":20,"g2":8})
        self.assertEqual([actual.get(key,0) for key in goals],
                         [agent_iterative._spent(db,"actor",key) for key in goals])
        self.assertEqual(agent_iterative._spent_by_goal(db,"actor",[]),{})


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable local PostgreSQL.")
class PostgresInspectPolicies(InspectPolicies):
    postgres = True
