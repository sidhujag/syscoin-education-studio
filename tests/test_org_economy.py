"""Scripted members, fresh SQLite workspaces and local measurements only."""
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import (org_economy as eco, org_runtime, org_skill_comparison as checks, org_skill_ops as ops,
                    org_skills as skills, org_store as store)
from tests.test_org_skills import apply, NOW, PUBLIC


def tool(db,author,name,steps,field="source_words"):
    reviewer = store.member(db,author)["parent_id"] or "engineering"
    data = [3,7,14]
    proposal = apply(db,author,action="propose",name=name,intent="Measured source word comparison",
                     field=field,steps=steps,example=data,expected=ops.run(steps,data))
    if "awaits" not in proposal:
        raise AssertionError(proposal)
    ident = db.execute("SELECT max(id) FROM org_skills").fetchone()[0]
    other = [2,10,11,16]
    checked = apply(db,reviewer,action="test",id=ident,revision=1,example=other,expected=ops.run(steps,other))
    if "passed" not in checked:
        raise AssertionError(checked)
    skills.adopt(db,reviewer,NOW,ident,1,"promote","Independent arithmetic check.")
    return ident


def run(db,ident,actor="rpc",*,refs=PUBLIC,turn=0,call_id="",now=NOW):
    skills.call(db,actor,now,ident,1,refs,turn=turn,call_id=call_id)
    return db.execute("""SELECT max(id) FROM org_skill_trials WHERE phase='run' AND actor=? AND skill=?""",
                      (actor,ident)).fetchone()[0]


def clock(steps,values):
    # Synthetic clock only. The actual pipelines and independent checks still execute.
    ops.run(steps,values)
    return checks.BATCH*{4:100,3:80,2:60,1:50}[len(steps)]


def adopt(db,ident,actor="rpc",*,objective="max",now=NOW,refs=PUBLIC):
    ident = run(db,ident,actor,now=now,refs=refs)
    return eco.adopt(db,actor,now,ident,objective,"Used this comparison in the report.")


def allocate(db,contribution,now=NOW,replace=0):
    return eco.allocate(db,"coordinator",now,contribution["id"],"A due follow-up needs attention.",
                        revision=eco.revision(db),replace=replace)


def turn(db,actor,now=NOW):
    return org_runtime._reserve(db,store.settings(db),actor,now,slot="Org worker 1")[0]


class Economy(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()))/"example.db"
        for target in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            self.enterContext(patch(target,side_effect=AssertionError("No live calls.")))
        store.init(self.path,NOW)
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1,budget=8")
            self.old = tool(db,"auxpow","original",["sort","sort","sort","max"])
            self.faster = tool(db,"protocol-research","quicker",["sort","sort","max"])
            self.best = tool(db,"operations","winner",["sort","max"])

    def test_scripted_twenty_percent_optimization_competition_and_rollback(self):
        with store.database(self.path,write=True) as db,patch.object(checks,"_timed",clock):
            original = adopt(db,self.old)
            self.assertEqual((original["status"],original["outcome"]),("active","adopted"))
            self.assertIsNone(original["saved_percent"])
            improved = adopt(db,self.faster)
            self.assertEqual(improved["baseline"],original["id"])
            self.assertEqual((improved["passed"],improved["baseline_passed"]),(6,6))
            self.assertEqual((improved["candidate_ns"],improved["baseline_ns"]),(80,100))
            self.assertEqual(improved["saved_percent"],20)
            self.assertEqual(improved["faster_pairs"],9)
            self.assertIsNone(improved["saved_cents"])
            self.assertEqual(eco.summary(db,"auxpow",NOW)["earned"],0)
            self.assertEqual(eco.summary(db,"protocol-research",NOW)["earned"],1)
            third = adopt(db,self.best)
            self.assertEqual(third["baseline"],improved["id"])
            self.assertEqual(third["saved_percent"],25)
            self.assertEqual(eco.summary(db,"operations",NOW)["earned"],1)
            self.assertEqual(eco.team(db,NOW,"engineering")["earned"],1)
            self.assertEqual(sum(item["earned"] for item in eco.evidence(db,NOW)),1)
        with store.database(self.path,write=True) as db:
            skills.adopt(db,"engineering-team",NOW,3,1,"rollback","Withdraw the newest comparison.")
            self.assertTrue(eco.receipt(db,NOW,improved["id"])["earned"])
            self.assertEqual(eco.receipt(db,NOW,third["id"])["status"],"invalidated")
            self.assertEqual(eco.summary(db,"operations",NOW)["earned"],0)
            self.assertEqual(eco.summary(db,"protocol-research",NOW)["reputation"],1)
            self.assertEqual(eco.team(db,NOW,"engineering")["earned"],1)

    def test_real_clock_measures_equivalent_work_and_never_converts_time_to_cash(self):
        with store.database(self.path,write=True) as db:
            initial = adopt(db,self.old)
            result = adopt(db,self.best)
            self.assertEqual(result["baseline"],initial["id"])
            self.assertTrue(result["quality"])
            pairs = result["pairs_ns"]
            self.assertEqual(len(pairs),9)
            self.assertTrue(all(a>0 and b>0 for a,b in pairs))
            speed = median(100*(a-b)/a for a,b in pairs)
            self.assertEqual(result["saved_percent"],round(speed,3))
            self.assertIsNone(result["saved_cents"])
            self.assertEqual(result["earned"],bool(speed>=10 and result["faster_pairs"]>=7))
            self.assertEqual(len(eco.evidence(db,NOW)),2)

    def test_replay_clone_and_duplicated_claim_never_mint_another_credit(self):
        with store.database(self.path,write=True) as db:
            use = run(db,self.old,turn=14,call_id="fc_1")
            original = eco.adopt(db,"rpc",NOW,use,"max","Read the result.")
            self.assertEqual(use,run(db,self.old,turn=14,call_id="fc_1"))
            self.assertEqual(eco.adopt(db,"rpc",NOW,use,"max","Repeated."),original)
            self.assertEqual(adopt(db,self.old),original)
            clone = tool(db,"operations","duplicate",["sort","sort","sort","max"])
            self.assertEqual(adopt(db,clone),original)
            self.assertEqual(eco.team(db,NOW,"engineering")["earned"],1)
            self.assertEqual(eco.summary(db,"operations",NOW)["earned"],0)
            self.assertEqual(len(eco.evidence(db,NOW)),1)
            with self.assertRaises(ValueError):
                eco.adopt(db,"rpc",NOW,use,"mean","Changed target.")
            second = adopt(db,self.old,"operations")
            self.assertNotEqual(second["id"],original["id"])
            self.assertEqual(eco.summary(db,"auxpow",NOW)["reputation"],2)

    def test_self_credit_review_credit_and_wrong_user_rejected(self):
        with store.database(self.path,write=True) as db:
            for actor in ("auxpow","protocol"):
                with self.assertRaises(ValueError):
                    adopt(db,self.old,actor)
            ident = run(db,self.old)
            for actor in ("operations","marketing","engineering"):
                with self.assertRaises(ValueError):
                    eco.adopt(db,actor,NOW,ident,"max","Wrong use.")
            with self.assertRaises(ValueError):
                eco.adopt(db,"rpc",NOW,1,"max","An author example.")
            self.assertEqual(eco.evidence(db,NOW),[])
            self.assertEqual(eco.team(db,NOW,"engineering")["earned"],0)

    def test_held_out_quality_blocks_lucky_real_case_and_keeps_negative(self):
        with store.database(self.path,write=True) as db:
            # For two sources, largest adjacent difference equals spread.
            # The independent larger cases distinguish those objectives.
            ident = tool(db,"operations","not_a_spread",["delta","absolute","max"])
            trial = run(db,ident)
            data = skills.trial(db,"rpc",trial)
            self.assertEqual(data["observed"],max(data["inputs"])-min(data["inputs"]))
            receipt = eco.adopt(db,"rpc",NOW,trial,"spread","Compare overall spread.")
            self.assertEqual(receipt["outcome"],"quality_failed")
            self.assertLess(receipt["passed"],receipt["checks"])
            self.assertFalse(receipt["earned"])
            self.assertEqual(eco.recent(db,"operations",NOW)[0]["status"],"negative")
            with self.assertRaises(ValueError):
                allocate(db,receipt)

    def test_slower_and_unknown_are_negative_and_preserve_the_current_tool(self):
        with store.database(self.path,write=True) as db:
            original = adopt(db,self.best)
            with patch.object(checks,"_timed",clock):
                negative = adopt(db,self.faster)
            self.assertEqual(negative["outcome"],"no_improvement")
            self.assertLess(negative["saved_percent"],0)
            with patch.object(checks,"_timed",return_value=0):
                unknown = adopt(db,self.old)
            self.assertEqual(unknown["outcome"],"unknown")
            self.assertIsNone(unknown["saved_percent"])
            self.assertTrue(eco.receipt(db,NOW,original["id"])["earned"])
            self.assertEqual(eco.overview(db,NOW)["capacity"]["free"],2)

    def test_withdrawal_removes_priority_and_prevents_retry_credit(self):
        with store.database(self.path,write=True) as db:
            c = adopt(db,self.old)
            allocate(db,c)
            self.assertEqual(eco.preferred(db,NOW,["operations","auxpow"],1),"auxpow")
            with self.assertRaises(ValueError):
                eco.withdraw(db,"operations",NOW,c["id"],"Different agent.")
            eco.withdraw(db,"rpc",NOW,c["id"],"Unhelpful after all.")
            self.assertIsNone(eco.preferred(db,NOW,["operations","auxpow"],1))
            self.assertEqual(eco.summary(db,"auxpow",NOW)["reputation"],0)
            self.assertEqual(adopt(db,self.old)["status"],"withdrawn")
            self.assertFalse(eco.overview(db,NOW)["allocations"])
            self.assertNotIn("pairs_ns",eco.receipt(db,NOW,c["id"]))

    def test_tampered_or_retired_inputs_cannot_back_a_priority(self):
        with store.database(self.path,write=True) as db:
            c = adopt(db,self.old)
            allocate(db,c)
            db.execute("UPDATE org_skill_trials SET observed=observed+1 WHERE id=?",(c["trial_id"],))
            self.assertEqual(eco.receipt(db,NOW,c["id"])["status"],"invalidated")
            self.assertFalse(eco.overview(db,NOW)["allocations"])
            next_use = adopt(db,self.best)
            self.assertTrue(next_use["earned"])
            db.execute("UPDATE org_members SET active=0,retired_at=? WHERE id='rpc'",(NOW,))
            self.assertEqual(eco.receipt(db,NOW,next_use["id"])["status"],"invalidated")

    def test_only_aster_can_resolve_a_conflict_at_the_cap_with_current_evidence(self):
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET budget=4")
            first = adopt(db,self.old)
            second = adopt(db,self.best,"auxpow")
            rev = eco.revision(db)
            with self.assertRaises(ValueError):
                eco.allocate(db,"engineering",NOW,first["id"],"Not Aster.",revision=rev)
            grant = allocate(db,first)
            with self.assertRaises(ValueError):
                allocate(db,second)
            with self.assertRaises(ValueError):
                eco.allocate(db,"coordinator",NOW,second["id"],"Stale choice.",revision=rev,replace=grant)
            self.assertEqual(eco.preferred(db,NOW,["rpc","operations","auxpow"],1),"auxpow")
            moved = allocate(db,second,replace=grant)
            self.assertEqual(eco.preferred(db,NOW,["rpc","auxpow","operations"],1),"operations")
            self.assertIsNone(eco.preferred(db,NOW,["operations","rpc"],1))
            self.assertIsNone(eco.preferred(db,NOW,["rpc","auxpow"],1))
            self.assertIsNone(eco.preferred(db,NOW,["rpc","operations"],0))
            eco.release(db,"coordinator",NOW,moved,"Another blocker.",revision=eco.revision(db))
            self.assertEqual(eco.overview(db,NOW)["capacity"]["free"],1)
            self.assertEqual(store.settings(db)["budget"],4)
            self.assertEqual(org_runtime.allowance(db,NOW)["calls"],0)

    def test_consumed_priority_cannot_be_spent_again_even_after_transfer_rollback_or_restart(self):
        with store.database(self.path,write=True) as db,patch.object(checks,"_timed",clock):
            initial = adopt(db,self.old)
            allocate(db,initial)
            ticket = turn(db,"auxpow")
            self.assertFalse(eco.consume(db,"rpc",NOW,ticket))
            self.assertTrue(eco.consume(db,"auxpow",NOW,ticket))
            self.assertFalse(eco.consume(db,"auxpow",NOW,ticket))
            db.execute("UPDATE org_turns SET charged=1,status='completed',sent_at=?,finished_at=? WHERE id=?",
                       (NOW,NOW+1,ticket))
            new = adopt(db,self.best)
            self.assertTrue(new["earned"] and new["spent"])
            with self.assertRaises(ValueError):
                allocate(db,new)
            skills.adopt(db,"engineering-team",NOW,3,1,"rollback","Undo replacement.")
        with store.database(self.path,write=True) as db:
            self.assertEqual(eco.summary(db,"auxpow",NOW)["available"],0)
            self.assertEqual(eco.overview(db,NOW)["capacity"]["used"],1)
            self.assertEqual(eco.overview(db,NOW+store.DAY)["capacity"]["used"],0)
            with self.assertRaises(ValueError):
                allocate(db,initial,now=NOW+store.DAY)
            self.assertEqual(db.execute("SELECT count(*) FROM org_priority_debits").fetchone()[0],1)

    def test_unspent_release_and_stop_expiry_reserve(self):
        with store.database(self.path,write=True) as db:
            grant = allocate(db,adopt(db,self.old))
            ticket = turn(db,"auxpow")
            self.assertTrue(eco.consume(db,"auxpow",NOW,ticket))
            self.assertFalse(eco.overview(db,NOW)["allocations"])
            db.execute("UPDATE org_turns SET status='interrupted',finished_at=? WHERE id=?",(NOW,ticket))
            self.assertEqual(eco.overview(db,NOW)["allocations"][0]["id"],grant)
            self.assertFalse(eco.overview(db,NOW+store.DAY)["allocations"])
            db.execute("UPDATE org_control SET reserve=8")
            self.assertIsNone(eco.preferred(db,NOW,["rpc","auxpow"],1))
            db.execute("UPDATE org_control SET enabled=0,reserve=0,epoch=epoch+1")
            self.assertIsNone(eco.preferred(db,NOW,["rpc","auxpow"],1))
            db.execute("UPDATE org_control SET enabled=1")
            self.assertIsNone(eco.preferred(db,NOW,["rpc","auxpow"],1))

    def test_agent_offer_adoption_grant_and_scope(self):
        with store.database(self.path,write=True) as db:
            trial = run(db,self.old)
            def choose(actor,action,ident,objective=""):
                who = store.member(db,actor)
                context,schema = {},{"properties":{}}
                eco.offer(db,who,context,schema,NOW)
                self.assertNotIn("inputs",json.dumps(context))
                proposal = dict(action=action,id=ident,objective=objective,reason="A useful checked result.",replace=0)
                return eco.apply(db,who,context,{"economy":proposal},NOW)
            self.assertIn("Adopted",choose("rpc","adopt",trial,"max"))
            self.assertIn("held",choose("auxpow","allocate",1))
            self.assertIn("allocated",choose("coordinator","allocate",1))
            self.assertIn("withdrawn",choose("rpc","withdraw",1))
            self.assertEqual(eco.offer(db,store.member(db,"rpc"),dict(simulation=True),{},NOW),"")

    def test_restored_tool_keeps_its_reputation_but_needs_a_new_grant(self):
        with store.database(self.path,write=True) as db,patch.object(checks,"_timed",clock):
            first = adopt(db,self.old)
            allocate(db,first)
            adopt(db,self.best)
            self.assertEqual(eco.overview(db,NOW)["allocations"],[])
            skills.adopt(db,"engineering-team",NOW,3,1,"rollback","Retry the original.")
            self.assertEqual(eco.overview(db,NOW)["allocations"],[])
            self.assertEqual(eco.summary(db,"auxpow",NOW)["available"],1)
            allocate(db,first)
            self.assertEqual(eco.summary(db,"auxpow",NOW)["allocated"],1)

    def test_two_per_author_and_rolling_headroom_defend_stale_caller(self):
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET budget=20,reserve=4")
            for actor in ("rpc","operations"):
                allocate(db,adopt(db,self.old,actor))
            third = adopt(db,self.old,"protocol-research")
            self.assertEqual(eco.overview(db,NOW)["capacity"]["free"],2)
            with self.assertRaises(ValueError):
                allocate(db,third)
            self.assertEqual(eco.summary(db,"auxpow",NOW)["reputation"],3)
            for _ in range(16):
                ticket = turn(db,"rpc")
                db.execute("UPDATE org_turns SET charged=1,status='completed',sent_at=?,finished_at=? WHERE id=?",
                           (NOW,NOW+1,ticket))
            self.assertIsNone(eco.preferred(db,NOW,["rpc","auxpow"],1))
            self.assertFalse(eco.consume(db,"auxpow",NOW,turn(db,"auxpow")))
            self.assertEqual(eco.overview(db,NOW)["capacity"]["used"],0)

    def test_inconsistent_timings_or_invalid_metric_do_not_transfer_a_credit(self):
        with store.database(self.path,write=True) as db:
            original = adopt(db,self.old)
            noisy = [[6400,5120]]*6+[[6400,9600]]*3
            with patch.object(checks,"_paired",return_value=noisy):
                contender = adopt(db,self.faster)
            self.assertEqual(contender["saved_percent"],20)
            self.assertEqual(contender["faster_pairs"],6)
            self.assertFalse(contender["earned"])
            self.assertTrue(eco.receipt(db,NOW,original["id"])["earned"])
            with self.assertRaises(ValueError):
                adopt(db,self.best,objective="claimed_cost")
            self.assertEqual(len(eco.evidence(db,NOW)),2)

    def test_forged_fields_cannot_supply_costs_or_claims(self):
        with store.database(self.path,write=True) as db:
            trial = run(db,self.old)
            who = store.member(db,"rpc")
            context = {}
            eco.offer(db,who,context,{"properties":{}},NOW)
            forged = dict(action="adopt",id=trial,objective="max",replace=0,reason="A use.",
                          cents=0,passed=10,saved_percent=100)
            self.assertIn("held",eco.apply(db,who,context,{"economy":forged},NOW))
            self.assertFalse(eco.evidence(db,NOW))

    def test_live_compute_withdrawal_removes_credit_and_preference(self):
        from studio import org_compute, org_fleet, org_knowledge
        if not hasattr(org_compute,"evidence"):
            self.skipTest("The lookup-v1 worker is not included in this build.")
        with store.database(self.path,write=True) as db:
            ident = tool(db,"operations","bench_peak",["max"],field="lookup_speedup")
            org_fleet.sample(db,"fixture",1,"Fixture CPU",NOW,{},offer=True)
            who = store.member(db,"rpc")
            ctx = {}
            org_compute.attach(db,who,NOW,ctx,dict(required=[],properties={}))
            job = org_compute.stage(db,who,1,NOW,ctx,dict(action="cpu",program="lookup-v1",job=0,
                  purpose="Study local batch lookup performance",seed=42,inputs=[3],fresh=True))
            task = org_compute.exchange(db,NOW,"fixture","cpu",{})
            self.assertEqual(task["job"],job)
            numbers = [42,4096,256,7660639,7660639,3,12,0,1]+[4,2]*5
            org_compute.exchange(db,NOW+1,"fixture","cpu",dict(job=job,output=json.dumps(numbers)))
            contribution = adopt(db,ident,now=NOW+2,refs=[str(job)])
            self.assertTrue(contribution["earned"])
            allocate(db,contribution,now=NOW+2)
            self.assertEqual(eco.preferred(db,NOW+3,["rpc","operations"],1),"operations")
            note = db.execute("SELECT note FROM org_compute WHERE id=?",(job,)).fetchone()[0]
            org_knowledge.withdraw(db,note,now=NOW+4)
            self.assertIsNone(eco.preferred(db,NOW+5,["rpc","operations"],1))
            self.assertEqual(eco.summary(db,"operations",NOW+5)["reputation"],0)
            self.assertEqual(eco.receipt(db,NOW+5,contribution["id"])["status"],"invalidated")
