"""Offline, disposable stores. No network or provider credentials are used."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_learning, cloud_usage, cloud_voice, org_expenses as costs
from studio import org_dispatch, org_grants, org_knowledge, org_learning, org_outcome_costs as board
from studio import org_runtime, org_sessions, org_skills, org_store as store
from tests import test_cloud_infer as inference, test_cloud_learning as desk, test_cloud_routes as routes
from tests import test_org_compute as compute, test_org_grants as grants, test_org_learning as studies
from tests import test_org_quality as tasks, test_org_skills as tools

NOW=studies.NOW


class Portable(TestCase):
    def setUp(self):
        self.db=self.enterContext(closing(sqlite3.connect(":memory:")))
        self.goal=costs.objective_id("Build a sample")
        self.args=dict(objective=self.goal,kind="helper",actor="research",usage_ref="personal:1",
                       charge_ref="provider:one")

    def test_duplicate_charge_distinct_usage_retries_and_retired_evidence(self):
        db=self.db
        self.assertEqual(costs.totals(db,NOW),[])
        costs.record(db,NOW,**self.args,state="pending")
        costs.record(db,NOW+1,**self.args,state="failed",inputs=3,outputs=1)
        retry=dict(self.args,usage_ref="personal:2")
        costs.record(db,NOW+2,**retry,inputs=5,outputs=2)
        costs.record(db,NOW+3,**retry,inputs=5,outputs=2)
        for _ in range(2):
            costs.outcome(db,NOW+4,objective=self.goal,evidence_ref="independent:9")
        row=costs.summary(db,self.goal)
        self.assertEqual((row["attempts"],row["failed"],row["pending"],row["charges"],row["unknown"]),(2,1,0,1,1))
        self.assertEqual((row["inputs"],row["outputs"],row["outcomes"]),(8,3,1))
        self.assertIsNone(row["reported_micros"])
        self.assertIsNone(row["per_outcome_micros"])
        self.assertTrue(costs.settle(db,NOW+5,"provider:one",115))
        self.assertFalse(costs.settle(db,NOW+6,"provider:one",115))
        self.assertEqual(costs.summary(db,self.goal)["per_outcome_micros"],115)
        costs.outcome(db,NOW+7,objective=self.goal,evidence_ref="independent:9",withdrawn=True)
        costs.outcome(db,NOW+8,objective=self.goal,evidence_ref="independent:9")
        item,=costs.totals(db,NOW+9)
        self.assertEqual((item["reported_micros"],item["outcomes"]),(115,0))
        self.assertIsNone(item["per_outcome_micros"])

    def test_replay_cannot_change_usage_or_move_a_charge_to_another_goal(self):
        db=self.db
        costs.record(db,NOW,**self.args,inputs=41,cost_micros=120)
        for changes in (dict(actor="another"),dict(kind="ordinary"),dict(inputs=46),dict(charge_ref="new"),
                        dict(state="failed"),dict(usage_ref="personal:2",objective="second"),
                        dict(usage_ref="personal:3",cost_micros=121),dict(cost_micros=False),
                        dict(usage_ref="turn:10"),dict(charge_ref="voice:1"),
                        dict(cost_micros=-1),dict(cost_micros=2**53)):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                costs.record(db,NOW+1,**dict(self.args,**changes))
        self.assertEqual(costs.summary(db,self.goal)["attempts"],1)
        with self.assertRaises(ValueError):
            costs.settle(db,NOW+1,"absent",1)

    def test_goal_whitespace_and_non_usd_observation(self):
        self.assertEqual(self.goal,costs.objective_id("  Build a  sample  "))
        self.assertNotEqual(self.goal,costs.objective_id("Build a second sample"))
        costs.record(self.db,NOW,**self.args,state="unknown")
        costs.record(self.db,NOW+1,**self.args,state="completed",cost_micros=0)
        row=costs.summary(self.db,self.goal)
        self.assertEqual((row["reported_micros"],row["unknown"],row["pending"]),(0,0,0))


class Hosted(TestCase):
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
        store.init(f.path,NOW+1)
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

    def test_old_read_and_migration_keep_pinned_observations_unchanged(self):
        f=self.fixture(studies.Learning)
        for metric in ("onboarding_completion","return_7d"):
            f.observe(f.call(f.propose(metric=metric),"start"))
        f.db.execute("DROP TABLE org_study_expenses")
        f.db.execute("DROP TABLE org_cost_usage")
        records=list(map(tuple,f.db.execute("SELECT * FROM org_study_samples")))
        f.db.execute("PRAGMA query_only=ON")
        legacy,=self.check_views(f.db,NOW)
        self.assertEqual((legacy["objective"],legacy["reported_micros"]),("unattributed",1_200_000))
        f.db.execute("PRAGMA query_only=OFF")
        for _ in range(2):
            org_learning.install(f.db)
            self.assertEqual(list(map(tuple,f.db.execute("SELECT * FROM org_study_samples"))),records)
            self.assertEqual(self.check_views(f.db,NOW),[legacy])

    def test_alternate_child_three_call_path_and_late_owner_prices(self):
        f=self.fixture(routes.RouteTests)
        f.start(routes.LAB)
        turns=f.send()
        self.assertEqual([t["model"] for t in turns],[inference.MODEL,routes.LAB.model,inference.MODEL])
        path=f.f.path
        now=f.f.f.now
        store.init(path,now+1)
        with store.database(path,write=True) as db:
            ids=[f"turn:{t['id']}" for t in turns]
            links=list(map(tuple,db.execute("""SELECT usage_ref,kind,parent_ref FROM org_cost_usage
                WHERE usage_ref LIKE 'turn:%' ORDER BY usage_ref""")))
            self.assertEqual(links,[(ids[0],"ordinary",""),(ids[1],"helper",ids[0]),(ids[2],"ordinary",ids[1])])
            row,=self.check_views(db,now+1)
            self.assertEqual((row["inputs"],row["outputs"],row["unknown"],row["charges"]),(258,71,3,3))
            self.assertEqual(row["kinds"],{"ordinary":2,"helper":1})
            groups=board.snapshot(db,now+1)[1]
            self.assertIsNone(groups["ordinary"]["reported_micros"])
            self.assertIsNone(groups["helper"]["reported_micros"])
            self.assertIsNone(row["reported_micros"])
            self.assertEqual(cloud_usage.summary(db,now+1)["inputs"],row["inputs"])
            self.assertNotIn(inference.PRIVATE,json.dumps(cloud_learning.view(db,now+1)))
            for i,ref in enumerate(ids):
                data=dict(action="cost_receipt",usage_ref=ref,request_id="price-"+str(i),cost_micros=i)
                receipt=cloud_learning.decide(db,now+2,data)
                self.assertEqual(receipt,cloud_learning.decide(db,now+3,data))
            with self.assertRaises(store.Conflict):
                cloud_learning.decide(db,now+4,dict(data,request_id="other",cost_micros=4))
            self.assertFalse(cloud_learning.view(db,now+4)["unpriced"])
        store.init(path,now+5)
        with store.database(path) as db:
            row,=self.check_views(db,now+5)
            self.assertEqual((row["unknown"],row["reported_micros"]),(0,3))
            self.assertEqual(org_runtime.allowance(db,now+5)["calls"],3)

    def test_provider_price_without_cache_metadata_and_late_duplicate(self):
        f=self.fixture(inference.PrivateInference)
        for i,reply in enumerate(f.replies):
            reply["usage"]=dict(reply["usage"],cost_micros=i+1)
        turns=f.send()
        with store.database(f.path,write=True) as db:
            row,=self.check_views(db,f.f.now)
            self.assertEqual((row["charges"],row["reported_micros"],row["unknown"]),(3,6,0))
            for t in turns:
                usage=cloud_usage.Usage((t["input_tokens"],t["output_tokens"]),{},cost_micros=50)
                org_runtime._receipt(db,t["id"],f.f.now+5,usage,"failed")
            self.assertEqual(self.check_views(db,f.f.now+6),[row])

    def test_failed_parent_missing_usage_late_receipt_and_real_retry(self):
        f=self.fixture(inference.PrivateInference)
        f.replies=[TimeoutError()]
        first,=f.send()
        with store.database(f.path,write=True) as db:
            before,=self.check_views(db,f.f.now)
            self.assertEqual((before["attempts"],before["failed"],before["unknown"]),(1,1,1))
            for _ in range(2):
                usage=cloud_usage.Usage((19,3),{},cost_micros=11)
                org_runtime._receipt(db,first["id"],f.f.now+21,usage,"completed")
            self.assertEqual(cloud_usage.summary(db,f.f.now+21)["inputs"],19)
            self.assertEqual(self.check_views(db,f.f.now+21)[0]["reported_micros"],11)
            org_dispatch.resume(db,f.f.now+21,dict(turn_id=first["id"],confirm_spend=True))
        self.assertEqual(f.rows()[0]["status"],"failed")
        f.f.now+=500
        f.replies.append(inference.http.response(inference.END,usage=dict(input_tokens=7,output_tokens=8,cost_micros=12)))
        f.send(urgent=False)
        with store.database(f.path) as db:
            row,=self.check_views(db,f.f.now)
            self.assertEqual((row["attempts"],row["failed"],row["charges"],row["reported_micros"]),(2,1,2,23))

    def test_session_and_grant_late_receipts_use_the_original_objective_after_a_restart(self):
        f=self.fixture(tasks.Quality)
        with store.database(f.path,write=True) as db:
            original=costs.current(db)
            job=f.launch(db)
            db.execute("UPDATE org_sessions SET started=?,spent=7,peak_cents=7 WHERE id=?",(NOW,job))
            note=f.finish(db,job)
            f.review(db,tasks.vote(job))
            grants.issue(db)
            claim=grants.reserve(db,"try-a",max_micros=40)
            org_grants.finish(db,NOW,claim,"unknown",spent_micros=10)
            db.execute("UPDATE org_control SET goal='A new priority'")
        store.init(f.path,NOW+1)
        with store.database(f.path,write=True) as db:
            org_grants.finish(db,NOW+2,claim,"failed",spent_micros=20)
            receipt,=self.check_views(db,NOW+2)
            self.assertEqual((receipt["objective"],receipt["failed"],receipt["outcomes"]),(original,1,1))
            self.assertEqual(receipt["per_outcome_micros"],70_020)
            current=db.execute("SELECT id,nonce,session FROM org_sessions WHERE id=?",(job,)).fetchone()
            for _ in range(2):
                org_sessions.record_peak(db,NOW+3,current,current["session"],12)
            row,=self.check_views(db,NOW+3)
            self.assertEqual((row["reported_micros"],row["charges"],row["unknown"]),(120_020,2,1))
            self.assertIsNone(row["per_outcome_micros"])
            org_knowledge.withdraw(db,note,now=NOW+4)
            row,=self.check_views(db,NOW+4)
            self.assertEqual((row["outcomes"],row["reported_micros"]),(0,120_020))

    def test_executed_compute_once_cache_reuse_not_an_execution(self):
        f=self.fixture(compute.NumericTrials)
        job=f.request(1)
        f.finish(job)
        alias=f.request(2,NOW+4)
        self.assertTrue(f.receipt(alias)["reused"])
        retry=f.request(3,NOW+6,fresh=True)
        f.exchange(NOW+7)
        with store.database(f.path,write=True) as db:
            compute.pool.expire(db,NOW+500)
            row,=self.check_views(db,NOW+500)
            self.assertEqual((row["attempts"],row["unknown"],row["failed"]),(2,2,1))
            self.assertEqual(row["kinds"],{"compute":2})
            self.assertEqual({a["usage_ref"] for a in cloud_learning.view(db,NOW+500)["unpriced"]},
                             {f"compute:{job}",f"compute:{retry}"})

    def test_replayed_numerical_tool_has_one_execution_receipt(self):
        f=self.fixture(tools.Registry)
        with store.database(f.path,write=True) as db:
            tools.approved(db)
            for _ in range(2):
                org_skills.call(db,"rpc",NOW,1,1,tools.PUBLIC,turn=14,call_id="call-a")
            row,=self.check_views(db,NOW)
            self.assertEqual((row["kinds"],row["charges"],row["unknown"]),({"tool_runs":3},3,3))

    def test_private_voice_cumulative_seconds_and_two_response_ids(self):
        path=Path(self.enterContext(TemporaryDirectory()))/"call.db"
        store.init(path,NOW)
        service=SimpleNamespace(config=SimpleNamespace(model="fixture",deployment="local"),
            swarm=SimpleNamespace(db_path=path),vault=SimpleNamespace(metadata=lambda:dict(configured=True,revision=1)))
        ticket="voice-receipt-0123456789"
        with patch("studio.cloud_voice.time.time",return_value=NOW):
            cloud_voice.reserve(service,"rpc",ticket)
            cloud_voice.mark_live(service,ticket,"opaque")
            payload=dict(seconds=7,responses=[dict(id="first",inputs=5,outputs=1)])
            cloud_voice.process(service,ticket,dict(seconds=7,responses=[dict(id="first",inputs=5)]))
            cloud_voice.process(service,ticket,dict(seconds=6,responses=[dict(id="first",inputs=4,outputs=9)]))
            cloud_voice.process(service,ticket,payload)
            cloud_voice.process(service,ticket,dict(payload,seconds=11,responses=[
                *payload["responses"],dict(id="second",inputs=4,outputs=7)]))
            cloud_voice.end(service,ticket)
        store.init(path,NOW+12)
        with store.database(path,write=True) as db:
            category=board.snapshot(db,NOW+12)[1]["voice"]
            self.assertEqual((category["attempts"],category["seconds"],category["inputs"],category["outputs"]),(1,11,9,8))
            item,=cloud_learning.view(db,NOW+12)["unpriced"]
            self.assertEqual(item["usage_ref"],"voice:1")
            self.assertTrue(costs.settle(db,NOW+13,item["usage_ref"],500))
            row,=self.check_views(db,NOW+13)
            self.assertEqual((row["charges"],row["reported_micros"],row["seconds"]),(1,500,11))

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

    def test_actual_call_price_can_only_fund_a_study_of_the_same_objective(self):
        f=self.fixture(inference.PrivateInference)
        f.replies=[inference.http.response(inference.END,
                        usage=dict(input_tokens=21,output_tokens=7,cost_micros=840))]
        first,=f.send()
        with store.database(f.path,write=True) as db:
            original=costs.current(db)
            now=f.f.now
            for i in range(2):
                proposal=org_learning.act(db,now,"rpc",dict(studies.DESIGN,subject=f"cohort {i}",action="propose"))
                trial=org_learning.act(db,now,"rpc",dict(id=proposal["id"],revision=1,action="start"))
                data=dict(studies.SAMPLE,action="observe",id=trial["id"],revision=trial["revision"],
                          expense_ref=f'usage:turn:{first["id"]}',cost_micros=840)
                if i==1:
                    with self.assertRaises(store.Conflict):
                        org_learning.act(db,now,"owner",data)
                else:
                    org_learning.act(db,now,"owner",data)
                    db.execute("UPDATE org_control SET goal='Another project'")
            self.assertEqual([(r["objective"],r["reported_micros"]) for r in self.check_views(db,now)
                              if r["reported_micros"] is not None],[(original,840)])

    def test_unknown_invoice_does_not_become_free_or_two_synthetic_bills(self):
        f=self.fixture(studies.Learning)
        for metric in ("onboarding_completion","return_7d"):
            f.observe(f.call(f.propose(metric=metric),"start"),cost_micros=None,expense_ref="same-bill")
        row,=self.check_views(f.db,NOW)
        self.assertEqual((row["attempts"],row["charges"],row["unknown"]),(2,1,1))
        self.assertIsNone(row["reported_micros"])
        self.assertIsNone(row["per_outcome_micros"])

    def test_migration_after_an_old_writer_keeps_both_links_without_new_billing(self):
        f=self.fixture(desk.Fixture)
        first=f.study()
        f.post(first)
        with f.write() as db:
            db.execute("DELETE FROM org_study_expenses")
            db.execute("DELETE FROM org_cost_usage")
        for _ in range(2):
            store.init(f.path,NOW+1)
            rebuilt=f.read()["objectives"]
            self.assertEqual([(r["objective"],r["reported_micros"]) for r in rebuilt],
                             [("unattributed",1_200_000)])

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

    def test_stopped_direct_reply_replay_cannot_bill_twice(self):
        from tests import test_cloud_direct as direct
        f=self.fixture(direct.Direct)
        data=f.post()
        f.ask(data)
        f.ask(data)
        self.assertEqual(len(f.sent),1)
        store.init(f.path,NOW+1)
        with store.database(f.path) as db:
            result,=self.check_views(db,NOW+1)
            self.assertEqual((result["kinds"],result["unknown"]),({"ordinary":1},1))
            self.assertEqual(cloud_learning.view(db,NOW+1)["unpriced"][0]["usage_ref"],"turn:1")

    def test_private_aster_packet_includes_confirmed_price_per_verified_outcome_only(self):
        from tests import test_org_experiments as agents
        f=self.fixture(studies.Learning)
        f.call(f.verify(f.due()),"decide",**studies.LEARN)
        f.db.execute("UPDATE org_control SET enabled=1,budget=96")
        agents.experiments.install(f.db)
        key=costs.current(f.db)
        costs.record(f.db,NOW,objective=key,kind="ordinary",actor="engineering",
                     usage_ref="personal:hidden",cost_micros=350,inputs=5,outputs=3,state="failed")
        question=dict(messages=[dict(sender="owner",body="What was the cost per verified outcome?")])
        context=agents.packet(f.db,f.now,"coordinator",**question)[0]
        row,=context["outcome_costs"]["objectives"]
        self.assertEqual((row["outcomes"],row["failed"],row["per_outcome_micros"]),(1,1,2_200_350))
        self.assertEqual(row,self.check_views(f.db,f.now)[0])
        self.assertNotIn("personal:hidden",json.dumps(context["outcome_costs"]))
        for actor,extra in (("rpc",{}),("coordinator",dict(group_request=True)),("coordinator",dict(meet=True))):
            self.assertNotIn("outcome_costs",agents.packet(f.db,f.now,actor,**question,**extra)[0])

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
