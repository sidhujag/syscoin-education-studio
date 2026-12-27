"""Offline outcome pricing against the same decisions the owner and members use."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_learning, org_grants, org_outcome_costs as costs
from studio import org_cost_sources, org_expenses, org_store as store
from tests import test_cloud_learning as desk, test_org_grants as permissions, test_org_learning as studies
from tests import historical_session_fixture as historical_sessions, historical_workspace_fixture as scripted
from tests.native_pg_fixture import reopen_workspace


class OutcomeCosts(TestCase):
    def fixture(self,kind):
        case=kind()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case


    def test_cold_owner_read_is_empty_then_one_price_per_report_even_after_retry(self):
        case=self.fixture(desk.Fixture)
        self.assertEqual(case.read()["costs"],{})
        self.assertEqual(case.read()["progress"],{})
        data=case.study()
        data["source_ref"]="private-control-918"
        for board in (case.post(data),case.post(data),case.read()):
            self.assertEqual(board["progress"],{"studies":{"running":1}})
            summary=board["costs"]["studies"]
            self.assertEqual((summary["attempts"],summary["reported_micros"]),(1,1_200_000))
            self.assertEqual(summary["members"][0]["member"],"rpc")
            self.assertNotIn(data["source_ref"],json.dumps(board))
            self.assertIsNone(summary["per_outcome_micros"])
            self.assertIsNone(board["studies"][0]["baseline_cost_per_success_micros"])


    def test_control_price_once_useful_negative_and_stopped_incomplete_attempt(self):
        case=self.fixture(studies.Learning)
        trial=case.verify(case.due(sample=dict(numerator=2,cost_micros=89)))
        case.call(trial,"decide",decision="reject",reason="The observed rate fell.",
                  lesson="Do not hide the network step.")
        stopped=case.call(case.propose(subject="A separate cohort"),"start")
        stopped=case.observe(stopped,cost_micros=3)
        case.call(stopped,"stop_study","owner",reason="The test device is unavailable.")
        case.due(source="simulation")
        counts,view=costs.snapshot(case.db,case.now)
        row=view["studies"]
        self.assertEqual(counts["simulations"],1)
        self.assertEqual((row["attempts"],row["outcomes"],row["negative"],row["failed"]),(3,1,1,1))
        self.assertEqual((row["reported_micros"],row["per_outcome_micros"]),(1_000_092,1_000_092))
        self.assertIsNone(row["per_adoption_micros"])


    def test_adopted_study_and_partial_unknown_expenses(self):
        case=self.fixture(studies.Learning)
        kept=case.call(case.verify(case.due()),"decide",**studies.LEARN)
        self.assertEqual(cloud_learning._study(kept)["baseline_cost_per_success_micros"],250_000)
        row=costs.snapshot(case.db,case.now)[1]["studies"]
        self.assertEqual((row["adopted"],row["negative"],row["per_adoption_micros"]),(1,0,2_200_000))
        trial=case.call(case.propose(subject="A fresh test"),"start")
        sample=case.observe(trial,cost_micros=7)
        case.observe(sample,cost_micros=None,source_ref="Unpriced week")
        row=costs.snapshot(case.db,trial["end"])[1]["studies"]
        self.assertEqual((row["unknown"],row["reported_micros"]),(1,2_200_007))
        self.assertIsNone(row["per_adoption_micros"])
        self.assertIsNone(row["per_outcome_micros"])








    def test_expense_reconciliation_actor_and_zero_or_unknown_prices(self):
        case=self.fixture(permissions.StandingPermissions)
        now=permissions.NOW
        with case.write() as db:
            def view():
                return costs.snapshot(db,now+3,members=True)[1]["draft_pr"]
            permissions.issue(db)
            good=permissions.reserve(db,"a",max_micros=20)
            bad=permissions.reserve(db,"b",actor="auxpow",max_micros=30)
            other=permissions.reserve(db,"c",max_micros=30)
            self.assertTrue(org_grants.finish(db,now,good,"succeeded",spent_micros=0,receipt="private-a"))
            self.assertTrue(org_grants.finish(db,now,bad,"failed",spent_micros=13))
            self.assertTrue(org_grants.finish(db,now,other,"unknown",spent_micros=4))
            self.assertIsNone(permissions.reserve(db,"c",max_micros=30))
            data=view()
            self.assertEqual((data["attempts"],data["unknown"],data["reported_micros"],data["held_micros"]),
                             (3,1,17,26))
            self.assertNotIn("private-a",json.dumps(data))
            self.assertIsNone(data["per_outcome_micros"])
            self.assertTrue(org_grants.finish(db,now+1,other,"succeeded",spent_micros=2,receipt="private-c"))
            self.assertFalse(org_grants.finish(db,now+2,other,"succeeded",spent_micros=21,receipt="repeat"))
            data=view()
            self.assertEqual((data["outcomes"],data["reported_micros"],data["per_outcome_micros"]),(2,17,9))
            self.assertEqual([(x["member"],x["reported_micros"]) for x in data["members"]],
                             [("auxpow",13),("rpc",4)])
            late=permissions.reserve(db,"d",max_micros=20)
            self.assertTrue(org_grants.finish(db,now,late,"failed"))
            self.assertIsNone(view()["per_outcome_micros"])
            self.assertTrue(org_grants.finish(db,now+1,late,"failed",spent_micros=5))
            self.assertEqual(view()["per_outcome_micros"],11)


    def test_large_totals_reach_browser_losslessly_and_partial_money_is_not_free(self):
        case=self.fixture(permissions.StandingPermissions)
        now=permissions.NOW
        with case.write() as db:
            for target,amount in ((permissions.REPO,2**53-1),("example/tools",2)):
                permissions.issue(db,target=target,limit_micros=amount,max_micros=amount)
                claim=org_grants.claim(db,now,"rpc","draft_pr",target,"proposal",
                                       max_micros=amount,evidence="private")
                self.assertTrue(org_grants.finish(db,now,claim,"succeeded",spent_micros=amount,receipt="accepted"))
            cost=costs.snapshot(db,now)[1]["draft_pr"]
            self.assertEqual(cost["reported_micros"],"9007199254740993")
            self.assertEqual(cost["per_outcome_micros"],4503599627370497)

    def test_unpinned_historical_session_cannot_become_current_cost_identity(self):
        case=self.fixture(scripted.History)
        now=scripted.NOW
        with store.database(case.path,write=True) as db:
            job,_=historical_sessions.seed_completed(db,now,"rpc","An exact retained observation.")
            ref=f"session:{job}"
            db.execute("UPDATE org_sessions SET started=%s,spent=7,peak_cents=7,state='completed' WHERE id=%s",(now,job))
            org_expenses.bind(db,now,ref,"session","rpc")
            self.assertEqual(org_cost_sources.cumulative(db,ref),(70_000,False))
            # Explicit synthetic prior record with no original accounting pin.
            db.execute("DELETE FROM org_cost_usage WHERE usage_ref=%s",(ref,))
        case.path=reopen_workspace(self,case.path)
        revision=case.path.revision()
        with store.database(case.path) as db:
            self.assertNotIn(ref,org_expenses.identities(db))
            self.assertEqual(org_cost_sources.cumulative(db,ref),(None,True))
            self.assertNotIn(ref,str(cloud_learning.view(db,now)["unpriced"]))
            self.assertNotIn("tasks",costs.snapshot(db,now)[1])
        self.assertEqual(case.path.revision(),revision)
