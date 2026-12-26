"""Native owner cost receipts and retained unpinned physical usage.

A fresh shared workspace always has the cost schema; historical physical
rows without original accounting pins are visible but cannot be priced or
retroactively assigned to the current objective.
"""
from unittest import TestCase

from studio import cloud_learning, org_expenses, org_outcome_costs
from studio import org_cost_sources, org_store as store
from tests import test_org_compute as compute
from tests import historical_workspace_fixture as scripted
from tests.native_pg_fixture import reopen_workspace

NOW=scripted.NOW


class RetainedUsage(TestCase):
    def fixture(self, cls):
        case=cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def prior_turn(self,db,*,key=1,actor="engineering",at=NOW+5,charged=True,status="completed",pin=False):
        counts=scripted.USAGE if charged else (None,None)
        db.execute("""INSERT INTO org_turns(id,member_id,epoch,started_at,deadline,model,status,
            sent_at,finished_at,input_tokens,output_tokens,charged) VALUES(%s,%s,1,%s,%s,'historical-fixture',%s,%s,%s,%s,%s,%s)""",
            (key,actor,at,at+60,status,at if charged else None,at,*counts,int(charged)))
        if pin:
            org_expenses.bind(db,at,f"turn:{key}","ordinary",actor)

    def cold(self, case):
        case.path=reopen_workspace(self,case.path)

    def price(self,db,ref,amount=280_000):
        data=dict(action="cost_receipt",request_id="receipt-"+ref,usage_ref=ref,cost_micros=amount)
        answer=cloud_learning.decide(db,NOW+9,data)
        self.assertEqual(cloud_learning.decide(db,NOW+10,data),answer)

    def check(self,case,amount,objective,*,failed=0,unpriced=0):
        for step in (11,12):
            self.cold(case)
            revision=case.path.revision()
            with store.database(case.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                owner=cloud_learning.view(db,NOW+step)
                aster=org_outcome_costs.oversight(db,NOW+step)
                self.assertEqual(owner["objectives"],aster["objectives"])
                obj,=owner["objectives"]
                self.assertEqual((obj["objective"],obj["attempts"],obj["charges"],
                                  obj["reported_micros"],obj["unknown"],obj["failed"]),
                                 (objective,1,1,amount,int(amount is None),failed))
                self.assertEqual((obj["inputs"],obj["outputs"]),scripted.USAGE)
                self.assertEqual(len(owner["unpriced"]),unpriced)
                self.assertNotIn("turn:1",str(aster))
            self.assertEqual(case.path.revision(),revision)

    def test_pinned_receipt_preserves_original_goal_and_idempotent_owner_price(self):
        case=self.fixture(scripted.History)
        with store.database(case.path,write=True) as db:
            original=org_expenses.current(db)
            self.prior_turn(db,pin=True)
            db.execute("UPDATE org_control SET goal='Another objective'")
        self.cold(case)
        with store.database(case.path,write=True) as db:
            waiting,=cloud_learning.view(db,NOW+7)["unpriced"]
            self.assertEqual(waiting,dict(member="engineering",kind="ordinary",usage_ref="turn:1",
                                         started=NOW+5,objective=original))
            self.price(db,"turn:1")
            with self.assertRaises(store.Conflict):
                cloud_learning.decide(db,NOW+10,dict(action="cost_receipt",request_id="different-price",
                                                       usage_ref="turn:1",cost_micros=999))
        self.check(case,280_000,original)

    def test_unpinned_historical_physical_usage_read_without_inventing_pin_or_price(self):
        case=self.fixture(scripted.History)
        with store.database(case.path,write=True) as db:
            self.prior_turn(db)
            db.execute("UPDATE org_control SET goal='Another objective'")
        self.check(case,None,"unattributed")
        with store.database(case.path,write=True) as db:
            self.assertTrue(org_expenses.installed(db))
            self.assertEqual(org_expenses.identities(db),{})
            with self.assertRaises(store.Conflict):
                self.price(db,"turn:1",0)
        self.check(case,None,"unattributed")

    def test_interrupted_pinned_usage_can_be_priced_after_stop_without_resending(self):
        case=self.fixture(scripted.History)
        with store.database(case.path,write=True) as db:
            original=org_expenses.current(db)
            self.prior_turn(db,pin=True,status="interrupted")
        self.cold(case)
        with store.database(case.path,write=True) as db:
            self.price(db,"turn:1")
            self.assertEqual(db.execute("SELECT status FROM org_turns").fetchone()[0],"interrupted")
        self.check(case,280_000,original,failed=1)

    def test_matching_zero_is_not_unknown_after_reopen(self):
        case=self.fixture(scripted.History)
        with store.database(case.path,write=True) as db:
            original=org_expenses.current(db)
            self.prior_turn(db,pin=True)
        self.check(case,None,original,unpriced=1)
        with store.database(case.path,write=True) as db:
            self.price(db,"turn:1",0)
        self.check(case,0,original)

    def test_nearby_ids_do_not_create_a_price(self):
        case=self.fixture(scripted.History)
        with store.database(case.path,write=True) as db:
            original=org_expenses.current(db)
            self.prior_turn(db,pin=True)
            for ref in ("turn:2","turn:01","turn:-1","turn:1.0","turn:1x","voice:1"):
                with self.subTest(ref=ref), self.assertRaises(store.Conflict):
                    self.price(db,ref)
            self.assertEqual(tuple(db.execute("SELECT count(*) FROM org_cost_receipts").fetchone()),(0,))
        self.check(case,None,original,unpriced=1)

    def test_never_sent_turn_cannot_receive_a_charge(self):
        case=self.fixture(scripted.History)
        with store.database(case.path,write=True) as db:
            self.prior_turn(db,charged=False,status="interrupted")
        self.cold(case)
        with store.database(case.path,write=True) as db:
            self.assertEqual(db.execute("SELECT charged FROM org_turns").fetchone()[0],0)
            with self.assertRaises(store.Conflict):
                self.price(db,"turn:1")
            self.assertEqual(org_expenses.identities(db),{})
            self.assertEqual(cloud_learning.view(db,NOW+9)["objectives"],[])

    def test_unpinned_history_and_new_pinned_turns_do_not_merge(self):
        case=self.fixture(scripted.History)
        with store.database(case.path,write=True) as db:
            self.prior_turn(db)
            db.execute("UPDATE org_control SET goal='Another objective'")
            self.prior_turn(db,key=2,at=NOW+7,pin=True)
            goal=org_expenses.current(db)
            with self.assertRaises(store.Conflict):
                self.price(db,"turn:1",10)
            self.price(db,"turn:2",35)
        self.cold(case)
        with store.database(case.path) as db:
            rows=cloud_learning.view(db,NOW+12)["objectives"]
            self.assertEqual({r["objective"]:r["reported_micros"] for r in rows},{goal:35,"unattributed":None})

    def test_explicit_routed_child_and_two_parent_calls(self):
        case=self.fixture(scripted.History)
        with store.database(case.path,write=True) as db:
            self.prior_turn(db,pin=True)
            self.prior_turn(db,key=2,at=NOW+6)
            self.prior_turn(db,key=3,at=NOW+7,pin=True)
            db.execute("""CREATE TABLE IF NOT EXISTS org_route_uses(
                turn BIGINT PRIMARY KEY REFERENCES org_turns(id),parent BIGINT NOT NULL REFERENCES org_turns(id),
                route TEXT NOT NULL,revision TEXT NOT NULL)""")
            db.execute("INSERT INTO org_route_uses VALUES(2,1,'prior-route','prior-revision')")
            org_expenses.bind(db,NOW+6,"turn:2","helper","engineering",parent_ref="turn:1")
        self.cold(case)
        with store.database(case.path,write=True) as db:
            links=list(map(tuple,db.execute("SELECT usage_ref,kind,parent_ref FROM org_cost_usage ORDER BY 1")))
            self.assertEqual(links,[("turn:1","ordinary",""),("turn:2","helper","turn:1"),("turn:3","ordinary","")])
            self.price(db,"turn:1",1)
            self.price(db,"turn:2",2)
            self.price(db,"turn:3",3)
            obj,=cloud_learning.view(db,NOW+12)["objectives"]
            self.assertEqual((obj["reported_micros"],obj["attempts"],obj["charges"]),(6,3,3))
            self.assertEqual(obj["kinds"],dict(ordinary=2,helper=1))

    def test_cached_compute_and_unsent_queue_are_not_billed(self):
        case=self.fixture(compute.NumericTrials)
        job=case.seed()
        with store.database(case.path,write=True) as db:
            org_expenses.bind(db,NOW,f"compute:{job}","compute",compute.ACTOR)
        case.exchange(NOW+1,job=job,output="4")
        alias=case.alias(job)
        queued=case.seed(state="queued",now=NOW+5)
        self.cold(case)
        with store.database(case.path,write=True) as db:
            refs=org_expenses.identities(db)
            self.assertEqual(set(refs),{f"compute:{job}"})
            self.assertEqual({ref for ref,_,_,_ in org_cost_sources.measured(db,NOW+6,refs)},{f"compute:{job}"})
            self.price(db,f"compute:{job}",200)
            for ident in (alias,queued):
                with self.assertRaises(store.Conflict):
                    self.price(db,f"compute:{ident}")

    def test_only_opened_voice_and_explicitly_pinned_tool_receipts_can_be_priced(self):
        case=self.fixture(scripted.History)
        with store.database(case.path,write=True) as db:
            db.executemany("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,
                status,revision,remote,finished,deployment) VALUES(%s,'rpc','Studio call','engineering',%s,%s,
                %s,1,%s,%s,'prior')""",(("voice-receipt-0123456789",NOW,NOW+60,"ended","opaque",NOW+1),
                                      ("unopened-voice-0123456789",NOW,NOW+60,"interrupted","",NOW+1)))
            voice=db.execute("SELECT id FROM org_calls WHERE remote='opaque'").fetchone()[0]
            unopened=db.execute("SELECT id FROM org_calls WHERE remote=''").fetchone()[0]
            voice_ref=f"voice:{voice}"
            org_expenses.bind(db,NOW,voice_ref,"voice","rpc")
            # Tool executions are reproducible local receipts, not invented model charges.
            from tests.test_org_economy import tool, run
            ident=tool(db,"auxpow","native_receipt",["max"])
            trial=run(db,ident)
            tool_ref=f"tool:{trial}"
            self.assertIn(tool_ref,org_expenses.identities(db))
        self.cold(case)
        with store.database(case.path,write=True) as db:
            expected={voice_ref,tool_ref}
            self.assertTrue(expected <= set(org_expenses.identities(db)))
            for ref in expected:
                self.price(db,ref,2)
            with self.assertRaises(store.Conflict):
                self.price(db,f"voice:{unopened}",2)
            self.assertFalse(db.execute("SELECT 1 FROM org_cost_receipts WHERE charge_ref=%s",(f"voice:{unopened}",)).fetchone())
