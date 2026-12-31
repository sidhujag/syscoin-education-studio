"""Delayed and repeated receipts through the worker, owner desk and cold reads."""
from unittest import TestCase

from studio import cloud_learning, org_learning, org_expenses, org_grants
from studio import org_outcome_costs, org_store as store, org_cost_sources
from tests import test_org_learning as studies, test_org_grants as grants
from tests.native_pg_fixture import reopen_workspace

NOW=studies.NOW


class Reconciliation(TestCase):
    def fixture(self, kind):
        case=kind()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_partially_allocated_native_study_and_remainder_survive_restart(self):
        for share in (450_000,625_000):
            with self.subTest(share=share):
                case=self.fixture(studies.Learning)
                running=case.call(case.propose(),"start")
                from studio import org_expenses
                original=org_expenses.current(case.db)
                case.finish_write()
                payload=dict(studies.SAMPLE,action="observe",id=running["id"],revision=running["revision"],
                    request_id="once",expense_ref="Monthly invoice",cost_micros=1_250_000,allocation_micros=share)
                for step in (1,2):
                    case.path=reopen_workspace(self,case.path)
                    with store.database(case.path,write=True) as db:
                        cloud_learning.decide(db,NOW+step,payload)
                with store.database(case.path) as db:
                    owner=cloud_learning.view(db,NOW+3)
                    self.assertEqual(owner["objectives"],org_outcome_costs.oversight(db,NOW+3)["objectives"])
                    self.assertEqual(len(owner["objectives"]),2)
                    rows={row["objective"]:row for row in owner["objectives"]}
                    self.assertEqual(set(rows),{original,org_expenses.UNATTRIBUTED})
                    for key,amount in ((original,share),(org_expenses.UNATTRIBUTED,1_250_000-share)):
                        row=rows[key]
                        self.assertEqual((row["charges"],row["reported_micros"],row["unknown"],row["current"]),
                                         (1,amount,0,key==original))
                    self.assertEqual(sum(row["reported_micros"] for row in rows.values()),1_250_000)
                    category=owner["costs"]["studies"]
                    self.assertEqual((category["charges"],category["reported_micros"],
                                      category["unallocated_micros"],category["unknown"]),
                                     (1,1_250_000,1_250_000-share,0))
                    self.assertEqual(owner["studies"][0]["spend_micros"],share)

    def test_linked_operation_settlement_is_current_and_an_adopted_study_is_not_repriced(self):
        # Current signed provider claims can accumulate a partial charge while
        # unknown, but a study may link only the actual confirmed final amount.
        case=self.fixture(studies.Learning)
        grants.issue(case.db)
        claim=grants.reserve(case.db,max_micros=50)
        ref=f"operation:{claim}"
        design=studies.with_control(case.db,case.now,dict(studies.DESIGN,budget_micros=80_000))
        running=case.call(case.propose(**design),"start")
        self.assertTrue(org_grants.finish(case.db,NOW,claim,"unknown",spent_micros=7))
        self.assertEqual(org_cost_sources.cumulative(case.db,ref),(7,True))
        with self.assertRaises(store.Conflict):
            case.observe(running,cost_micros=7,expense_ref="usage:"+ref)
        self.assertEqual(case.db.execute("SELECT count(*) FROM org_study_samples WHERE study=%s",
            (running["id"],)).fetchone()[0],0)
        self.assertTrue(org_grants.finish(case.db,NOW+1,claim,"failed",spent_micros=12))
        self.assertEqual(org_cost_sources.cumulative(case.db,ref),(12,False))
        case.observe(running,cost_micros=12,expense_ref="usage:"+ref)
        case.now=running["end"]
        due=case.read(running)
        kept=case.call(case.verify(due),"decide",**studies.LEARN)
        self.assertEqual((kept["status"],kept["spend_micros"],kept["verified"]),("kept",12,True))
        case.finish_write()
        cold=reopen_workspace(self,case.path)
        with store.database(cold,write=True) as db:
            self.assertFalse(org_grants.finish(db,case.now+1,claim,"failed",spent_micros=20))
            self.assertFalse(org_grants.finish(db,case.now+2,claim,"succeeded",spent_micros=12))
        with store.database(cold) as db:
            current=org_learning.get(db,case.now,kept["id"])
            self.assertEqual(current,kept)
            self.assertEqual(org_cost_sources.cumulative(db,ref),(12,False))
            owner=cloud_learning.view(db,case.now)
            self.assertEqual(owner["objectives"],org_outcome_costs.oversight(db,case.now)["objectives"])
            self.assertEqual(owner["costs"]["studies"]["linked_charges"],1)
            objective,=owner["objectives"]
            self.assertEqual((objective["reported_micros"],objective["charges"],objective["unknown"]),
                             (1_000_012,2,0))
            self.assertEqual(db.execute("SELECT sum(cost_micros) FROM org_study_samples WHERE study=%s",
                (kept["id"],)).fetchone()[0],12)


    def test_read_snapshot_batches_current_linked_operation_prices(self):
        from studio import org_study_expenses
        from tests.native_pg_metrics import trace_statements

        case=self.fixture(studies.Learning)
        grants.issue(case.db,day_limit=128,limit_micros=10000,max_micros=50)
        running=case.call(case.propose(),"start")
        refs=[]
        for i in range(24):
            claim=grants.reserve(case.db,key=f"linked-{i}",max_micros=20)
            self.assertIsNotNone(claim)
            self.assertTrue(org_grants.finish(case.db,NOW,claim,"failed",spent_micros=i%4))
            ref=f"operation:{claim}"
            refs.append(ref)
            running=case.observe(running,source_ref=f"Linked report {i}",expense_ref="usage:"+ref,cost_micros=i%4)
        running=case.observe(running,source_ref="External report",expense_ref="Fictional separate invoice",
                             cost_micros=9)
        study=running["id"]

        def check():
            # The existing writer projection reads each current cumulative
            # receipt independently. Keep its complete state as the oracle.
            self.assertFalse(case.db.repeatable_snapshot)
            projections=(org_study_expenses.rollup,lambda db:org_study_expenses.adjustment(db,study),
                         lambda db:org_learning.get(db,NOW,study),lambda db:cloud_learning.view(db,NOW))
            expected=[fn(case.db) for fn in projections]
            case.finish_write()
            with store.database(case.path) as db:
                self.assertTrue(db.repeatable_snapshot)
                for fn,value,limit in zip(projections,expected,(1,1,1,3)):
                    with trace_statements() as sql:
                        actual=fn(db)
                    self.assertEqual(actual,value)
                    self.assertLessEqual(sum("FROM org_grant_claims g" in q for q in sql),limit)
                # Missing original native pins remain unresolved, including
                # an exact zero receipt; invalid operation names are not receipts.
                keys=refs+["operation:01","operation:0","operation:9223372036854775808","operation:missing","bill:fixture"]
                extra=[f"operation:{n}" for n in range(200000,200520)]
                direct={key:value for key in keys if (value:=org_cost_sources.cumulative(db,key)) is not None}
                with trace_statements() as sql:
                    batched=org_cost_sources.cumulatives(db,keys+extra+refs)
                self.assertEqual(batched,{**direct,**dict.fromkeys(extra,(None,True))})
                self.assertLessEqual(sum("FROM org_grant_claims g" in q for q in sql),3)
        check()
        case.start_write()
        case.db.execute("DELETE FROM org_cost_usage WHERE usage_ref=%s",(refs[0],))
        self.assertEqual(org_cost_sources.cumulative(case.db,refs[0]),(None,True))
        self.assertTrue(org_study_expenses.adjustment(case.db,study)[1])
        check()
