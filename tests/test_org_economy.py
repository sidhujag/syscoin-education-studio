"""Scripted members, disposable native PostgreSQL and local measurements only."""
import json
from statistics import median
from unittest import TestCase
from unittest.mock import patch

from studio import org_economy as eco, org_skills as skills, org_store as store
from tests import numeric_history as history
from tests import numeric_comparison as checks
from tests.test_org_skills import apply, NOW, lookup_refs
from tests import seeded_roster


def tool(db,author,name,steps,field="lookup_speedup"):
    reviewer = store.member(db,author)["parent_id"] or "engineering"
    data = [3,7,14]
    proposal = apply(db,author,action="propose",name=name,intent="Measured lookup speedup comparison",
                     field=field,steps=steps,example=data,expected=history.run(steps,data))
    if "awaits" not in proposal:
        raise AssertionError(proposal)
    ident = db.execute("SELECT max(id) FROM org_skills").fetchone()[0]
    other = [2,10,11,16]
    checked = apply(db,reviewer,action="test",id=ident,revision=1,example=other,expected=history.run(steps,other))
    if "passed" not in checked:
        raise AssertionError(checked)
    history.adopt(db,reviewer,NOW,ident,1,"promote","Independent arithmetic check.")
    return ident


def run(db,ident,actor="rpc",*,refs=None,turn=0,call_id="",now=NOW):
    history.call(db,actor,now,ident,1,lookup_refs(db,actor) if refs is None else refs,turn=turn,call_id=call_id)
    return db.execute("""SELECT max(id) FROM org_skill_trials WHERE phase='run' AND actor=%s AND skill=%s""",
                      (actor,ident)).fetchone()[0]


def clock(steps,values):
    # Synthetic clock only. The actual pipelines and independent checks still execute.
    history.run(steps,values)
    return checks.BATCH*{4:100,3:80,2:60,1:50}[len(steps)]


def adopt(db,ident,actor="rpc",*,objective="max",now=NOW,refs=None):
    ident = run(db,ident,actor,now=now,refs=refs)
    return history.adopt_use(db,actor,now,ident,objective,"Used this comparison in the report.")


def allocate(db,contribution,now=NOW,replace=0):
    return eco.allocate(db,"coordinator",now,contribution["id"],"A due follow-up needs attention.",
                        revision=eco.revision(db),replace=replace)



class Economy(TestCase):
    def setUp(self):
        self.path=seeded_roster.init(self,NOW)
        for target in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            self.enterContext(patch(target,side_effect=AssertionError("No live calls.")))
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
            history.adopt(db,"engineering-team",NOW,3,1,"rollback","Withdraw the newest comparison.")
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
            original = history.adopt_use(db,"rpc",NOW,use,"max","Read the result.")
            self.assertEqual(use,run(db,self.old,turn=14,call_id="fc_1"))
            self.assertEqual(history.adopt_use(db,"rpc",NOW,use,"max","Repeated."),original)
            self.assertEqual(adopt(db,self.old),original)
            clone = tool(db,"operations","duplicate",["sort","sort","sort","max"])
            self.assertEqual(adopt(db,clone),original)
            self.assertEqual(eco.team(db,NOW,"engineering")["earned"],1)
            self.assertEqual(eco.summary(db,"operations",NOW)["earned"],0)
            self.assertEqual(len(eco.evidence(db,NOW)),1)
            with self.assertRaises(ValueError):
                history.adopt_use(db,"rpc",NOW,use,"mean","Changed target.")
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
                    history.adopt_use(db,actor,NOW,ident,"max","Wrong use.")
            with self.assertRaises(ValueError):
                history.adopt_use(db,"rpc",NOW,1,"max","An author example.")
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
            receipt = history.adopt_use(db,"rpc",NOW,trial,"spread","Compare overall spread.")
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

    def test_withdrawal_removes_priority_receipt_and_prevents_retry_credit(self):
        with store.database(self.path,write=True) as db:
            c = adopt(db,self.old)
            allocate(db,c)
            self.assertEqual([(r["recipient"],r["contribution"]) for r in eco.overview(db,NOW)["allocations"]],[("auxpow",c["id"])])
            with self.assertRaises(ValueError):
                eco.withdraw(db,"operations",NOW,c["id"],"Different agent.")
            eco.withdraw(db,"rpc",NOW,c["id"],"Unhelpful after all.")
            self.assertEqual(eco.overview(db,NOW)["allocations"],[])
            self.assertEqual(eco.summary(db,"auxpow",NOW)["reputation"],0)
            self.assertEqual(adopt(db,self.old)["status"],"withdrawn")
            self.assertFalse(eco.overview(db,NOW)["allocations"])
            self.assertNotIn("pairs_ns",eco.receipt(db,NOW,c["id"]))

    def test_tampered_or_retired_inputs_cannot_back_a_priority(self):
        with store.database(self.path,write=True) as db:
            c = adopt(db,self.old)
            allocate(db,c)
            db.execute("UPDATE org_skill_trials SET observed=observed+1 WHERE id=%s",(c["trial_id"],))
            self.assertEqual(eco.receipt(db,NOW,c["id"])["status"],"invalidated")
            self.assertFalse(eco.overview(db,NOW)["allocations"])
            next_use = adopt(db,self.best)
            self.assertTrue(next_use["earned"])
            db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id='rpc'",(NOW,))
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
            self.assertEqual([(r["id"],r["recipient"],r["contribution"]) for r in eco.overview(db,NOW)["allocations"]],[(grant,"auxpow",first["id"])])
            moved = allocate(db,second,replace=grant)
            self.assertEqual([(r["id"],r["recipient"],r["contribution"]) for r in eco.overview(db,NOW)["allocations"]],[(moved,"operations",second["id"])])
            eco.release(db,"coordinator",NOW,moved,"Another blocker.",revision=eco.revision(db))
            self.assertEqual(eco.overview(db,NOW)["capacity"]["free"],1)
            self.assertEqual(store.settings(db)["budget"],4)
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns WHERE charged=1 AND sent_at>%s",(NOW-store.DAY,)).fetchone()[0],0)

    def test_archived_adoption_receipt_grant_and_scope(self):
        with store.database(self.path,write=True) as db:
            trial = run(db,self.old)
            db.execute("INSERT INTO org_reading(member_id) VALUES('rpc')")
            with self.assertRaises(ValueError):
                history.adopt_use(db,"rpc",NOW,trial,"max","Simulated participant.")
            db.execute("DELETE FROM org_reading WHERE member_id='rpc'")
            receipt = history.adopt_use(db,"rpc",NOW,trial,"max","A useful checked result.")
            self.assertEqual(receipt["outcome"],"adopted")
            self.assertNotIn('"inputs"',json.dumps([receipt,eco.overview(db,NOW),eco.recent(db,"rpc",NOW)]))
            with self.assertRaises(ValueError):
                eco.allocate(db,"auxpow",NOW,receipt["id"],"Not the coordinator.",revision=eco.revision(db))
            grant=allocate(db,receipt)
            self.assertEqual([r["id"] for r in eco.overview(db,NOW)["allocations"]],[grant])
            withdrawn=eco.withdraw(db,"rpc",NOW,receipt["id"],"No longer useful.")
            self.assertEqual(withdrawn["status"],"withdrawn")
            self.assertFalse(eco.overview(db,NOW)["allocations"])

    def test_restored_tool_keeps_its_reputation_but_needs_a_new_grant(self):
        with store.database(self.path,write=True) as db,patch.object(checks,"_timed",clock):
            first = adopt(db,self.old)
            allocate(db,first)
            adopt(db,self.best)
            self.assertEqual(eco.overview(db,NOW)["allocations"],[])
            history.adopt(db,"engineering-team",NOW,3,1,"rollback","Retry the original.")
            self.assertEqual(eco.overview(db,NOW)["allocations"],[])
            self.assertEqual(eco.summary(db,"auxpow",NOW)["available"],1)
            allocate(db,first)
            self.assertEqual(eco.summary(db,"auxpow",NOW)["allocated"],1)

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
        from studio import cloud_learning, organization
        with store.database(self.path,write=True) as db:
            trial = run(db,self.old)
            forged = dict(action="economy",id=trial,objective="max",replace=0,reason="A use.",
                          cents=0,passed=10,saved_percent=100,request_id="forged-credit")
            count=db.execute("SELECT count(*) FROM org_receipts").fetchone()[0]
            # No live owner action dispatches a retired model credit choice.
            with self.assertRaisesRegex(ValueError,"Choose one owner decision"):
                cloud_learning.decide(db,NOW,forged)
            with self.assertRaisesRegex(ValueError,"Unknown owner action"):
                organization._modify(db,store.settings(db),forged,NOW)
            self.assertEqual(db.execute("SELECT count(*) FROM org_receipts").fetchone()[0],count)
            self.assertFalse(eco.evidence(db,NOW))
            # Historical offline measurement derives its proof and cost
            # from the exact run, not arbitrary reported fields.
            result=history.adopt_use(db,"rpc",NOW,trial,"max","A useful checked result.")
            self.assertEqual(result["passed"],6)
            self.assertEqual(result["checks"],6)
            self.assertIsNone(result["saved_cents"])
            self.assertIsNone(result["saved_percent"])

    def benchmark(self,db,at,turn_id):
        from hashlib import sha256
        from studio import org_benchmark, org_compute, org_expenses
        program=org_benchmark.source(42)
        numbers=[42,4096,256,7660639,7660639,3,12,0,1]+[turn_id+4,2]*5
        # Reconstruct an immutable completed offline result for the current
        # evidence reader. The old hosted admission and scheduler are absent.
        measured=org_benchmark.measure(numbers,42,3)
        output=json.dumps(numbers)
        inputs=store.compact([3])
        fingerprint=sha256(store.compact(["cpu",program,42,inputs,org_benchmark.NAME]).encode()).hexdigest()
        job=db.execute("""INSERT INTO org_compute(actor,turn,epoch,policy,created,device,purpose,program,
            fingerprint,state,worker,started,deadline,finished,output,fresh,seed,inputs,benchmark,image)
            VALUES('rpc',%s,%s,%s,%s,'cpu','Study local batch lookup performance',%s,%s,
                   'completed','fixture',%s,%s,%s,%s,1,42,%s,%s,%s) RETURNING id""",
            (turn_id,store.settings(db)["epoch"],org_compute.policy(db)["revision"],at,program,fingerprint,
             at,at+150,at+1,output,inputs,org_benchmark.NAME,"sha256:"+"0"*64)).fetchone()[0]
        who=store.member(db,"rpc")
        note=store.remember(db,at+1,"rpc","personal",who,"note",f"Compute #{job} completed",
                            "Exact archived lookup-v1 evidence.","Compute receipt")
        db.execute("UPDATE org_compute SET execution_id=id,note=%s WHERE id=%s",(note,job))
        org_expenses.bind(db,at,f"compute:{job}","compute","rpc")
        result=org_compute.evidence(db,job)
        self.assertEqual((result["execution_id"],result["samples"],result["value"],result["outcome"]),
                         (job,1,measured["value"],measured["outcome"]))
        return job

    def test_compute_receipt_withdrawal_removes_credit_and_allocation(self):
        from studio import org_compute, org_knowledge
        with store.database(self.path,write=True) as db:
            ident = tool(db,"operations","bench_peak",["max"],field="lookup_speedup")
            job = self.benchmark(db,NOW,1)
            contribution = adopt(db,ident,now=NOW+2,refs=[str(job)])
            self.assertTrue(contribution["earned"])
            allocate(db,contribution,now=NOW+2)
            self.assertEqual([(r["recipient"],r["contribution"]) for r in eco.overview(db,NOW+3)["allocations"]],[("operations",contribution["id"])])
            note = db.execute("SELECT note FROM org_compute WHERE id=%s",(job,)).fetchone()[0]
            org_knowledge.withdraw(db,note,now=NOW+4)
            self.assertEqual(eco.overview(db,NOW+5)["allocations"],[])
            self.assertEqual(eco.summary(db,"operations",NOW+5)["reputation"],0)
            self.assertEqual(eco.receipt(db,NOW+5,contribution["id"])["status"],"invalidated")
        with store.database(self.path,write=True) as db:
            fresh=self.benchmark(db,NOW+60,2)
            trial=run(db,ident,now=NOW+62,refs=[str(fresh)])
            current=skills.trial(db,"rpc",trial)
            self.assertTrue(current["active"])
            self.assertEqual(current["refs"],[str(fresh)])
            with self.assertRaises(ValueError):
                history.adopt_use(db,"rpc",NOW+63,trial,"mean","Different objective.")
            restored=history.adopt_use(db,"rpc",NOW+63,trial,"max","A new batch.")
            self.assertTrue(restored["earned"])
            self.assertFalse(restored["allocated"])
            self.assertEqual(eco.receipt(db,NOW+64,contribution["id"])["status"],"invalidated")
            self.assertEqual(history.adopt_use(db,"rpc",NOW+64,trial,"max","Replay."),restored)
            self.assertEqual(len(eco.evidence(db,NOW+64)),2)
            allocate(db,restored,now=NOW+65)
            self.assertEqual([(r["recipient"],r["contribution"]) for r in eco.overview(db,NOW+66)["allocations"]],[("operations",restored["id"])])

    def test_rollback_can_refresh_the_restored_revisions_own_evidence(self):
        from studio import org_knowledge
        with store.database(self.path,write=True) as db:
            ident=tool(db,"operations","bench_peak",["max"],field="lookup_speedup")
            first=self.benchmark(db,NOW,1)
            initial=adopt(db,ident,now=NOW+2,refs=[str(first)])
            allocate(db,initial,now=NOW+2)
            proposal=dict(action="propose",id=ident,revision=1,name="bench_peak",
                          intent="Compare local benchmark speedups",field="lookup_speedup",
                          steps=["max"],example=[2,4,9],expected=9)
            self.assertIn("awaits",apply(db,"operations",now=NOW+3,**proposal))
            self.assertIn("passed",apply(db,"engineering-team",now=NOW+4,action="test",id=ident,
                                        revision=2,example=[3,5,8],expected=8))
            history.adopt(db,"engineering-team",NOW+5,ident,2,"promote","Independent review.")
            second=self.benchmark(db,NOW+60,2)
            history.call(db,"rpc",NOW+62,ident,2,[str(second)])
            use=next(r for r in skills.recent(db,"rpc",NOW+62) if r["phase"]=="run" and r["revision"]==2)
            self.assertEqual(skills.trial(db,"rpc",use["trial_id"])["refs"],[str(second)])
            v2=history.adopt_use(db,"rpc",NOW+63,use["trial_id"],"max","New measurement.")
            self.assertTrue(v2["earned"])
            history.adopt(db,"engineering-team",NOW+65,ident,2,"rollback","Restore the prior version.")
            self.assertTrue(eco.receipt(db,NOW+66,initial["id"])["earned"])
            note=db.execute("SELECT note FROM org_compute WHERE id=%s",(first,)).fetchone()[0]
            org_knowledge.withdraw(db,note,now=NOW+67)
        with store.database(self.path,write=True) as db:
            third=self.benchmark(db,NOW+120,3)
            revised=adopt(db,ident,now=NOW+122,refs=[str(third)])
            self.assertEqual((revised["revision"],revised["earned"],revised["allocated"]),(1,True,False))
            self.assertEqual(eco.summary(db,"operations",NOW+123)["earned"],1)


class CurrentOwnerReceiptBoundary(TestCase):
    def test_retired_economy_action_cannot_forge_owner_credit_or_receipt(self):
        from studio import cloud_learning, organization
        from tests.native_pg_fixture import native_workspace
        path=self.enterContext(native_workspace("demo",now=NOW))
        with store.database(path,write=True) as db:
            request=dict(action="economy",id=77,objective="max",replace=0,reason="A use.",
                         cents=0,passed=10,saved_percent=100,request_id="forged-credit")
            before=db.execute("SELECT count(*) FROM org_receipts").fetchone()[0]
            with self.assertRaisesRegex(ValueError,"Choose one owner decision"):
                cloud_learning.decide(db,NOW,request)
            with self.assertRaisesRegex(ValueError,"Unknown owner action"):
                organization._modify(db,store.settings(db),request,NOW)
            self.assertEqual(db.execute("SELECT count(*) FROM org_receipts").fetchone()[0],before)
            self.assertFalse(eco.evidence(db,NOW))
            self.assertEqual(db.execute("SELECT count(*) FROM org_contributions").fetchone()[0],0)
