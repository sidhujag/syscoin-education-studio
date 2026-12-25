"""One exact lifetime cost projection per ordinary displayed objective."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import client_expenses as expenses
from studio.agent import Agent


NOW = 1_800_000_000
REPEATED = "Which package failed?"
COMPOSED = "Review Café."
DECOMPOSED = "Review Cafe\u0301."


class InspectCosts:
    def test_repeated_goal_labels_reuse_exact_lifetime_cost(self):
        a = self.agent
        labels = [REPEATED, COMPOSED, REPEATED, DECOMPOSED] + [REPEATED]*12
        for i,label in enumerate(labels):
            goal=a.goal(label,text=f"Package amber-{i} failed.",local_only=True)
            self.assertEqual(a.run(goal=goal,route="local:extractive",steps=3)["state"],"completed")
        objective=expenses.objective_id(REPEATED)
        self.assertEqual(expenses.objective_id(COMPOSED),expenses.objective_id(DECOMPOSED))
        with a.store(write=True) as db:
            for n,amount in ((1,7),(2,7)):
                expenses.record(db,NOW,objective=objective,kind="helper",actor=a.actor,
                                usage_ref=f"fixture:shared:{n}",charge_ref="fixture:shared",
                                cost_micros=amount,state="completed",inputs=2,outputs=1)
            expenses.record(db,NOW,objective=objective,kind="ordinary",actor=a.actor,
                            usage_ref="fixture:failed",cost_micros=3,state="failed")
            expenses.record(db,NOW,objective=objective,kind="ordinary",actor=a.actor,
                            usage_ref="fixture:unknown",state="unknown")
            expenses.outcome(db,NOW,objective=objective,evidence_ref="fixture:verified")
            # A contradictory replay must not change the existing ledger.
            with self.assertRaises(ValueError):
                expenses.record(db,NOW,objective=objective,kind="helper",actor=a.actor,
                                usage_ref="fixture:shared:3",charge_ref="fixture:shared",cost_micros=8)
            self.assertFalse(db.execute("SELECT 1 FROM org_cost_usage WHERE usage_ref='fixture:shared:3'").fetchone())
        expected_labels=list(dict.fromkeys(labels))
        with a.store() as db:
            ledger=expenses.Ledger(db)
            expected={label:ledger.result(expenses.objective_id(label)) for label in expected_labels}
        original=expenses.Ledger.result
        with patch.object(expenses.Ledger,"result",autospec=True,side_effect=original) as summarize:
            snapshot=Agent(a.path).inspect()
            self.assertEqual(list(snapshot["costs"]),expected_labels)
            self.assertEqual(snapshot["costs"],expected)
            self.assertEqual([c.args[1] for c in summarize.call_args_list],
                             [expenses.objective_id(label) for label in expected_labels])
        self.assertEqual([g["objective"] for g in snapshot["goals"]],labels)
        row=snapshot["costs"][REPEATED]
        self.assertEqual((row["reported_micros"],row["unknown"],row["failed"],row["pending"]),(10,1,1,1))
        self.assertIsNone(row["per_outcome_micros"])
        self.assertEqual(snapshot["costs"][COMPOSED],snapshot["costs"][DECOMPOSED])
        # A new read sees the original late settlement; no cross-read cache.
        with a.store(write=True) as db:
            expenses.settle(db,NOW+1,"fixture:unknown",11)
            expenses.record(db,NOW+1,objective=objective,kind="ordinary",actor=a.actor,
                            usage_ref="fixture:unknown",state="completed")
        row=Agent(a.path).inspect()["costs"][REPEATED]
        self.assertEqual((row["reported_micros"],row["unknown"],row["failed"],row["pending"]),(21,0,1,0))
        self.assertEqual(row["per_outcome_micros"],21)

    def test_history_reuses_existing_objective_accumulators(self):
        a = self.agent
        labels = (REPEATED, COMPOSED)
        for label in labels:
            goal = a.goal(label, text="Package amber completed.", local_only=True)
            self.assertEqual(a.run(goal=goal, route="local:extractive", steps=3)["state"], "completed")
        before = a.inspect()["costs"]
        keys = [expenses.objective_id(label) for label in labels]
        with a.store(write=True) as db:
            for i in range(1200):
                key = keys[i % 2]
                state = ("completed", "failed", "unknown")[i % 3]
                expenses.record(db, NOW+i, objective=key, actor=a.actor, kind="ordinary",
                                usage_ref=f"fixture:history:{i}", state=state,
                                cost_micros=7 if state == "failed" else 0 if state == "completed" else None,
                                inputs=2 if state != "unknown" else None, outputs=1 if state != "unknown" else None)
        # Every real objective now has many attempts but still needs just one
        # accumulator. Keep the exact summary and its insertion order.
        expected = Agent(a.path).inspect()
        self.assertEqual(list(expected["costs"]), list(labels))
        for label in labels:
            row, prior = expected["costs"][label], before[label]
            for field, delta in (("attempts",600),("failed",200),("pending",200),("unknown",200),
                                 ("inputs",800),("outputs",400),("missing_usage",200),("charges",600)):
                self.assertEqual(row[field], prior[field]+delta, field)
            self.assertEqual(row["reported_micros"], (prior["reported_micros"] or 0)+1400)
            self.assertIsNone(row["per_outcome_micros"])
        allocations = []
        def constructed(*args, **kwargs):
            if "objective" in kwargs:
                allocations.append(kwargs["objective"])
            return dict(*args, **kwargs)
        with patch.object(expenses, "dict", new=constructed, create=True):
            current = Agent(a.path).inspect()
        self.assertEqual(json.dumps(current, ensure_ascii=False), json.dumps(expected, ensure_ascii=False))
        self.assertCountEqual(allocations, keys)


class SQLiteInspectCosts(InspectCosts,TestCase):
    def setUp(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        self.agent=Agent.create(root/"worker","Cost review")


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use a disposable PostgreSQL server")
class PostgresInspectCosts(InspectCosts,TestCase):
    def setUp(self):
        from studio.agent_postgres import Postgres
        from tests.pg_fixture import pg_pool
        pool=self.enterContext(pg_pool())
        self.agent=Agent.create(Postgres(pool,"worker",os.urandom(32)),"Cost review")
