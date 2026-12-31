"""Native owner cost receipts and retained unpinned physical usage.

A fresh shared workspace always has the cost schema; historical physical
rows without original accounting pins are visible but cannot be priced or
retroactively assigned to the current objective.
"""
from unittest import TestCase

from studio import cloud_learning, org_expenses, org_outcome_costs
from studio import org_cost_sources, org_store as store
from tests import historical_workspace_fixture as scripted
from tests.native_pg_fixture import reopen_workspace

NOW=scripted.NOW


def voice_usage(db, at, *, opened=True):
    """Record a synthetic call with its original native expense pin if it opened."""
    remote="opaque" if opened else ""
    call=db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,
        status,revision,remote,finished,deployment) VALUES(%s,'rpc','Studio call','engineering',%s,%s,
        %s,1,%s,%s,'prior') RETURNING id""",(f"voice-{at}-{opened}",at,at+60,
        "ended" if opened else "interrupted",remote,at+1)).fetchone()[0]
    ref=f"voice:{call}"
    if opened:
        org_expenses.bind(db,at,ref,"voice","rpc")
    return ref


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

    def test_manual_receipt_prices_only_the_exact_physical_attempt(self):
        from tests.native_pg_metrics import measure_reads
        case=self.fixture(scripted.History)
        now=NOW+20
        count=12000
        with store.database(case.path,write=True) as db:
            self.prior_turn(db,key=50000,pin=True)
            self.prior_turn(db,key=50001,at=NOW+6)
            db.execute("""CREATE TABLE IF NOT EXISTS org_route_uses(
                turn BIGINT PRIMARY KEY REFERENCES org_turns(id),parent BIGINT NOT NULL REFERENCES org_turns(id),
                route TEXT NOT NULL,revision TEXT NOT NULL)""")
            db.execute("INSERT INTO org_route_uses VALUES(50001,50000,'prior-route','prior-revision')")
            org_expenses.bind(db,NOW+6,"turn:50001","helper","engineering",parent_ref="turn:50000")
            self.prior_turn(db,key=50002,charged=False,status="interrupted",pin=True)
            self.prior_turn(db,key=50003,status="working",pin=True)
            self.prior_turn(db,key=50004,status="interrupted")
            voice=voice_usage(db,NOW)
            unopened=voice_usage(db,NOW+1,opened=False)
            org_expenses.bind(db,NOW+1,unopened,"voice","rpc")
            pending=voice_usage(db,NOW+2)
            expired=voice_usage(db,NOW+3)
            priced=voice_usage(db,NOW+4)
            org_expenses.settle(db,NOW+4,priced,0)
            db.execute("""UPDATE org_calls SET status='live',finished=NULL,last_ping=%s,expires=%s
                WHERE id=%s""",(now,now+60,int(pending.split(":")[1])))
            db.execute("""UPDATE org_calls SET status='live',finished=NULL,last_ping=%s,expires=%s
                WHERE id=%s""",(now-120,now,int(expired.split(":")[1])))
            goal=org_expenses.current(db)
            # Imported native history, including the physical response ledger.
            db.execute("""INSERT INTO org_turns(id,member_id,epoch,started_at,deadline,model,status,
                    sent_at,finished_at,input_tokens,output_tokens,charged)
                SELECT i+10000,'engineering',1,%s-i,%s-i,'prior-fixture','completed',
                    %s-i,%s-i,23,14,1 FROM generate_series(1,%s) i""",(NOW,NOW+60,NOW,NOW+1,count))
            db.execute("""INSERT INTO org_calls(id,ticket,actor,channel,sector,start,expires,
                    status,revision,remote,finished,deployment,live_seconds,usage_final)
                SELECT i+10000,'archive-call-'||i,'rpc','Studio call','engineering',%s-i,%s-i,
                    'ended',1,'opaque',%s-i,'prior',25,1 FROM generate_series(1,%s) i""",(NOW,NOW+60,NOW+1,count))
            db.execute("""INSERT INTO org_voice_usage
                SELECT c.id,'retained-'||r,r*2,r,0 FROM org_calls c CROSS JOIN generate_series(1,2) r
                WHERE c.id BETWEEN 10001 AND %s""",(10000+count,))
            db.execute("""INSERT INTO org_cost_usage(usage_ref,objective,kind,actor,charge_ref,started,state)
                SELECT 'turn:'||id,%s,'ordinary',member_id,'turn:'||id,started_at,'native'
                FROM org_turns WHERE id BETWEEN 10001 AND %s
                UNION ALL
                SELECT 'voice:'||id,%s,'voice',actor,'voice:'||id,start,'native'
                FROM org_calls WHERE id BETWEEN 10001 AND %s""",(goal,10000+count,goal,10000+count))
            db.execute("ANALYZE")

            def selected(ref,accepted,amount=0):
                data=dict(action="cost_receipt",usage_ref=ref,cost_micros=amount)
                with db.transaction(force_rollback=True), measure_reads() as work:
                    if accepted:
                        self.assertEqual(org_cost_sources.confirm(db,now,data),
                                         dict(usage_ref=ref,cost_micros=amount))
                        self.assertEqual(db.execute("SELECT cost_micros FROM org_cost_receipts WHERE charge_ref=%s",
                                                    (ref,)).fetchone()[0],amount)
                    else:
                        with self.assertRaises(store.Conflict):
                            org_cost_sources.confirm(db,now,data)
                self.assertLess(work.blocks,128)

            for ref,amount in ((voice,0),(expired,5),("turn:50000",19),("turn:50001",23)):
                selected(ref,True,amount)
            for ref in (unopened,pending,priced,"turn:50002","turn:50003","turn:50004",
                        "turn:500001","turn:050001","turn:50001.0","voice:0001","voice:1x",
                        "operation:1","turn:"+("9"*40),"voice:\0","voice:\ud800","voice:１",
                        "turn:+50001","voice:9223372036854775808",[],{}):
                with self.subTest(ref=ref):
                    selected(ref,False)

            # A genuine owner decision still commits once, including zero.
            self.price(db,voice,0)
            self.price(db,"turn:50001",23)
            with self.assertRaises(store.Conflict):
                cloud_learning.decide(db,now,dict(action="cost_receipt",request_id="different-amount",
                    usage_ref="turn:50001",cost_micros=24))
        self.cold(case)
        with store.database(case.path) as db:
            self.assertEqual(dict(db.execute("SELECT charge_ref,cost_micros FROM org_cost_receipts")),
                             {priced:0,voice:0,"turn:50001":23})
            self.assertEqual(org_expenses.identities(db)["turn:50001"][:3],(goal,"helper",23))
        case.request.assert_not_called()

    def test_only_opened_voice_receipts_can_be_priced(self):
        case=self.fixture(scripted.History)
        with store.database(case.path,write=True) as db:
            voice_ref=voice_usage(db,NOW)
            unopened=voice_usage(db,NOW,opened=False)
            self.assertIn(voice_ref,org_expenses.identities(db))
        self.cold(case)
        with store.database(case.path,write=True) as db:
            self.assertIn(voice_ref,org_expenses.identities(db))
            self.price(db,voice_ref,2)
            with self.assertRaises(store.Conflict):
                self.price(db,unopened,2)
            self.assertFalse(db.execute("SELECT 1 FROM org_cost_receipts WHERE charge_ref=%s",(unopened,)).fetchone())
