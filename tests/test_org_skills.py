"""Every example, member and measurement here uses a disposable local Studio."""
from hashlib import sha256
import json
from unittest import TestCase
from unittest.mock import patch

from studio import org_compute, org_lineage, org_skill_ops as ops, org_skills as skills, org_store as store
from tests import seeded_roster

NOW = 1_800_000_000
def lookup_refs(db, actor, count=2):
    """Actual retained receipts for fictional numeric measurements, never bundled content."""
    from studio import org_benchmark
    purpose = "Fixture: comparable lookup observations"
    ids = [str(row[0]) for row in db.execute(
        "SELECT id FROM org_compute WHERE actor=%s AND purpose=%s ORDER BY id", (actor,purpose))]
    for n in range(len(ids),count):
        data = [42,4096,256,7660639,7660639,3,12,0,1]+[4+6*n,2]*5
        job = db.execute("""INSERT INTO org_compute(actor,epoch,policy,created,device,purpose,
            program,fingerprint,state,worker,started,finished,output,fresh,seed,inputs,benchmark)
            VALUES(%s,1,0,%s,'cpu',%s,%s,'fixture','completed','fixture-worker',%s,%s,%s,1,42,'[3]','lookup-v1')
            RETURNING id""",(actor,NOW,purpose,org_benchmark.source(42),NOW,NOW+1,store.compact(data))).fetchone()[0]
        ids.append(str(job))
    return ids[:count]

PROPOSE = dict(action="propose",name="speed_gap",field="lookup_speedup",steps=["delta","absolute","max"],
               intent="largest difference in lookup speedups",example=[10,7,8],expected=3)


def action(**changes):
    return dict(dict(action="",id=0,revision=0,name="",intent="",field="",steps=[],example=[],
                     expected=0,refs=[],reason=""),**changes)


def apply(db, actor, now=NOW, *, topic="Compare lookup speedup", **changes):
    who = store.member(db,actor)
    context = {"messages":[{"body":topic}]}
    schema = {"properties":{}}
    skills.offer(db,who,context,schema,now)
    return skills.apply(db,who,context,{"skill":action(**changes)},now)


def approved(db, *, author="auxpow", reviewer="protocol", question=PROPOSE):
    assert "awaits" in apply(db,author,**question)
    assert "passed" in apply(db,reviewer,id=1,revision=1,action="test",example=[3,10,7],expected=7)
    assert "approved" in skills.adopt(db,reviewer,NOW,1,1,"promote","Independent example passed.")


class Registry(TestCase):
    def setUp(self):
        self.path = seeded_roster.init(self,now=NOW)
        for target in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            self.enterContext(patch(target,side_effect=AssertionError("Offline only.")))

    def test_author_review_approval_scoped_discovery_and_real_run_across_restarts(self):
        with store.database(self.path,write=True) as db:
            self.assertEqual(skills.due(db,NOW),set())
            self.assertIn("awaits",apply(db,"auxpow",**PROPOSE))
            self.assertEqual(skills.due(db,NOW),{"protocol"})
            self.assertFalse(skills.discover(db,"protocol","lookup speedup",NOW))
            for actor in ("auxpow","engineering","marketing"):
                self.assertIn("held",apply(db,actor,action="test",id=1,revision=1,example=[2,6],expected=4))
            self.assertIn("held",apply(db,"protocol",action="test",id=1,revision=1,example=[8,10,7],expected=3))
            with self.assertRaises(ValueError):
                skills.adopt(db,"protocol",NOW,1,1,"promote","No second test.")
            self.assertIn("passed",apply(db,"protocol",action="test",id=1,revision=1,example=[4,8],expected=4))
            with self.assertRaises(ValueError):
                skills.call(db,"rpc",NOW,1,1,lookup_refs(db,"rpc"))
        with store.database(self.path,write=True) as db:
            self.assertEqual(skills.due(db,NOW),{"protocol"})
            self.assertIn("approved",apply(db,"protocol",id=1,revision=1,action="promote",reason="Checked the gap."))
            self.assertEqual(skills.due(db,NOW),set())
            self.assertFalse(skills.discover(db,"marketing","lookup speedup",NOW))
            self.assertFalse(skills.discover(db,"rpc","invite speakers to tomorrow",NOW))
            self.assertEqual(skills.discover(db,"rpc","lookup speedup",NOW)[0]["name"],"speed_gap")
            with self.assertRaises(ValueError):
                skills.call(db,"marketing",NOW,1,1,lookup_refs(db,"marketing"))
            result = skills.call(db,"rpc",NOW,1,1,lookup_refs(db,"rpc"))
            self.assertTrue(result["ok"])
            self.assertEqual(result["unit"],"x")
            self.assertGreater(result["value"],0)
            self.assertTrue(skills.current(db,"rpc",result))
            got = json.loads(apply(db,"rpc",action="run",id=1,revision=1,refs=lookup_refs(db,"rpc")).removeprefix("Skill result "))
            self.assertEqual(got,result)
            rows = skills.recent(db,"rpc",NOW)
            self.assertEqual([r["phase"] for r in rows],["run","run","review","author"])
            self.assertTrue(all(r["ok"] and r["reviewed"] and r["elapsed_ns"]>=0 for r in rows))
            full = skills.trial(db,"rpc",rows[0]["trial_id"])
            self.assertEqual(len(full["timings_ns"]),9)
            self.assertEqual(full["refs"],lookup_refs(db,"rpc"))
            self.assertIsNone(skills.trial(db,"auxpow",rows[0]["trial_id"]))
            self.assertFalse(skills.recent(db,"marketing",NOW))
            self.assertEqual(len(skills.recent(db,"auxpow",NOW)),2)

    def test_negative_trial_review_and_prior_version_rollback(self):
        with store.database(self.path,write=True) as db:
            approved(db)
            original = skills.call(db,"rpc",NOW,1,1,lookup_refs(db,"rpc"))
            for v in (1,2,3):
                proposal = dict(PROPOSE,id=1,revision=v,steps=["sum"],expected=0 if v==1 else 25)
                outcome = apply(db,"auxpow",**proposal)
                if v==1:
                    self.assertIn("failed",outcome)
                else:
                    outcome = apply(db,"protocol",action="test",id=1,revision=v+1,example=[5,12],expected=5 if v==2 else 17)
                    self.assertIn("failed" if v==2 else "passed",outcome)
                self.assertTrue(skills.current(db,"rpc",original))
            failures = db.execute("SELECT phase,observed FROM org_skill_trials WHERE ok=0 ORDER BY id")
            self.assertEqual([tuple(r) for r in failures],[("author",25),("review",17)])
            check = skills.recent(db,"protocol",NOW)[0]
            self.assertEqual(check["baseline"]["revision"],1)
            self.assertEqual(check["baseline"]["observed"],7)
            self.assertEqual(check["observed"],17)
            self.assertTrue(check["ok"] and not check["baseline"]["ok"])
            skills.adopt(db,"protocol",NOW,1,4,"promote","Valid checksum.")
            replacement = skills.call(db,"rpc",NOW,1,4,lookup_refs(db,"rpc"))
            self.assertFalse(skills.current(db,"rpc",original))
            self.assertTrue(skills.current(db,"rpc",replacement))
            with self.assertRaises(ValueError):
                skills.adopt(db,"auxpow",NOW,1,4,"rollback","Cannot self approve.")
            self.assertIn("v1",skills.adopt(db,"protocol",NOW,1,4,"rollback","Totals miss the intended question."))
            self.assertTrue(skills.current(db,"rpc",original))
            self.assertFalse(skills.current(db,"rpc",replacement))
            self.assertIn("disabled",skills.adopt(db,"protocol",NOW,1,1,"rollback","Retire it."))
            self.assertFalse(skills.discover(db,"rpc","lookup speedup",NOW))
            self.assertEqual(db.execute("SELECT count(*) FROM org_skill_decisions").fetchone()[0],4)

    def test_changed_manager_needs_a_fresh_independent_check(self):
        with store.database(self.path,write=True) as db:
            apply(db,"auxpow",**PROPOSE)
            self.assertIn("passed",apply(db,"protocol",action="test",id=1,revision=1,example=[9,13],expected=4))
            db.execute("UPDATE org_members SET parent_id='engineering-team' WHERE id='auxpow'")
            self.assertEqual(skills.due(db,NOW),{"engineering-team"})
            for actor in ("protocol","engineering-team"):
                with self.assertRaises(ValueError):
                    skills.adopt(db,actor,NOW,1,1,"promote","Stale test.")
            self.assertIn("passed",apply(db,"engineering-team",action="test",id=1,revision=1,example=[15,8],expected=7))
            self.assertIn("approved",skills.adopt(db,"engineering-team",NOW,1,1,"promote","New evidence."))

    def test_reviewer_transfer_does_not_inherit_a_prior_reviewers_deferrals(self):
        with store.database(self.path,write=True) as db:
            apply(db,"auxpow",**PROPOSE)
            for n in range(3):
                self.assertIsNone(apply(db,"protocol",now=NOW+n*3600))
            self.assertFalse(skills.due(db,NOW+7201))
            db.execute("UPDATE org_members SET parent_id='engineering-team' WHERE id='auxpow'")
            self.assertEqual(skills.due(db,NOW+7201),{"engineering-team"})

    def test_timing_evidence_must_still_back_claims(self):
        with store.database(self.path,write=True) as db:
            approved(db)
            db.execute("UPDATE org_skill_trials SET elapsed_ns=elapsed_ns+20 WHERE phase='review'")
            self.assertIsNone(skills.trial(db,"protocol",2))
            self.assertFalse(skills.discover(db,"protocol","lookup speedup",NOW))
            self.assertFalse(any(r["reviewed"] for r in skills.recent(db,"protocol",NOW)))

    def test_coordinator_requires_another_reviewer_and_no_repeated_wake_after_omissions(self):
        with store.database(self.path,write=True) as db:
            self.assertIn("awaits",apply(db,"coordinator",**PROPOSE))
            for n in range(3):
                when = NOW+n*3600
                self.assertEqual(skills.due(db,when),{"engineering"})
                self.assertIsNone(apply(db,"engineering",now=when))
                self.assertEqual(skills.due(db,when+1),set())
            self.assertEqual(skills.due(db,NOW+86400),set())
            self.assertIn("rejected",apply(db,"engineering",action="reject",id=1,revision=1,reason="No use yet."))

    def test_failed_runtime_measurement_and_idempotency(self):
        with store.database(self.path,write=True) as db:
            approved(db)
            first = skills.call(db,"rpc",NOW,1,1,lookup_refs(db,"rpc")[:1],turn=55,call_id="abc")
            self.assertFalse(first["ok"])
            self.assertIsNone(first["value"])
            self.assertEqual(first,skills.call(db,"rpc",NOW,1,1,lookup_refs(db,"rpc")[:1],turn=55,call_id="abc"))
            self.assertEqual(len(skills.recent(db,"rpc",NOW)),3)
            with self.assertRaises(ValueError):
                skills.call(db,"rpc",NOW,1,1,lookup_refs(db,"rpc"),turn=55,call_id="abc")

    def test_held_input_boundaries_and_no_other_authority(self):
        with store.database(self.path,write=True) as db:
            for update in (dict(steps=["fetch","mean"]),dict(steps=["send_message"]),dict(example=[1,True]),
                           dict(example=[1,float("nan")]),dict(example=[1,10**20]),dict(example=[1]*9),
                           dict(steps=[]),dict(field="file"),dict(field="source_words"),dict(field="source_overlap"),dict(scope="studio"),dict(approval=True)):
                self.assertIn("held",apply(db,"auxpow",**dict(PROPOSE,**update)))
            self.assertFalse(db.execute("SELECT 1 FROM org_skills").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_skill_versions").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_skill_trials").fetchone())
            approved(db)
            for refs in ([],["file:/example"],["unknown"],["a"]*2,[1],["a","b"]*5):
                with self.assertRaises(ValueError):
                    skills.call(db,"rpc",NOW,1,1,refs)
            self.assertFalse(skills.offer(db,store.member(db,"rpc"),{"simulation":True},{},NOW))
            self.assertIn("held",apply(db,"rpc",action="run",topic="write an invitation",id=1,revision=1,refs=lookup_refs(db,"rpc")))
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0],0)

    def test_unverified_examples_or_tampered_revision_do_not_promote(self):
        with store.database(self.path,write=True) as db:
            apply(db,"auxpow",**PROPOSE)
            apply(db,"protocol",action="test",id=1,revision=1,example=[9,13],expected=4)
            db.execute("UPDATE org_skill_trials SET observed=1 WHERE phase='author'")
            with self.assertRaises(ValueError):
                skills.adopt(db,"protocol",NOW,1,1,"promote","Check failed.")
            db.execute("UPDATE org_skill_versions SET steps='[\"max\"]'")
            with self.assertRaises(ValueError):
                skills.adopt(db,"protocol",NOW,1,1,"promote","Different calculation.")

    def test_compatible_lookup_trials_include_failures_and_retain_only_live_receipts(self):
        def receipt(k, value):
            output = store.compact([0]*9+[10,1]*5)
            return dict(id=k,state="completed",actor="rpc",execution_actor="rpc",benchmark="lookup-v1",
                        reused=False,ready_at=NOW,execution_id=k,input_sha256="fixture",code_sha256="impl",
                        environment={"python":"3.14.0"},output=output,samples=1,successes=int(value>=3),
                        artifact_sha256=sha256(output.encode()).hexdigest(),value=value)
        rows = {1:receipt(1,1),2:receipt(2,5)}
        with store.database(self.path,write=True) as db, patch.object(org_compute,"evidence",
                    side_effect=lambda _,k: rows.get(k),create=True):
            approved(db,question=dict(PROPOSE,field="lookup_speedup"))
            good = skills.call(db,"rpc",NOW,1,1,["1","2"])
            self.assertEqual(good["value"],4)
            inputs = org_lineage.Inputs()
            inputs.skills.append(("rpc",good))
            self.assertTrue(inputs.current(db,NOW))
            for change in (dict(actor="unknown"),dict(execution_actor="other"),dict(state="cancelled"),
                           dict(reused=True),dict(execution_id=1),dict(artifact_sha256="mismatch"),
                           dict(environment={"python":"other"}),dict(input_sha256="different")):
                with patch.dict(rows[2],change), self.assertRaises(ValueError):
                    skills.call(db,"rpc",NOW,1,1,["1","2"])
            del rows[1]
            self.assertFalse(inputs.current(db,NOW))
            self.assertIsNone(skills.trial(db,"rpc",3))
            self.assertNotIn("run",[r["phase"] for r in skills.recent(db,"rpc",NOW)])

    def test_declared_operations_have_independent_controls(self):
        self.assertEqual(ops.run(["sort","delta","max"],[4,1,13]),9)
        self.assertEqual(ops.run(["change_percent","absolute","mean"],[8,4,4]),25)
        self.assertEqual(ops.run(["spread"],[9,5,6]),4)
        self.assertEqual(ops.run(["median"],[8,6,7]),7)
        self.assertEqual(ops.measure("lookup_speedup",["change_percent","sum"],[0,10]),(None,[]))

    def test_every_allowed_pipeline_against_exact_rational_arithmetic(self):
        from fractions import Fraction
        from itertools import pairwise, product
        from statistics import mean, median

        def reference(plan, raw):
            series = list(map(Fraction,raw))
            for name in plan[:-1]:
                if name=="sort":
                    series.sort()
                elif name=="absolute":
                    series = list(map(abs,series))
                else:
                    if len(series)<2 or name=="change_percent" and not all(series[:-1]):
                        return None
                    delta = [b-a for a,b in pairwise(series)]
                    if name=="change_percent":
                        delta = [diff*100/abs(base) for diff,base in zip(delta,series)]
                    series = delta
            reducers = dict(min=min,max=max,median=median,mean=mean,sum=sum,spread=lambda xs:max(xs)-min(xs))
            return float(reducers[plan[-1]](series))

        for n in range(4):
            for prefix in product(ops.TRANSFORMS,repeat=n):
                for last in ops.REDUCERS:
                    plan = list(prefix)+[last]
                    for series in [[3],[4,4],[10,0,7],[3,4,10,5,18],[1,2,4,7,11,16,22,29]]:
                        expected = reference(plan,series)
                        actual,times = ops.measure("lookup_speedup",plan,series)
                        if expected is None:
                            self.assertEqual((actual,times),(None,[]),(plan,series))
                        else:
                            self.assertAlmostEqual(expected,actual,places=8,msg=(plan,series))
                            self.assertEqual(len(times),9)


class ComputeReceipts(TestCase):
    def test_retained_negative_positive_alias_receipts_and_withdrawal(self):
        from studio import org_benchmark, org_knowledge
        workspace=seeded_roster.init(self,now=NOW)
        with store.database(workspace,write=True) as db:
            approved(db,question=dict(PROPOSE,field="lookup_speedup"))
            actor=store.member(db,"rpc")
            program=org_benchmark.source(42)
            jobs=[]
            # The central compute queue/admission was removed in favor of
            # signed peer CPU work. Test the retained real numeric receipt
            # reader over explicit completed synthetic execution records.
            for n in (0,2):
                t=NOW+2*n
                values=[42,4096,256,7660639,7660639,3,12,0,1]+[4+2*n,2]*5
                note=store.remember(db,t+1,"rpc","personal",actor,"note","Compute receipt",
                                    "Recorded synthetic lookup-v1 result.","Compute receipt")
                job=db.execute("""INSERT INTO org_compute(actor,epoch,policy,created,device,purpose,
                    program,fingerprint,state,worker,started,finished,output,note,fresh,seed,inputs,benchmark)
                    VALUES('rpc',1,0,%s,'cpu','Measure batched lookups',%s,'fixture','completed',
                        'fixture-worker',%s,%s,%s,%s,1,42,'[3]','lookup-v1') RETURNING id""",
                    (t,program,t,t+1,store.compact(values),note)).fetchone()[0]
                jobs.append(job)
                evidence=org_compute.evidence(db,job)
                self.assertEqual((evidence["execution_id"],evidence["outcome"],evidence["samples"]),
                    (job,"negative" if n==0 else "positive",1))
            original=jobs[0]
            alias=db.execute("""INSERT INTO org_compute(actor,epoch,policy,created,device,purpose,
                program,fingerprint,state,started,finished,output,note,execution_id,seed,inputs,benchmark)
                SELECT actor,epoch,policy,%s,device,purpose,program,fingerprint,state,started,finished,output,
                    note,id,seed,inputs,benchmark FROM org_compute WHERE id=%s RETURNING id""",
                (NOW+2,original)).fetchone()[0]
            reused=org_compute.evidence(db,alias)
            self.assertEqual((reused["execution_id"],reused["reused"],reused["samples"]),(original,True,0))
            refs=list(map(str,jobs))
            good=skills.call(db,"rpc",NOW+7,1,1,refs)
            self.assertEqual(good["value"],2)
            self.assertTrue(skills.current(db,"rpc",good))
            with self.assertRaises(ValueError):
                skills.call(db,"rpc",NOW+7,1,1,[refs[0],str(alias),refs[1]])
            note=db.execute("SELECT note FROM org_compute WHERE id=%s",(original,)).fetchone()[0]
            org_knowledge.withdraw(db,note,now=NOW+8)
            self.assertIsNone(org_compute.evidence(db,original))
            self.assertIsNone(org_compute.evidence(db,alias))
            self.assertFalse(skills.current(db,"rpc",good))
            self.assertFalse(any(row["phase"]=="run" for row in skills.recent(db,"rpc",NOW+9)))
