"""Offline outcome pricing against the same decisions the owner and members use."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_learning, org_grants, org_knowledge, org_outcome_costs as costs, org_store as store
from tests import (test_cloud_learning as desk, test_org_economy as economy,
                   test_org_experiments as agents, test_org_grants as permissions,
                   test_org_initiative as initiatives, test_org_learning as studies, test_org_quality as quality)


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

    def test_sessions_keep_failed_costs_and_retract_evidence_after_withdrawal(self):
        case=self.fixture(quality.Quality)
        now=quality.NOW
        with store.database(case.path,write=True) as db:
            def read():
                return costs.snapshot(db,now+5,members=True)[1]["tasks"]
            first=case.launch(db)
            self.assertFalse(costs.snapshot(db,now)[1])  # A queue reservation is not a send.
            db.execute("UPDATE org_sessions SET started=?,spent=31,peak_cents=31,state='failed' WHERE id=?",
                       (now,first))
            job=case.launch(db)
            db.execute("UPDATE org_sessions SET started=?,spent=17,peak_cents=17 WHERE id=?",(now,job))
            note=case.finish(db,job)
            self.assertEqual(read()["outcomes"],0)
            case.review(db,quality.vote(job))
            data=read()
            self.assertEqual((data["attempts"],data["failed"],data["outcomes"],data["negative"]),(2,1,1,1))
            self.assertEqual(data["per_outcome_micros"],480_000)
            self.assertEqual(data["members"][0]["member"],quality.AUTHOR)
            self.assertNotIn(quality.BRIEF,json.dumps(data))
            for final in (None,0,9):
                db.execute("UPDATE org_sessions SET spent=? WHERE id=?",(final,job))
                self.assertEqual((read()["unknown"],read()["reported_micros"]),(1,480_000))
                self.assertIsNone(read()["per_outcome_micros"])
            db.execute("UPDATE org_sessions SET spent=17 WHERE id=?",(job,))
            org_knowledge.withdraw(db,note,now=now+4)
            self.assertEqual((read()["outcomes"],read()["reported_micros"]),(0,480_000))
            self.assertIsNone(read()["per_outcome_micros"])

    def test_live_session_hold_not_spend_or_final_zero(self):
        case=self.fixture(quality.Quality)
        with store.database(case.path,write=True) as db:
            key=case.launch(db)
            for peak in (0,11,26):
                db.execute("UPDATE org_sessions SET started=?,state='running',spent=?,peak_cents=? WHERE id=?",
                           (quality.NOW,peak,peak,key))
                row=costs.snapshot(db,quality.NOW+2)[1]["tasks"]
                self.assertEqual(row["reported_micros"],peak*10_000)
                self.assertEqual(row["held_micros"],max(0,20-peak)*10_000)
                self.assertEqual((row["unknown"],row["pending"]),(1,1))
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

    def test_private_proposals_consume_slots_without_claiming_external_work(self):
        case=self.fixture(initiatives.Initiatives)
        def check(slots):
            case.reopen()
            board=case.board()
            self.assertEqual(board["grants"][0]["initiative"]["used"],slots)
            self.assertNotIn("draft_pr",board["costs"])
            with store.database(case.f.path) as db:
                self.assertEqual(org_grants._usage(db,case.f.now,1)[2],slots)
                self.assertIsNone(costs.oversight(db,case.f.now))
        case.propose()
        check(1)
        self.assertTrue(case.f.tick(after=10,repo_change=initiatives.DECLINE))
        check(1)
        case.wake("rpc")
        self.assertTrue(case.f.tick(after=10,repo_change=initiatives.REVISE))
        check(2)
        self.assertTrue(case.f.tick(after=10,repo_change=initiatives.ACCEPT_REVISION))
        check(2)
        case.build()
        case.owner_review("accept")
        check(2)
        case.withdraw()
        check(2)

    def test_only_external_draft_receipts_count_alongside_a_private_proposal(self):
        case=self.fixture(initiatives.Initiatives)
        case.decline()
        now=case.f.now
        with store.database(case.f.path,write=True) as db:
            permissions.issue(db)
            opened=permissions.reserve(db,"open",when=now,max_micros=6)
            denied=permissions.reserve(db,"refused",when=now)
            lost=permissions.reserve(db,"lost",when=now,max_micros=20)
            self.assertTrue(org_grants.finish(db,now,opened,"succeeded",spent_micros=6,receipt="pull-24"))
            self.assertTrue(org_grants.finish(db,now,denied,"failed",spent_micros=0))
            self.assertTrue(org_grants.finish(db,now,lost,"unknown"))
            row=costs.oversight(db,now)["categories"]["draft_pr"]
            self.assertEqual((row["attempts"],row["outcomes"],row["failed"],row["pending"]),(3,1,1,1))
            self.assertEqual(row["held_micros"],20)
            self.assertIsNone(row["per_outcome_micros"])
            self.assertTrue(org_grants.finish(db,now,lost,"succeeded",spent_micros=4,receipt="pull-25"))
        case.reopen()
        row=case.board()["costs"]["draft_pr"]
        self.assertEqual((row["attempts"],row["outcomes"],row["per_outcome_micros"]),(3,2,5))
        self.assertEqual(row["members"][0]["outcomes"],2)

    def test_workflow_adoptions_use_current_proofs_and_never_price_runtime(self):
        case=self.fixture(economy.Economy)
        with store.database(case.path,write=True) as db,patch.object(economy.checks,"_timed",economy.clock):
            economy.adopt(db,case.old)
            economy.adopt(db,case.faster)
            economy.adopt(db,case.faster)
            row=costs.snapshot(db,economy.NOW,members=True)[1]["tools"]
            self.assertEqual((row["attempts"],row["outcomes"],row["improved"],row["unknown"]),(2,1,1,2))
            self.assertIsNone(row["per_outcome_micros"])
            self.assertIsNone(costs.oversight(db,economy.NOW)["categories"]["tools"]["reported_micros"])
            self.assertEqual([m["member"] for m in row["members"] if m["outcomes"]],["protocol-research"])
            reviewer=store.member(db,"protocol-research")["parent_id"]
            economy.skills.adopt(db,reviewer,economy.NOW,case.faster,1,"rollback","Undo the newer example.")
            self.assertEqual(costs.snapshot(db,economy.NOW)[1]["tools"]["improved"],0)

    def test_aster_sees_only_aggregate_oversight_on_appropriate_turns(self):
        case=self.fixture(agents.AgentStudies)
        permissions.issue(case.db)
        claim=permissions.reserve(case.db,"synthetic-name",max_micros=60)
        org_grants.finish(case.db,case.now,claim,"failed",spent_micros=33)
        for fields in ({},dict(messages=[dict(sender="owner",body="What did this cost?")]),
                       dict(messages=[dict(sender="owner",body="What decisions are waiting on me?")]),
                       dict(voice_request=dict(source="Studio call",request="How are outcomes looking?"))):
            summary=case.offer("coordinator",**fields)[0]["outcome_costs"]["categories"]["draft_pr"]
            self.assertEqual((summary["failed"],summary["reported_micros"]),(1,33))
            self.assertNotIn("members",summary)
            self.assertNotIn("synthetic-name",json.dumps(summary))
        for actor,fields in (("rpc",{}),("coordinator",dict(meet=True)),("coordinator",dict(group_request=True)),
                             ("coordinator",dict(voice_request=dict(source="Meet",request="Compare costs."))),
                             ("coordinator",dict(messages=[dict(sender="owner",body="Hi there.")])),
                             ("coordinator",dict(messages=[dict(sender="owner",body="OK"),dict(sender="rpc",body="Cost?")])),
                             ("coordinator",dict(messages=[dict(sender="rpc",body="What is the cost?")]))):
            self.assertNotIn("outcome_costs",case.offer(actor,**fields)[0])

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

    def test_unscored_legacy_store_can_be_read_without_mutation_or_billing_the_cap(self):
        case=self.fixture(permissions.StandingPermissions)
        now=permissions.NOW
        with case.write() as db:
            db.execute("CREATE TABLE org_session_policy(id INTEGER PRIMARY KEY)")
            db.execute("INSERT INTO org_session_policy VALUES(1)")
            db.execute("""CREATE TABLE org_sessions(id,actor,event_id,started,state,cents,spent,updated)""")
            db.execute("INSERT INTO org_sessions VALUES(1,'rpc',0,?,'completed',40,14,?)",(now,now))
        with store.database(case.path) as db:
            db.execute("PRAGMA query_only=ON")
            cost=costs.snapshot(db,now)[1]["unscored"]
            self.assertEqual((cost["reported_micros"],cost["held_micros"]),(140000,260000))
            self.assertIsNone(cost["per_outcome_micros"])
            self.assertEqual(costs.snapshot(db,now+store.DAY)[1]["unscored"]["held_micros"],0)

    def test_repeated_verified_result_costs_twice_but_earns_one_outcome(self):
        case=self.fixture(quality.Quality)
        with store.database(case.path,write=True) as db:
            for i in range(2):
                key=case.launch(db)
                db.execute("UPDATE org_sessions SET started=?,spent=7,peak_cents=7 WHERE id=?",(quality.NOW,key))
                case.finish(db,key)
                self.assertEqual(case.review(db,quality.vote(key)),"met")
            result=costs.snapshot(db,quality.NOW+5)[1]["tasks"]
            self.assertEqual((result["attempts"],result["outcomes"],result["per_outcome_micros"]),(2,1,140_000))

    def test_regular_hosted_work_after_restart_carries_failed_expense_only_to_aster(self):
        case=self.fixture(agents.HostedStudy)
        case.start_day=case.now
        with store.database(case.path,write=True) as db:
            permissions.issue(db)
            key=permissions.reserve(db,"attempt-92",max_micros=60)
            org_grants.finish(db,case.now,key,"failed",spent_micros=29)
        case.restart()
        case.run_turns(0,4)
        contexts=[call.args[2] for call in case.swarm.org_api_request.call_args_list]
        self.assertGreater(len(contexts),1)
        self.assertEqual([ctx["you"]["id"] for ctx in contexts if "outcome_costs" in ctx],["coordinator"])
        summary=next(ctx["outcome_costs"] for ctx in contexts if "outcome_costs" in ctx)
        self.assertEqual(summary["categories"]["draft_pr"]["reported_micros"],29)
        self.assertNotIn("attempt-92",json.dumps(summary))
