"""Restore exact pre-ledger dispatches without inventing a goal, price or send."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_learning, cloud_usage, cloud_voice, org_expenses, org_outcome_costs
from studio import org_turn_history, org_skills, org_spoken, org_store as store
from tests import test_org_compute as compute
from tests import historical_workspace_fixture as scripted
from tests import seeded_roster

NOW=scripted.NOW


class OlderUsage(TestCase):
    def fixture(self, cls):
        case=cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def before_ledger(self, path):
        # Restore the pre-migration schema around real request, routing and
        # usage rows. No price is attributable to the later standing goal.
        with store.database(path,write=True) as db:
            for name in ("org_cost_usage","org_cost_receipts","org_cost_outcomes"):
                db.execute("DROP TABLE IF EXISTS "+name)
            db.execute("UPDATE org_control SET goal='Another objective'")

    def prior_turn(self,db,*,key=1,actor="engineering",at=NOW+5,charged=True,status="completed"):
        counts=scripted.USAGE if charged else (None,None)
        db.execute("""INSERT INTO org_turns(id,member_id,epoch,started_at,deadline,model,status,
            sent_at,finished_at,input_tokens,output_tokens,charged) VALUES(?,?,?,?,?,'historical-fixture',?,?,?,?,?,?)""",
            (key,actor,1,at,at+60,status,at if charged else None,at,*counts,int(charged)))

    def old_turn(self, *, before=False, during=False):
        case=self.fixture(scripted.History)
        with store.database(case.path,write=True) as db:
            self.prior_turn(db,charged=not before,status="interrupted" if before or during else "completed")
        self.before_ledger(case.path)
        return case

    def price(self, db, ref, amount=280_000):
        data=dict(action="cost_receipt",request_id="receipt-"+ref,usage_ref=ref,cost_micros=amount)
        answer=cloud_learning.decide(db,NOW+9,data)
        self.assertEqual(cloud_learning.decide(db,NOW+10,data),answer)

    def check(self, path, amount):
        for step in (11,12):
            seeded_roster.init(path,NOW+step)
            with store.database(path) as db:
                owner=cloud_learning.view(db,NOW+step)
                aster=org_outcome_costs.oversight(db,NOW+step)
                self.assertEqual(owner["objectives"],aster["objectives"])
                obj,=owner["objectives"]
                self.assertEqual((obj["objective"],obj["current"]),("unattributed",False))
                self.assertEqual((obj["attempts"],obj["charges"],obj["reported_micros"],obj["unknown"]),
                                 (1,1,amount,int(amount is None)))
                self.assertEqual((obj["inputs"],obj["outputs"]),scripted.USAGE)
                self.assertEqual(len(owner["unpriced"]),int(amount is None))
                self.assertNotIn("turn:1",str(aster))

    def test_upgrade_preserves_identity_and_idempotent_owner_receipt(self):
        case=self.old_turn()
        seeded_roster.init(case.path,NOW+6)
        with store.database(case.path,write=True) as db:
            waiting,=cloud_learning.view(db,NOW+7)["unpriced"]
            self.assertEqual(waiting,dict(member="engineering",kind="ordinary",usage_ref="turn:1",
                                          started=NOW+5,objective="unattributed"))
            self.price(db,"turn:1")
            org_turn_history.receipt(db,1,NOW+10,cloud_usage.Usage(scripted.USAGE,{},cost_micros=999),"completed")
        self.check(case.path,280_000)

    def test_query_only_old_workspace_then_owner_as_first_writer(self):
        case=self.old_turn()
        with store.database(case.path) as db:
            db.execute("PRAGMA query_only=ON")
            item,=cloud_learning.view(db,NOW+6)["unpriced"]
            self.assertFalse(org_expenses.installed(db))
        with store.database(case.path,write=True) as db:
            self.price(db,item["usage_ref"],0)
        self.check(case.path,0)

    def test_lost_worker_callback_as_first_writer_after_stop(self):
        case=self.old_turn(during=True)
        usage=cloud_usage.Usage(scripted.USAGE,{"cached_tokens":2},cost_micros=280_000)
        for step in (6,7):
            with store.database(case.path,write=True) as db:
                org_turn_history.receipt(db,1,NOW+step,usage,"completed")
                self.assertEqual(db.execute("SELECT status FROM org_turns").fetchone()[0],"interrupted")
                self.assertEqual(cloud_usage.summary(db,NOW+step)["cached"],2)
        self.check(case.path,280_000)

    def test_matching_zero_after_usage_only_callback_and_reopen(self):
        case=self.old_turn()
        with store.database(case.path,write=True) as db:
            org_turn_history.receipt(db,1,NOW+6,cloud_usage.Usage(scripted.USAGE,{}),"completed")
        self.check(case.path,None)
        with store.database(case.path,write=True) as db:
            org_turn_history.receipt(db,1,NOW+12,cloud_usage.Usage(scripted.USAGE,{},cost_micros=0),"completed")
        self.check(case.path,0)

    def test_invalid_token_pair_and_nearby_ids_do_not_create_a_price(self):
        case=self.old_turn()
        with store.database(case.path,write=True) as db:
            for ref in ("turn:2","turn:01","turn:-1","turn:1.0","turn:1x","voice:1"):
                with self.subTest(ref=ref), self.assertRaises(store.Conflict):
                    self.price(db,ref)
            org_turn_history.receipt(db,1,NOW+7,cloud_usage.Usage((99,14),{},cost_micros=9),"completed")
            self.assertFalse(org_expenses.installed(db))
        self.check(case.path,None)

    def test_never_sent_turn_cannot_receive_a_charge(self):
        case=self.old_turn(before=True)
        seeded_roster.init(case.path,NOW+6)
        with store.database(case.path,write=True) as db:
            self.assertEqual(db.execute("SELECT charged FROM org_turns").fetchone()[0],0)
            org_turn_history.receipt(db,1,NOW+7,cloud_usage.Usage(scripted.USAGE,{},cost_micros=999),"completed")
            with self.assertRaises(store.Conflict):
                self.price(db,"turn:1")
            self.assertEqual(org_expenses.identities(db),{})
            self.assertEqual(cloud_learning.view(db,NOW+9)["objectives"],[])

    def test_older_writer_and_new_pinned_turns_do_not_merge_after_upgrade(self):
        case=self.old_turn()
        seeded_roster.init(case.path,NOW+6)
        with store.database(case.path,write=True) as db:
            self.prior_turn(db,key=2,at=NOW+7)
            org_expenses.bind(db,NOW+7,"turn:2","ordinary","engineering")
            # An older writer can still add a physical request after upgrade.
            db.execute("DELETE FROM org_cost_usage WHERE usage_ref='turn:1'")
            goal=org_expenses.current(db)
            self.price(db,"turn:1",10)
            self.price(db,"turn:2",35)
        seeded_roster.init(case.path,NOW+12)
        with store.database(case.path) as db:
            rows=cloud_learning.view(db,NOW+12)["objectives"]
            self.assertEqual({r["objective"]:r["reported_micros"] for r in rows},{goal:35,"unattributed":10})

    def test_preexisting_routed_child_and_two_parent_calls(self):
        case=self.old_turn()
        with store.database(case.path,write=True) as db:
            self.prior_turn(db,key=2,at=NOW+6)
            self.prior_turn(db,key=3,at=NOW+7)
            db.execute("""CREATE TABLE org_route_uses(
                turn INTEGER PRIMARY KEY REFERENCES org_turns(id),parent INTEGER NOT NULL REFERENCES org_turns(id),
                route TEXT NOT NULL,revision TEXT NOT NULL)""")
            db.execute("INSERT INTO org_route_uses VALUES(2,1,'prior-route','prior-revision')")
        seeded_roster.init(case.path,NOW+8)
        with store.database(case.path,write=True) as db:
            links=list(map(tuple,db.execute("SELECT usage_ref,kind,parent_ref FROM org_cost_usage ORDER BY 1")))
            self.assertEqual(links,[("turn:1","ordinary",""),("turn:2","helper","turn:1"),("turn:3","ordinary","")])
            self.price(db,"turn:1",1)
            org_turn_history.receipt(db,2,NOW+10,cloud_usage.Usage(scripted.USAGE,{},cost_micros=2),"completed")
            self.price(db,"turn:3",3)
            obj,=cloud_learning.view(db,NOW+12)["objectives"]
            self.assertEqual((obj["reported_micros"],obj["attempts"],obj["charges"]),(6,3,3))
            self.assertEqual(obj["kinds"],dict(ordinary=2,helper=1))

    def test_upgrade_skips_cached_compute_and_unsent_queue(self):
        case=self.fixture(compute.NumericTrials)
        job=case.seed()
        case.exchange(NOW+1,job=job,output="4")
        alias=case.alias(job)
        queued=case.seed(state="queued",now=NOW+5)
        self.before_ledger(case.path)
        seeded_roster.init(case.path,NOW+6)
        with store.database(case.path,write=True) as db:
            self.assertEqual(set(org_expenses.identities(db)),{f"compute:{job}"})
            self.price(db,f"compute:{job}",200)
            for ident in (alias,queued):
                with self.assertRaises(store.Conflict):
                    self.price(db,f"compute:{ident}")

    def test_voice_with_remote_and_executed_tools_only(self):
        case=self.fixture(scripted.History)
        with store.database(case.path,write=True) as db:
            org_spoken.install(db)
            db.executemany("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,
                status,revision,remote,finished,deployment) VALUES(?,'rpc','Studio call','engineering',?,?,
                ?,1,?,?, 'prior')""",(("voice-receipt-0123456789",NOW,NOW+60,"ended","opaque",NOW+1),
                                      ("unopened-voice-0123456789",NOW,NOW+60,"interrupted","",NOW+1)))
            org_skills.install(db)
            db.executemany("""INSERT INTO org_skill_trials(skill,revision,digest,actor,phase,inputs,timings,
                ok,artifact,created) VALUES(1,1,'prior','rpc','tested','[]','[]',1,?,?)""",
                           ((str(i),NOW+i) for i in range(3)))
        self.before_ledger(case.path)
        seeded_roster.init(case.path,NOW+6)
        with store.database(case.path,write=True) as db:
            expected={"voice:1","tool:1","tool:2","tool:3"}
            self.assertEqual(set(org_expenses.identities(db)),expected)
            for ref in expected:
                self.price(db,ref,2)
            obj,=cloud_learning.view(db,NOW+12)["objectives"]
            self.assertEqual((obj["reported_micros"],obj["charges"],obj["unknown"]),(8,4,0))
