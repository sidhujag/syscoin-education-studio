"""Category-only owner inspection retains complete invoice attribution."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, cloud_inspection, org_expenses as expenses, org_outcome_costs as costs
from tests.peer_workspace import peer_workspace
from tests.native_signed_checks import schema as native_schema


class CategoryProjection(TestCase):
    def exercise(self, postgres):
        with peer_workspace(postgres=postgres) as w:
            actor, other = w.members
            objective = expenses.objective_id(w.goal)

            def equal_views():
                with w.db() as db:
                    self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                    schema = native_schema(db)
                    objectives=[]
                    expected=costs.snapshot(db,w.now,members=True,objectives=objectives)
                    original=costs.snapshot
                    def aggregate(*args,**kw):
                        return original(*args,**dict(kw,objectives=[]))
                    with patch.object(costs,"snapshot",side_effect=aggregate):
                        profile=cloud_inspection.view(db,w.service.swarm,actor,w.now)
                    with patch.object(expenses,"Ledger",side_effect=AssertionError("No objective accumulator needed")):
                        self.assertEqual(costs.snapshot(db,w.now,members=True),expected)
                        self.assertEqual(cloud_inspection.view(db,w.service.swarm,actor,w.now),profile)
                    self.assertEqual(native_schema(db),schema)
                    return expected[1], objectives

            self.assertEqual(equal_views(),({},[]))
            with w.db(write=True) as db:
                for i in range(128):
                    charge=i//2
                    expenses.record(db,w.now,objective=objective,
                        kind="ordinary" if i%2==0 else "helper",
                        usage_ref=f"fixture-use:{i}",charge_ref=f"fixture-charge:{charge}",
                        actor=w.members[i%2] if charge%3==0 else actor,
                        cost_micros=charge%11 if charge%7 else None,
                        state="failed" if i%5==0 else "completed",inputs=10,outputs=3)
                expenses.outcome(db,w.now,objective=objective,evidence_ref="fixture-outcome")
            before, goals=equal_views()
            self.assertEqual(goals[0]["outcomes"],1)
            self.assertTrue(before["ordinary"]["shared_invoices"])
            self.assertTrue(before["ordinary"]["unknown"])
            with w.db(write=True) as db:
                expenses.settle(db,w.now,"fixture-charge:0",23)
                expenses.outcome(db,w.now,objective=objective,evidence_ref="fixture-outcome",withdrawn=True)
            after, goals=equal_views()
            self.assertEqual(goals[0]["outcomes"],0)
            self.assertEqual(after["ordinary"]["unknown"],before["ordinary"]["unknown"]-1)
            self.assertEqual(after["ordinary"]["reported_micros"],before["ordinary"]["reported_micros"]+23)
            self.assertEqual(agent_arrival.call(w.reopen(1),"leave",{},w.transport)["state"],"left")
            historical, current_goals=equal_views()
            self.assertEqual((historical,current_goals),(after,goals))
            self.assertIn(other,[m["member"] for m in historical["helper"]["members"]])
            w.service.swarm.org_api_request.assert_not_called()

    def test_category_only_projection_retains_global_charge_ownership(self):
        self.exercise(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Requires disposable PostgreSQL.")
    def test_category_only_projection_retains_global_charge_ownership_postgres(self):
        self.exercise(True)
