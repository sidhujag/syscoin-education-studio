"""Offline outcome pricing against the same decisions the owner and members use."""
from tests import historical_session_fixture as historical_sessions
import json
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_learning, org_experiments, org_grants, org_knowledge, org_outcome_costs as costs
from studio import org_expenses, org_sessions, org_store as store
from tests import test_cloud_learning as desk, test_org_grants as permissions, test_org_learning as studies, test_org_quality as quality
from tests import seeded_roster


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








    def test_task_verifications_that_cross_goals(self):
        case=self.fixture(quality.Quality)
        now=quality.NOW
        with store.database(case.path,write=True) as db:
            def job(actor,cents):
                task=case.launch(db,actor)
                db.execute("UPDATE org_sessions SET started=?,spent=?,peak_cents=? WHERE id=?",
                           (now,cents,cents,task))
                return task,case.finish(db,task)
            past,_=job("rpc",11)
            db.execute("UPDATE org_control SET goal='Verify the next release'")
            live,note=job(quality.AUTHOR,7)
            case.review(db,quality.vote(live))
            shown=costs.oversight(db,now+5)
            current,previous=shown["objectives"]
            self.assertEqual(current["tasks"]["per_outcome_micros"],70_000)
            self.assertIsNone(previous["tasks"]["per_outcome_micros"])
            def fresh(body):
                context=dict(outcome_costs=shown,messages=[dict(sender="owner",body=body)])
                return org_experiments.current(db,now+5,context)
            question="What is the current objective's cost per verified task?"
            spanish="¿Cuántas tareas están verificadas para el objetivo actual?"
            reviewer=db.execute("SELECT reviewer FROM org_quality WHERE job=?",(past,)).fetchone()[0]
            case.review(db,quality.vote(past),reviewer)
            self.assertTrue(fresh(question))
            self.assertTrue(fresh(spanish))
            self.assertFalse(fresh("Compare cost per verified task for the current objective and "
                                   +previous["objective"]+"."))
            self.assertFalse(fresh("Compara cada tarea verificada para el objetivo actual y "
                                   +previous["objective"].upper()+"."))
            self.assertFalse(fresh("How many verified tasks across current and previous goals?"))
            org_knowledge.withdraw(db,note,now=now+4)
            after=costs.oversight(db,now+5)
            self.assertEqual(shown["categories"]["tasks"],after["categories"]["tasks"])
            self.assertEqual([r["tasks"]["outcomes"] for r in after["objectives"]],[0,1])
            self.assertFalse(fresh(question))
            self.assertFalse(fresh(spanish))
            self.assertTrue(fresh("How much did voice cost?"))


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
            before=costs.oversight(db,now+5)
            case.review(db,quality.vote(job))
            for text,current in (("How much did voice cost?",True),("Pilot outcomes?",True),
                                 ("¿Cuántas tareas están verificadas?",False),
                                 ("What did all sessions cost per outcome?",False)):
                context=dict(outcome_costs=before,messages=[dict(sender="owner",body=text)])
                self.assertEqual(org_experiments.current(db,now+5,context),current,text)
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


    def test_late_higher_receipt_extends_only_the_remaining_hold_until_exact_expiry(self):
        case=self.fixture(quality.Quality)
        at=quality.NOW
        with store.database(case.path,write=True) as db:
            key=case.launch(db)
            db.execute("""UPDATE org_sessions SET started=?,updated=?,state='failed',
                       session='demo',spent=7,peak_cents=7 WHERE id=?""",(at,at+122,key))
            job=db.execute("SELECT id,nonce FROM org_sessions WHERE id=?",(key,)).fetchone()
            historical_sessions.record_peak(db,at+142,job,"demo",12)
            historical_sessions.record_peak(db,at+150,job,"demo",12)
        seeded_roster.init(case.path,at+160)
        with store.database(case.path) as db:
            db.execute("PRAGMA query_only=ON")
            for offset,held in ((122,80_000),(141,80_000),(142,0)):
                with self.subTest(offset=offset):
                    now=at+store.DAY+offset
                    self.assertEqual(historical_sessions.reserved(db,now),20 if held else 0)
                    board=cloud_learning.view(db,now)["costs"]["tasks"]
                    aster=costs.oversight(db,now)["categories"]["tasks"]
                    for view in (board,board["members"][0],aster):
                        self.assertEqual(view["reported_micros"],120_000)
                        self.assertEqual(view.get("held_micros",0),held)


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
