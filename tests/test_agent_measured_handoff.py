"""A measured local preview is not a one-turn route override."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_decisions, agent_inference as ai, agent_local, agent_models, agent_store, client_expenses
from studio.agent import Agent
from tests import test_agent_inference as fixture


FIRST, SECOND = agent_models.LOCAL
QUESTION, _, BRIEF = fixture.PROMPT.partition("\n")
OBJECTIVE = client_expenses.objective_id(QUESTION)
CHECK = dict(check_id="measured", reviewer="reviewer", expected=fixture.FULL)


class Checks:
    def prepare(self):
        for route in (FIRST, SECOND):
            goal = self.a.goal(QUESTION, text=BRIEF, evaluation=CHECK)
            result = self.a.run(goal=goal, route=route)
            self.assertEqual(result["state"], "completed")
            with self.a.store() as db:
                delivery, = ai.deliveries(db, self.a.actor, goal)
            self.assertEqual(delivery["passed"], route == SECOND)
        self.a.prefer(FIRST, policy="measured")
        with self.a.store() as db:
            self.assertEqual(ai.choose(db,self.a.actor,objective=OBJECTIVE)["route"],SECOND)
        return self.a.goal(QUESTION, text=BRIEF)

    def change_at_handoff(self, goal, change, *, route="", named=False):
        ordinary = agent_local.run
        def during(*args, **kwargs):
            self.assertEqual(kwargs["goal"],goal)
            cold = Agent(self.a.path)
            with cold.store() as db:
                row = db.execute("SELECT state,lease,deadline FROM goals WHERE id=?", (goal,)).fetchone()
                self.assertEqual(tuple(row),("routing",kwargs["preclaim"],0))
                self.assertTrue(row["lease"])
            change(cold)
            return ordinary(*args, **kwargs)
        with patch.object(agent_decisions.agent_local,"run",side_effect=during), \
                patch.object(agent_models,"complete",wraps=agent_models.complete) as model:
            result = Agent(self.a.path).run(decide=True, goal=goal if named else "", route=route)
        return result, model

    def count(self):
        with self.a.store() as db:
            return db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0]

    def _withdrawn(self, *, named):
        goal = self.prepare()
        def withdraw(cold):
            self.assertTrue(cold.withdraw_evaluation(CHECK["check_id"]))
            with cold.store() as db:
                self.assertEqual(ai.choose(db,cold.actor,objective=OBJECTIVE)["route"],FIRST)
        result, call = self.change_at_handoff(goal, withdraw, named=named)
        self.assertEqual((result["state"],result["receipt"]["route"]),("completed",FIRST))
        call.assert_called_once()
        self.assertEqual(call.call_args.args[0], FIRST)
        with patch.object(agent_models,"complete",side_effect=AssertionError("Cold replay")):
            self.assertEqual(Agent(self.a.path).run(goal=goal),result)
        with self.a.store() as db:
            self.assertTrue(all(not row["checked"] for row in ai.measurements(db,self.a.actor,OBJECTIVE)))
        self.assertEqual(self.count(),3)

    def test_withdrawn_check_is_reconsidered_before_reservation(self):
        self._withdrawn(named=False)

    def test_named_goal_without_route_reconsiders_withdrawn_check(self):
        self._withdrawn(named=True)

    def _tightened(self, *, named):
        goal = self.prepare()
        def limit(cold):
            with cold.store(write=True) as db:
                ai.grant(db,cold.actor,route=FIRST,calls=2)
                choice = ai.choose(db,cold.actor,objective=OBJECTIVE,context="private",input_bound=100)
                self.assertFalse(choice["available"])
                self.assertIn("allowance",choice["reason"])
        result, call = self.change_at_handoff(goal,limit,named=named)
        self.assertEqual(result["state"],"held")
        call.assert_not_called()
        self.assertEqual(self.count(),2)
        # The other route is still deliberately available under its own
        # grant. A fresh explicit operator choice is not the old preference.
        self.assertEqual(Agent(self.a.path).run(goal=goal,route=SECOND)["receipt"]["route"],SECOND)
        self.assertEqual(self.count(),3)

    def test_tightened_anchor_allowance_cannot_be_bypassed(self):
        self._tightened(named=False)

    def test_named_goal_without_route_obeys_tightened_anchor(self):
        self._tightened(named=True)

    def test_reserved_named_work_retains_the_original_route_handoff(self):
        goal = self.prepare()
        with self.a.store(write=True) as db:
            agent_store.reserve_goal(db,goal)
        # Reserved work belongs to its own coordinator and did not become
        # eligible for the ordinary queue or the new preference handoff.
        self.assertEqual(Agent(self.a.path).run(decide=True)["state"],"idle")
        handoff=agent_decisions._decide(Agent(self.a.path),goal,"","",None,True,scheduled=True)
        self.assertEqual(handoff.route,SECOND)
        self.assertFalse(handoff.local_preference)
        self.assertTrue(handoff.preclaim)
        self.assertEqual(self.count(),2)

    def test_explicit_override_does_not_become_a_measured_preference(self):
        goal = self.prepare()
        result, call = self.change_at_handoff(
            goal, lambda cold: self.assertTrue(cold.withdraw_evaluation(CHECK["check_id"])), route=SECOND)
        self.assertEqual((result["state"],result["receipt"]["route"]),("completed",SECOND))
        call.assert_called_once()
        self.assertEqual(self.count(),3)

    def test_new_external_preference_does_not_change_the_local_handoff(self):
        goal = self.prepare()
        def remote(cold):
            # A synthetic, granted loopback adapter is never contacted.
            with cold.store(write=True) as db:
                ai.grant(db,cold.actor,route="llama:offline",private=True)
            cold.prefer("llama:offline")
        result, call = self.change_at_handoff(goal,remote)
        self.assertEqual(result["state"],"held")
        call.assert_not_called()
        self.assertEqual(self.count(),2)

    def test_unchanged_measured_choice_recovers_committed_receipt_once(self):
        goal = self.prepare()
        with patch.object(agent_local.Personal,"_save",side_effect=OSError("checkpoint lost")), \
                patch.object(agent_models,"complete",wraps=agent_models.complete) as call:
            with self.assertRaises(OSError):
                Agent(self.a.path).run(decide=True)
        call.assert_called_once()
        self.assertEqual(call.call_args.args[0],SECOND)
        with self.a.store() as db:
            receipt = db.execute("SELECT usage_ref FROM agent_model_runs ORDER BY rowid DESC LIMIT 1").fetchone()[0]
        with patch.object(agent_models,"complete",side_effect=AssertionError("No repeat model call")):
            recovered = Agent(self.a.path).run(decide=True)
            self.assertEqual(recovered["receipt"]["usage_ref"],receipt)
            self.assertEqual(Agent(self.a.path).run(goal=goal),recovered)
        self.assertEqual(self.count(),3)

    def test_abandoned_marker_requires_a_new_named_choice(self):
        goal = self.prepare()
        with patch.object(agent_decisions.agent_local,"run",side_effect=OSError("before claim")):
            with self.assertRaises(OSError):
                Agent(self.a.path).run(decide=True)
        with self.a.store() as db:
            row = db.execute("SELECT state,lease,deadline FROM goals WHERE id=?", (goal,)).fetchone()
            self.assertEqual((row["state"],row["deadline"]),("routing",0))
            self.assertTrue(row["lease"])
        with patch.object(agent_models,"complete",side_effect=AssertionError("No automatic retry")):
            self.assertEqual(Agent(self.a.path).run(decide=True)["state"],"held")
            self.assertEqual(Agent(self.a.path).run(decide=True)["state"],"idle")
        self.assertEqual(self.count(),2)
        self.assertEqual(Agent(self.a.path).run(goal=goal,route=FIRST)["receipt"]["route"],FIRST)
        self.assertEqual(self.count(),3)

    def test_new_named_hold_supersedes_the_measured_marker(self):
        goal = self.prepare()
        ordinary = agent_local.run
        def hold(cold):
            result=ordinary(cold,goal=goal,route="llama:not-granted",effort="",steps=1)
            self.assertEqual(result["state"],"held")
        result, call = self.change_at_handoff(goal,hold)
        self.assertEqual(result["state"],"held")
        call.assert_not_called()
        self.assertEqual(self.count(),2)
        with self.a.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,lease,deadline FROM goals WHERE id=?",(goal,)).fetchone()),
                             ("held","",0))

    def offline(self):
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(target,side_effect=AssertionError("Offline only")))


class Local(Checks,TestCase):
    def setUp(self):
        self.offline()
        self.a=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"agent","Builder")


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Set a disposable loopback PostgreSQL URL")
class Postgres(Checks,TestCase):
    def setUp(self):
        from studio.agent_postgres import Postgres
        from tests.pg_fixture import pg_pool
        pool=self.enterContext(pg_pool())
        self.offline()
        self.a=Agent.create(Postgres(pool,"builder",os.urandom(32)),"Builder")
