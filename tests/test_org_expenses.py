"""Offline, disposable stores. No network or provider credentials are used."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_learning, cloud_usage, cloud_voice, client_expenses, org_expenses as costs
from studio import org_grants, org_knowledge, org_learning, org_outcome_costs as board
from studio import org_sessions, org_skills, org_store as store
from tests import test_cloud_learning as desk
from tests import test_org_grants as grants, test_org_learning as studies
from tests.native_pg_fixture import reopen_workspace

NOW=studies.NOW


class Portable(TestCase):
    def setUp(self):
        self.db=self.enterContext(closing(sqlite3.connect(":memory:")))
        self.goal=client_expenses.objective_id("Build a sample")
        self.args=dict(objective=self.goal,kind="helper",actor="research",usage_ref="personal:1",
                       charge_ref="provider:one")

    def test_duplicate_charge_distinct_usage_retries_and_retired_evidence(self):
        db=self.db
        self.assertEqual(client_expenses.Ledger(db).rows,{})
        client_expenses.record(db,NOW,**self.args,state="pending")
        client_expenses.record(db,NOW+1,**self.args,state="failed",inputs=3,outputs=1)
        retry=dict(self.args,usage_ref="personal:2")
        client_expenses.record(db,NOW+2,**retry,inputs=5,outputs=2)
        client_expenses.record(db,NOW+3,**retry,inputs=5,outputs=2)
        for _ in range(2):
            client_expenses.outcome(db,NOW+4,objective=self.goal,evidence_ref="independent:9")
        row=client_expenses.summary(db,self.goal)
        self.assertEqual((row["attempts"],row["failed"],row["pending"],row["charges"],row["unknown"]),(2,1,0,1,1))
        self.assertEqual((row["inputs"],row["outputs"],row["outcomes"]),(8,3,1))
        self.assertIsNone(row["reported_micros"])
        self.assertIsNone(row["per_outcome_micros"])
        self.assertTrue(client_expenses.settle(db,NOW+5,"provider:one",115))
        self.assertFalse(client_expenses.settle(db,NOW+6,"provider:one",115))
        self.assertEqual(client_expenses.summary(db,self.goal)["per_outcome_micros"],115)
        client_expenses.outcome(db,NOW+7,objective=self.goal,evidence_ref="independent:9",withdrawn=True)
        client_expenses.outcome(db,NOW+8,objective=self.goal,evidence_ref="independent:9")
        item=client_expenses.summary(db,self.goal)
        self.assertEqual((item["reported_micros"],item["outcomes"]),(115,0))
        self.assertIsNone(item["per_outcome_micros"])

    def test_replay_cannot_change_usage_or_move_a_charge_to_another_goal(self):
        db=self.db
        client_expenses.record(db,NOW,**self.args,inputs=41,cost_micros=120)
        for changes in (dict(actor="another"),dict(kind="ordinary"),dict(inputs=46),dict(charge_ref="new"),
                        dict(state="failed"),dict(usage_ref="personal:2",objective="second"),
                        dict(usage_ref="personal:3",cost_micros=121),dict(cost_micros=False),
                        dict(usage_ref="turn:10"),dict(charge_ref="voice:1"),
                        dict(cost_micros=-1),dict(cost_micros=2**53)):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                client_expenses.record(db,NOW+1,**dict(self.args,**changes))
        self.assertEqual(client_expenses.summary(db,self.goal)["attempts"],1)
        with self.assertRaises(ValueError):
            client_expenses.settle(db,NOW+1,"absent",1)

    def test_goal_whitespace_and_non_usd_observation(self):
        self.assertEqual(self.goal,client_expenses.objective_id("  Build a  sample  "))
        self.assertNotEqual(self.goal,client_expenses.objective_id("Build a second sample"))
        client_expenses.record(self.db,NOW,**self.args,state="unknown")
        client_expenses.record(self.db,NOW+1,**self.args,state="completed",cost_micros=0)
        row=client_expenses.summary(self.db,self.goal)
        self.assertEqual((row["reported_micros"],row["unknown"],row["pending"]),(0,0,0))


class HistoricalExpenses(TestCase):
    def fixture(self,kind):
        f=kind()
        self.addCleanup(f.doCleanups)
        f.setUp()
        return f


    def check_views(self,db,now):
        owner=cloud_learning.view(db,now)["objectives"]
        aster=board.oversight(db,now)["objectives"]
        self.assertEqual(owner,aster)
        self.assertEqual(owner,costs.totals(db,now))
        return owner


    def test_same_invoice_two_metrics_unchanged_diagnostic(self):
        f=self.fixture(studies.Learning)
        for i,metric in enumerate(("onboarding_completion","return_7d")):
            trial=f.call(f.propose(metric=metric),"start")
            payload=dict(action="observe",request_id=f"unique-action-{i}",id=trial["id"],
                revision=trial["revision"],numerator=6-i,denominator=10,source_ref="same-batch-invoice-783",
                cost_micros=1_250_000)
            saved=cloud_learning.decide(f.db,NOW,payload)
            self.assertEqual(saved,cloud_learning.decide(f.db,NOW,payload))
        self.assertEqual(tuple(f.db.execute("SELECT count(DISTINCT ref),count(*) FROM org_study_samples").fetchone()),(1,2))
        summary,categories=board.snapshot(f.db,NOW,members=True)
        self.assertEqual(summary["spend_micros"],1_250_000)
        row=categories["studies"]
        self.assertEqual((row["charges"],row["shared_invoices"],row["attempts"]),(1,1,2))
        self.assertEqual(row["reported_micros"],1_250_000)
        self.assertEqual(row["members"][0]["reported_micros"],1_250_000)
        objective,=self.check_views(f.db,NOW)
        self.assertEqual((objective["charges"],objective["reported_micros"]),(1,1_250_000))
        self.assertNotIn("invoice-783",json.dumps(cloud_learning.view(f.db,NOW)))


    def test_explicit_split_separate_observations_across_members_and_restart(self):
        f=self.fixture(desk.Fixture)
        first=f.study()
        f.post(dict(first,expense_ref="Invoice-42",allocation_micros=450_001))
        split=f.read()["costs"]["studies"]
        self.assertEqual((split["reported_micros"],split["unallocated_micros"]),(1_200_000,749_999))
        f.path=f.swarm.db_path=reopen_workspace(self,f.path)
        with f.write() as db:
            proposal=org_learning.act(db,NOW,"auxpow",dict(studies.DESIGN,metric="return_7d",action="propose"))
            trial=org_learning.act(db,NOW,"auxpow",dict(action="start",id=proposal["id"],revision=1))
        second=dict(first,id=trial["id"],request_id="repeat-with-different-subject",source_ref="other-report",
                    expense_ref="invoice-42",allocation_micros=749_999)
        for changes in (dict(allocation_micros=750_000),dict(allocation_micros=None),dict(cost_micros=1_300_000),
                        dict(allocation_micros=True),dict(allocation_micros=-1)):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                f.post(dict(second,**changes))
        self.assertEqual(f.post(second),f.post(second))
        after=f.read()
        self.assertEqual(sorted(s["spend_micros"] for s in after["studies"]),[450_001,749_999])
        self.assertEqual(after["objectives"][0]["reported_micros"],1_200_000)
        row=after["costs"]["studies"]
        self.assertEqual(row["charges"],1)
        self.assertNotIn("unallocated_micros",row)
        self.assertEqual({r["member"]:r["reported_micros"] for r in row["members"]},
                         {"rpc":450_001,"auxpow":749_999})


    def test_same_report_independent_invoices_and_same_invoice_another_sample(self):
        f=self.fixture(studies.Learning)
        study=f.call(f.propose(),"start")
        study=f.observe(study,expense_ref="bill-one")
        study=f.observe(study,expense_ref="bill-one",source_ref="second-week")
        self.assertEqual((study["observed"]["denominator"],study["spend_micros"]),(20,1_200_000))
        other=f.call(f.propose(metric="return_7d"),"start")
        f.observe(other,expense_ref="bill-two")
        row=board.snapshot(f.db,NOW)[1]["studies"]
        self.assertEqual((row["charges"],row["reported_micros"]),(2,2_400_000))


    def test_many_retained_samples_fold_into_exact_bill_allocations(self):
        from studio import org_study_expenses
        f=self.fixture(studies.Learning)
        split=f.call(f.propose(),"start")
        for i in range(40):
            split=f.observe(split,expense_ref="shared-split",source_ref=f"Split sample {i}",
                            cost_micros=1_200_000,allocation_micros=1000)
        other=f.call(f.propose(metric="return_7d"),"start")
        for i in range(8):
            other=f.observe(other,expense_ref="unpriced-shared",source_ref=f"Unpriced sample {i}",cost_micros=None)
        initial=org_study_expenses.rollup(f.db)
        self.assertCountEqual([(price,shares,unknown) for _,price,shares,unknown in initial],[
            (1_200_000,{split["id"]:40_000},False),(None,{other["id"]:None},True)])
        self.assertEqual(org_study_expenses.exposure(initial),({split["id"],other["id"]},{other["id"]}))
        cloud_learning.decide(f.db,NOW,dict(action="study_price",request_id="fold-price",id=other["id"],
                                  source_ref="Unpriced sample 0",cost_micros=0))
        current=org_study_expenses.rollup(f.db)
        self.assertCountEqual([(price,shares,unknown) for _,price,shares,unknown in current],[
            (1_200_000,{split["id"]:40_000},False),(0,{other["id"]:None},False)])
        self.assertEqual(org_study_expenses.exposure(current),({split["id"],other["id"]},set()))
        self.assertEqual(self.check_views(f.db,NOW),costs.totals(f.db,NOW))

    def test_cold_native_read_keeps_pinned_observations_unchanged(self):
        f=self.fixture(studies.Learning)
        for metric in ("onboarding_completion","return_7d"):
            f.observe(f.call(f.propose(metric=metric),"start"))
        records=list(map(tuple,f.db.execute("SELECT * FROM org_study_samples ORDER BY study,ref")))
        original=self.check_views(f.db,NOW)
        f.finish_write()
        for _ in range(2):
            f.path=reopen_workspace(self,f.path)
            with store.database(f.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                self.assertEqual(list(map(tuple,db.execute("SELECT * FROM org_study_samples ORDER BY study,ref"))),records)
                self.assertEqual(self.check_views(db,NOW),original)


    def test_delayed_grant_receipts_keep_each_original_objective_after_restart(self):
        f=self.fixture(grants.StandingPermissions)
        with f.write() as db:
            original=costs.current(db)
            grants.issue(db)
            first=grants.reserve(db,"try-a",max_micros=40)
            org_grants.finish(db,NOW,first,"unknown",spent_micros=10)
            db.execute("UPDATE org_control SET goal='A new priority'")
            latest=costs.current(db)
            second=grants.reserve(db,"try-b",max_micros=40)
            self.assertTrue(org_grants.finish(db,NOW,second,"succeeded",spent_micros=12,receipt="accepted"))
        f.path=reopen_workspace(self,f.path)
        with f.write() as db:
            self.assertTrue(org_grants.finish(db,NOW+2,first,"failed",spent_micros=20))
            self.assertFalse(org_grants.finish(db,NOW+3,first,"failed",spent_micros=22))
            rows={r["objective"]:r for r in self.check_views(db,NOW+3)}
            self.assertEqual(set(rows),{original,latest})
            self.assertEqual((rows[original]["reported_micros"],rows[original]["failed"],rows[original]["charges"]),(20,1,1))
            self.assertEqual((rows[latest]["reported_micros"],rows[latest]["charges"]),(12,1))


    def test_actual_operation_attached_to_two_studies_is_one_charge(self):
        f=self.fixture(studies.Learning)
        grants.issue(f.db)
        claim=grants.reserve(f.db,max_micros=50)
        request=dict(cost_micros=43,expense_ref=f"usage:operation:{claim}")
        a=f.call(f.propose(),"start")
        b=f.call(f.propose(metric="return_7d"),"start")
        with self.assertRaises(store.Conflict):
            f.observe(a,**request)
        org_grants.finish(f.db,NOW,claim,"failed",spent_micros=43)
        for changes in (dict(cost_micros=None),dict(cost_micros=44),dict(expense_ref="usage:operation:99")):
            with self.subTest(changes=changes),self.assertRaises(store.Conflict):
                f.observe(a,**dict(request,**changes))
        f.observe(a,**request,allocation_micros=20)
        f.observe(b,**request,allocation_micros=23)
        categories=board.snapshot(f.db,NOW)[1]
        self.assertEqual(categories["studies"]["linked_charges"],1)
        self.assertEqual(categories["studies"]["reported_micros"],43)
        self.assertEqual(categories["draft_pr"]["reported_micros"],43)
        objective,=self.check_views(f.db,NOW)
        self.assertEqual((objective["attempts"],objective["charges"],objective["reported_micros"]),(3,1,43))
        with self.assertRaises(ValueError):
            costs.settle(f.db,NOW,f"operation:{claim}",43)


    def test_unknown_invoice_does_not_become_free_or_two_synthetic_bills(self):
        f=self.fixture(studies.Learning)
        for metric in ("onboarding_completion","return_7d"):
            f.observe(f.call(f.propose(metric=metric),"start"),cost_micros=None,expense_ref="same-bill")
        row,=self.check_views(f.db,NOW)
        self.assertEqual((row["attempts"],row["charges"],row["unknown"]),(2,1,1))
        self.assertIsNone(row["reported_micros"])
        self.assertIsNone(row["per_outcome_micros"])


    def test_cold_retry_keeps_both_native_links_without_new_billing(self):
        f=self.fixture(desk.Fixture)
        first=f.study()
        saved=f.post(first)
        original=f.read()["objectives"]
        with f.write() as db:
            refs=list(map(tuple,db.execute("SELECT * FROM org_study_expenses ORDER BY observation")))
            pins=list(map(tuple,db.execute("SELECT * FROM org_cost_usage ORDER BY usage_ref")))
        for _ in range(2):
            f.path=f.swarm.db_path=reopen_workspace(self,f.path)
            self.assertEqual(f.post(first),saved)
            self.assertEqual(f.read()["objectives"],original)
            with store.database(f.path) as db:
                self.assertEqual(list(map(tuple,db.execute("SELECT * FROM org_study_expenses ORDER BY observation"))),refs)
                self.assertEqual(list(map(tuple,db.execute("SELECT * FROM org_cost_usage ORDER BY usage_ref"))),pins)


    def test_generated_tool_chain_missing_price_owner_http_replay_and_receipt_reuse(self):
        f=self.fixture(desk.OwnerRoute)
        ref="wasm:"+"d"*64
        with f.write() as db:
            for i in range(2):
                costs.record(db,f.now,objective=costs.current(db),kind="tools",actor="rpc",usage_ref=ref)
        observation=f.study()
        offered=f.http()
        self.assertEqual(offered["unpriced"][0]["usage_ref"],ref)
        self.assertEqual(offered["costs"]["tool_runs"]["unknown"],1)
        price=dict(action="cost_receipt",usage_ref=ref,cost_micros=1_200_000,request_id="confirm-wasm")
        f.http(price,session="viewer",status=403)
        f.http(price,session="old",status=428)
        f.http(dict(price,usage_ref="wasm:absent"),status=409)
        f.http(dict(price,cost_micros=1.2),status=400)
        result=f.http(price)
        self.assertEqual((result["confirmed_usage"][0]["usage_ref"],result["unpriced"]),(ref,[]))
        f.restart()
        f.http(dict(observation,expense_ref="usage:"+ref))
        replay=f.http(price)
        self.assertEqual(replay["result"],result["result"])
        self.assertEqual((replay["objectives"][0]["charges"],replay["objectives"][0]["reported_micros"]),
                         (1,1_200_000))
        f.http(dict(price,cost_micros=1),status=409)
        f.http(dict(price,request_id="second-price",cost_micros=1),status=409)


    def test_overflow_window_keeps_old_receipt_addressable_and_never_leaks_references_to_aster(self):
        f=self.fixture(studies.Learning)
        ref="wasm:"+"a"*64
        for i in range(54):
            costs.record(f.db,NOW+i,objective=costs.current(f.db),kind="tools",actor="rpc",
                         usage_ref=ref+str(i))
        self.assertEqual(len(cloud_learning.view(f.db,NOW+60)["unpriced"]),50)
        self.assertNotIn(ref,json.dumps(board.oversight(f.db,NOW+60)))
        for i in range(24):
            cloud_learning.decide(f.db,NOW+60,dict(action="cost_receipt",usage_ref=ref+str(i),
                                   request_id="price-"+str(i),cost_micros=i))
        saved=cloud_learning.view(f.db,NOW+60)
        self.assertEqual((len(saved["confirmed_usage"]),len(saved["unpriced"])),(20,30))
        self.assertEqual(saved["objectives"][0]["reported_micros"],sum(range(24)))


    def test_late_shared_invoice_after_review_updates_accounting_only(self):
        f=self.fixture(studies.Learning)
        kept=f.call(f.verify(f.due(sample=dict(cost_micros=None,expense_ref="same-invoice"))),
                    "decide",**studies.LEARN)
        other=f.call(f.propose(metric="return_7d"),"start")
        f.observe(other,cost_micros=None,source_ref="second-metric",expense_ref="SAME-INVOICE")
        before=cloud_learning.view(f.db,f.now)
        self.assertCountEqual(before["unpriced_studies"],[kept["id"],other["id"]])
        self.assertEqual(before["objectives"][0]["unknown"],1)
        answer=dict(action="study_price",request_id="price-once",id=kept["id"],source_ref=studies.SAMPLE["source_ref"],
                    cost_micros=250_000)
        with self.assertRaises(store.Conflict):
            cloud_learning.decide(f.db,f.now,dict(answer,source_ref="unknown"))
        for _ in range(2):
            result=cloud_learning.decide(f.db,f.now,answer)
            self.assertEqual(result["result"],dict(id=kept["id"],cost_micros=250_000))
        with self.assertRaises(store.Conflict):
            cloud_learning.decide(f.db,f.now,dict(answer,request_id="duplicate-metric",
                                  id=other["id"],source_ref="second-metric"))
        after=cloud_learning.view(f.db,f.now)
        self.assertEqual(after["unpriced_studies"],[])
        self.assertEqual((after["objectives"][0]["reported_micros"],after["objectives"][0]["unknown"]),(1_250_000,0))
        self.assertEqual(after["costs"]["studies"]["reported_micros"],1_250_000)
        self.assertEqual(org_learning.summary(f.db,f.now)["spend_micros"],1_250_000)
        self.assertEqual(f.read(kept),kept)


    def test_unpriced_aggregate_only_owner_can_reconcile_after_restart(self):
        f=self.fixture(desk.OwnerRoute)
        data=f.study()
        f.http(dict(data,cost_micros=None))
        f.restart()
        action=dict(action="study_price",request_id="late-owner",id=data["id"],
                    source_ref=data["source_ref"],cost_micros=0)
        f.http(action,session="viewer",status=403)
        f.http(action,session="old",status=428)
        receipt=f.http(action)
        f.restart()
        after=f.http(action)
        self.assertEqual(after["result"],receipt["result"])
        self.assertEqual((after["objectives"][0]["reported_micros"],after["objectives"][0]["charges"]),(0,1))
        self.assertEqual(after["unpriced_studies"],[])
        self.assertNotIn(data["source_ref"],json.dumps(after))
