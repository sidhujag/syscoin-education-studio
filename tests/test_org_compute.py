"""Numeric receipts through the ordinary queue. All hosts and claims are synthetic."""
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import benchmark_lookup
from studio import model, org_benchmark, org_compute as pool
from studio import org_fleet, org_knowledge, org_runtime, org_store as store


NOW=1_800_000_000
ACTOR="protocol-research"
WORKER="fixture-alpha"
IMAGE="sha256:"+"0"*64


class NumericTrials(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(target,side_effect=AssertionError("This test must stay offline.")))
        self.path=Path(self.enterContext(TemporaryDirectory()))/"test.db"
        store.init(self.path,NOW)
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
            org_fleet.sample(db,"fixture",1,"Fixture CPU",NOW,{},offer=True)

    def packet(self,db,now=NOW,actor=ACTOR):
        who=store.member(db,actor)
        context={}
        schema=dict(properties={},required=[])
        pool.attach(db,who,now,context,schema)
        return who,context,schema

    def request(self,turn,now=NOW,actor=ACTOR,**kwargs):
        with store.database(self.path,write=True) as db:
            org_fleet.sample(db,"fixture",1,"Fixture CPU",now,{},offer=True)
            who,ctx,schema=self.packet(db,now,actor)
            choice=dict(action="cpu",job=0,purpose="Public sample",program="print(4)")
            choice.update(kwargs)
            return pool.stage(db,who,turn,now,ctx,choice)

    def exchange(self,now=NOW,worker=WORKER,device="cpu",**data):
        with store.database(self.path,write=True) as db:
            return pool.exchange(db,now,worker,device,data,image=IMAGE)

    def finish(self,ident,now=NOW,output="4",worker=WORKER):
        task=self.exchange(now,worker)
        self.assertEqual(task["job"],ident)
        result=self.exchange(now+1,worker,job=ident,output=output)
        self.assertEqual(result,{"ok":True})
        return task["program"]

    def receipt(self,ident):
        with store.database(self.path) as db:
            return pool.evidence(db,ident)

    def test_cache_has_one_origin_one_memory_and_fixed_expiry_across_restart(self):
        code="import random\nprint(random.random())"
        first=self.request(1,program=code)
        self.finish(first,output="0.375")
        hit=self.request(2,NOW+20*3600,program=code)
        store.init(self.path,NOW+21*3600)
        last=self.request(3,NOW+40*3600,program=code)
        self.assertEqual(self.receipt(last)["state"],"queued")
        original,alias=self.receipt(first),self.receipt(hit)
        self.assertTrue(alias["reused"])
        self.assertFalse(original["reused"])
        self.assertEqual(alias["created"],NOW+20*3600)
        self.assertEqual(alias["finished"],NOW+1)
        self.assertEqual(alias["samples"],0)
        for k in ("execution_id","execution_actor","started","ready_at","code_sha256",
                  "artifact_sha256","input_sha256","environment","output"):
            self.assertEqual(alias[k],original[k],k)
        self.assertEqual(alias["output"],"[0.375]")
        with store.database(self.path) as db:
            self.assertEqual([original],pool.distinct_evidence(db,[hit,first,hit,last]))
            self.assertEqual(tuple(db.execute("""SELECT sum(worker!=''),count(DISTINCT nullif(note,0))
                             FROM org_compute""").fetchone()),(1,1))
            self.assertEqual(db.execute("SELECT count(*) FROM org_notes WHERE source='Compute receipt'").fetchone()[0],1)
            self.assertTrue(db.execute("SELECT 1 FROM org_events WHERE title LIKE '%reused execution #1'").fetchone())
        self.finish(last,NOW+40*3600,"0.5")
        self.assertEqual(self.receipt(last)["execution_id"],last)

    def test_exact_day_expires_and_repeated_turn_never_requeues(self):
        self.finish(self.request(1))
        hit=self.request(2,NOW+store.DAY)
        self.assertTrue(self.receipt(hit)["reused"])
        self.assertIsNone(self.request(2,NOW+store.DAY,fresh=True))
        third=self.request(3,NOW+store.DAY+1)
        self.assertEqual(self.receipt(third)["state"],"queued")
        self.assertIsNone(self.request(4,NOW+store.DAY+2))
        self.assertEqual(self.exchange(NOW+store.DAY+2)["job"],third)

    def test_new_turn_only_joins_a_live_peer_even_before_the_next_worker_poll(self):
        for i,(deadline,expired) in enumerate(((1800,"cancelled"),(150,"unknown"))):
            start=NOW+3000*i
            turn=10*i+1
            first=self.request(turn,start,fresh=True)
            if expired=="unknown":
                self.assertEqual(self.exchange(start)["job"],first)
            at=start+deadline
            self.assertIsNone(self.request(turn+1,at-1,"engineering",fresh=True))
            store.init(self.path,at)
            self.assertIsNone(self.request(turn,at,fresh=True))
            replacement=self.request(turn+2,at,"marketing",fresh=True)
            self.assertIsNotNone(replacement)
            self.assertEqual(self.receipt(first)["state"],expired)
            self.assertIsNone(self.request(turn+2,at,fresh=True))
            self.assertEqual(self.exchange(at,"second")["job"],replacement)
            if expired=="unknown":
                self.assertTrue(self.exchange(at,job=first,output="4")["expired"])
            self.exchange(at+1,"second",job=replacement,output="9")

    def test_identical_work_survives_a_queued_replication_losing_its_source(self):
        first=self.request(1)
        self.finish(first)
        replica=self.request(2,NOW+2,"engineering",fresh=True,job=first,program="")
        with store.database(self.path,write=True) as db:
            note=db.execute("SELECT note FROM org_compute WHERE id=?",(first,)).fetchone()[0]
            org_knowledge.withdraw(db,note,now=NOW+3)
        replacement=self.request(3,NOW+4,"marketing",fresh=True)
        self.assertEqual(self.receipt(replica)["state"],"cancelled")
        self.assertEqual(self.exchange(NOW+4)["job"],replacement)

    def test_owner_safe_integer_projection_does_not_change_the_experiment(self):
        inputs=[2**53-1,2**53+1,-(2**53+1),0.125]
        ident=self.request(1,program="print(INPUTS)",inputs=inputs)
        code=self.finish(ident,output=store.compact(inputs))
        alias=self.request(2,NOW+2,"marketing",program="print(INPUTS)",inputs=inputs)
        self.assertEqual(self.receipt(alias)["inputs"],inputs)
        self.assertIn("INPUTS="+store.compact(inputs),code)
        with store.database(self.path) as db:
            jobs=pool.overview(db,NOW+3)["jobs"]
            browser=json.loads(store.compact(jobs),parse_int=float)
            self.assertEqual([j["inputs"] for j in browser],[[inputs[0],str(inputs[1]),str(inputs[2]),0.125]]*2)
            self.assertEqual([j["output"] for j in jobs],[store.compact(inputs)]*2)
            self.assertEqual(jobs[0]["input_sha256"],self.receipt(ident)["input_sha256"])

    def test_fine_decimal_output_does_not_become_zero_or_lose_its_fraction(self):
        ident=self.request(1)
        raw="[1.35e-412,1000000000000000000.125,1.35e-112,-0.0]"
        self.assertEqual(self.exchange()["job"],ident)
        for invalid in ("1.0000000000000000000001e24","1e99999999999999999999","Infinity","[1,null]"):
            with self.assertRaises(ValueError):
                self.exchange(NOW+1,job=ident,output=invalid)
        self.exchange(NOW+1,job=ident,output=raw)
        self.assertEqual(self.exchange(NOW+2,job=ident,output=raw),{"ok":True})
        alias=self.request(2,NOW+3,"marketing")
        result=self.receipt(alias)["output"]
        self.assertEqual(json.loads(result,parse_float=Decimal),json.loads(raw,parse_float=Decimal))
        self.assertEqual(result,self.receipt(ident)["output"])
        self.assertEqual(self.receipt(alias)["artifact_sha256"],sha256(result.encode()).hexdigest())

    def test_receipt_integer_boundary_matches_the_independent_runner(self):
        job=self.request(1)
        self.assertEqual(self.exchange()["job"],job)
        for integer in (10**24+1, -(10**24+1)):
            with self.assertRaises(ValueError):
                self.exchange(job=job,output=str(integer))
        exact=store.compact([10**24, -(10**24-1)])
        self.assertEqual(self.exchange(job=job,output=exact),{"ok":True})
        self.assertEqual(self.receipt(job)["output"],exact)

    def test_complete_validated_vector_in_dashboard_member_memory_and_reuse(self):
        vector=[1.2345678901234567e-12]*64
        first=self.request(1,program="print([1.2345678901234567e-12]*64)")
        self.finish(first,output=json.dumps(vector))
        hit=self.request(2,NOW+2,program="print([1.2345678901234567e-12]*64)")
        with store.database(self.path) as db:
            saved=db.execute("SELECT output FROM org_compute WHERE id=?",(first,)).fetchone()[0]
            self.assertGreater(len(saved),1200)
            self.assertEqual(json.loads(saved),vector)
            note=db.execute("SELECT body FROM org_notes WHERE source='Compute receipt'").fetchone()[0]
            self.assertTrue(note.endswith(saved))
            for actor in (ACTOR,"engineering","marketing"):
                recent=self.packet(db,NOW+3,actor)[1]["compute_pool"]["recent"]
                self.assertEqual([row["id"] for row in recent],[hit,first])
                self.assertEqual([row["output"] for row in recent],[saved,saved])
                self.assertNotIn("print(",json.dumps(recent))
                self.assertNotIn(WORKER,json.dumps(recent))
            self.assertEqual(pool.overview(db,NOW+3)["jobs"],recent)

    def test_numeric_and_claim_limits_do_not_change(self):
        first=self.request(1)
        self.exchange()
        for output in ("[]","[true]","NaN","1e25","[null]",json.dumps([4]*65),"0"*2201):
            with self.subTest(output=output[:10]),self.assertRaises(ValueError):
                self.exchange(NOW+1,job=first,output=output)
        for worker,device in (("other","cpu"),(WORKER,"gpu")):
            with self.assertRaises(PermissionError):
                self.exchange(NOW+1,worker,device,job=first,output="4")
        for now in (NOW+1,NOW+2):
            self.assertEqual(self.exchange(now,job=first,output="4"),{"ok":True})
        self.assertEqual(self.receipt(first)["finished"],NOW+1)
        with self.assertRaises(PermissionError):
            self.exchange(NOW+3,job=first,output="5")

    def test_fresh_trial_seed_input_binding_and_replication_from_cache(self):
        choice=dict(seed=0,inputs=[1,1.5],program="print(sum(INPUTS))")
        first=self.request(1,**choice)
        code=self.finish(first,output="2.5")
        self.assertIn("random.seed(SEED)",code)
        self.assertIn("INPUTS=[1,1.5]",code)
        hit=self.request(2,NOW+2,"engineering",**choice)
        self.assertTrue(self.receipt(hit)["reused"])
        self.assertEqual(self.receipt(hit)["execution_actor"],ACTOR)
        again=self.request(3,NOW+3,"engineering",job=hit,program="",fresh=True)
        self.assertEqual(code,self.finish(again,NOW+3,"2.5",worker="second"))
        replica=self.receipt(again)
        self.assertEqual(replica["replication_of"],first)
        self.assertFalse(replica["same_worker"])
        self.assertTrue(replica["fresh"])
        self.assertEqual(replica["code_sha256"],sha256(code.encode()).hexdigest())
        self.assertEqual(replica["input_sha256"],self.receipt(first)["input_sha256"])
        self.assertEqual(replica["environment"]["image"],IMAGE)
        self.assertIsNone(replica["cents"])
        self.assertIsNone(replica["successes"])
        self.assertEqual(self.receipt(self.request(4,NOW+5,fresh=True,**choice))["state"],"queued")
        for i,change in enumerate(({"seed":1},{"inputs":[2,1.5]}),5):
            new=self.request(i,NOW+6,**{**choice,**change})
            self.assertEqual(self.receipt(new)["state"],"queued")
            self.assertNotEqual(self.receipt(new)["input_sha256"],replica["input_sha256"])

    def test_fresh_does_not_bypass_limits_or_change_replication_inputs(self):
        self.finish(self.request(1))
        for bad in (dict(seed=True),dict(seed=2**31),dict(seed=-2),dict(fresh=1),
                    dict(inputs=[1]*65),dict(inputs=[1e25]),dict(inputs=["2"]),dict(inputs=[False]),
                    dict(job=1,program=""),dict(job=1,fresh=True,program="other"),
                    dict(job=1,fresh=True,program="",seed=21),dict(job=123,program="",fresh=True),
                    dict(seed=42,program="x="+"1+"*2985+"1"),dict(program="lookup-v1"),
                    dict(program="lookup-v1",inputs=[0],seed=1)):
            with self.subTest(keys=list(bad)):
                self.assertIsNone(self.request(2,NOW+2,**bad))
        self.assertEqual(self.exchange(NOW+3),{"ok":True})

    def test_withdrawal_hides_origin_and_all_aliases(self):
        self.finish(self.request(1))
        self.request(2,NOW+2,"engineering")
        with store.database(self.path,write=True) as db:
            note=db.execute("SELECT note FROM org_compute WHERE id=1").fetchone()[0]
            org_knowledge.withdraw(db,note,now=NOW+3)
        with store.database(self.path) as db:
            self.assertEqual(pool.overview(db,NOW+3)["jobs"],[])
            self.assertEqual(self.packet(db,NOW+3)[1]["compute_pool"]["recent"],[])
            self.assertEqual(pool.distinct_evidence(db,[1,2]),[])
            for ident in (True,0,1,2,2**63,"1"):
                self.assertIsNone(pool.evidence(db,ident))
        self.assertIsNone(self.request(3,NOW+4,fresh=True,job=1,program=""))
        self.assertEqual(self.receipt(self.request(4,NOW+5))["state"],"queued")

    def test_superseded_origin_prevents_queued_replication(self):
        first=self.request(1)
        self.finish(first)
        replica=self.request(2,NOW+2,"engineering",fresh=True,job=first,program="")
        with store.database(self.path,write=True) as db:
            note=db.execute("SELECT note FROM org_compute WHERE id=?",(first,)).fetchone()[0]
            org_knowledge.supersede(db,note,title="Revised",body="Fixture was wrong.",
                                    source="Reviewer",now=NOW+3)
        self.assertEqual(self.exchange(NOW+4),{"ok":True})
        self.assertIsNone(self.receipt(first))
        self.assertEqual(self.receipt(replica)["state"],"cancelled")

    def test_failed_late_stopped_and_unclaimed_have_no_measurements(self):
        first=self.request(1)
        self.finish(first,output="failed")
        second=self.request(2,NOW+2)
        self.exchange(NOW+2)
        self.assertTrue(self.exchange(NOW+152,job=second,output="4")["expired"])
        third=self.request(3,NOW+153)
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=0")
            pool.expire(db,NOW+154)
            self.assertFalse(pool.distinct_evidence(db,[first,second,third]))
        for key,state in ((first,"failed"),(second,"unknown"),(third,"cancelled")):
            self.assertEqual(self.receipt(key)["state"],state)
            self.assertEqual(self.receipt(key)["samples"],0)
            self.assertIsNone(self.receipt(key)["artifact_sha256"])

    def test_rental_graph_keeps_embedded_seeds_and_vector_shape(self):
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_compute_policy SET clore_key=1")
        graph='[["uniform",20,12],["mean","$0"],["pack","$1",1]]'
        self.assertIsNone(self.request(1,action="gpu",program=graph,seed=13))
        job=self.request(2,action="gpu",program=graph,fresh=True)
        self.assertEqual(self.exchange(device="gpu")["program"],graph)
        with self.assertRaises(ValueError):
            self.exchange(device="gpu",job=job,output="4")
        self.exchange(device="gpu",job=job,output="[0.4,1]")
        self.assertEqual(self.receipt(job)["seed"],12)
        self.assertEqual(self.receipt(job)["seeds"],[12])
        self.assertEqual(self.receipt(job)["environment"]["runner"],"vector-float32")

    def test_fixed_benchmark_rejects_bad_counts_checksums_and_timings(self):
        job=self.request(1,program=org_benchmark.NAME,seed=42,inputs=[2])
        self.exchange()
        numbers=[42,4096,256,7660639,7660639,3,12,0,1]+[4,2]*5
        for bad in (numbers[:-1],[43]+numbers[1:],numbers[:4]+[0]+numbers[5:],
                    numbers[:-1]+[0],numbers[:-1]+[1.0]):
            with self.assertRaises(ValueError):
                self.exchange(job=job,output=json.dumps(bad))
        self.exchange(job=job,output=json.dumps(numbers))
        result=self.receipt(job)
        self.assertEqual((result["outcome"],result["samples"],result["successes"]),("positive",1,1))
        self.assertEqual(result["value"],2)

    def test_negative_evidence_keeps_score_memory_and_raw_measurement(self):
        choice=dict(program=org_benchmark.NAME,seed=42,inputs=[3])
        numbers=[42,4096,256,7660639,7660639,3,12,0,1]+[4,2]*5
        with patch.dict("os.environ",{"VERCEL_GIT_COMMIT_SHA":"a"*40}):
            first=self.request(1,**choice)
        self.finish(first,output=json.dumps(numbers))
        hit=self.request(2,NOW+2,**choice)
        with patch.dict("os.environ",{"VERCEL_GIT_COMMIT_SHA":"b"*40}):
            replica=self.request(3,NOW+3,"engineering",job=hit,program="",fresh=True)
        self.finish(replica,NOW+3,json.dumps(numbers),worker="different")
        with store.database(self.path) as db:
            observations=pool.distinct_evidence(db,[first,hit,replica])
            self.assertEqual([r["id"] for r in observations],[first,replica])
            self.assertEqual(db.execute("""SELECT count(*) FROM org_notes WHERE
                source='Compute receipt' AND title LIKE '%negative' AND body LIKE '%3× target%'""").fetchone()[0],2)
        self.assertEqual(self.receipt(hit)["samples"],0)
        for row in observations:
            self.assertEqual((row["state"],row["outcome"],row["successes"]),("completed","negative",0))
            self.assertEqual(json.loads(row["output"]),numbers)
            self.assertEqual(row["code_commit"],"a"*40)

    def test_real_fixture_two_processes_and_cached_control(self):
        report=benchmark_lookup.replay(42,10000)
        first,cached,replica=report["runs"]
        self.assertEqual((report["executions"],report["samples"]),(2,2))
        self.assertEqual(first["execution_id"],cached["execution_id"])
        self.assertEqual(replica["replication_of"],first["execution_id"])
        self.assertTrue(replica["same_worker"])
        self.assertNotEqual(first["execution_actor"],replica["execution_actor"])
        self.assertEqual(first["code_sha256"],replica["code_sha256"])
        self.assertEqual(first["input_sha256"],replica["input_sha256"])
        for row in (first,replica):
            self.assertEqual(len(json.loads(row["output"])),19)
            self.assertEqual(row["environment"]["python"].split(".")[0],"3")
            self.assertEqual(row["successes"],int(row["value"]>=row["target"]))

    def test_reopen_retains_receipts_and_never_invents_an_execution(self):
        self.finish(self.request(1))
        self.request(2,NOW+2)
        before = self.receipt(2)
        with store.database(self.path,write=True) as db:
            queries = []
            db.set_trace_callback(queries.append)
            pool.install(db)
            pool.install(db)
            self.assertFalse(any(q.startswith(("PRAGMA", "ALTER", "UPDATE")) for q in queries))
        self.assertEqual(self.receipt(2), before)
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_compute SET execution_id=NULL,finished=?,started=0 WHERE id=2",(NOW+20*3600,))
        old=self.receipt(2)
        self.assertTrue(old["reused"])
        self.assertIsNone(old["execution_id"])
        self.assertIsNone(old["finished"])
        self.assertEqual(self.receipt(1)["execution_id"],1)
        third=self.request(3,NOW+40*3600)
        self.assertEqual(self.receipt(third)["state"],"queued")
        with store.database(self.path,write=True) as db:
            pool.install(db)
            pool.install(db)
            self.assertIn("image",{col[1] for col in db.execute("PRAGMA table_info(org_rentals)")})
            self.assertEqual(len(pool.distinct_evidence(db,[1,2,third])),1)

    def test_wire_defaults_legacy_and_fresh_options(self):
        with store.database(self.path) as db:
            _,_,schema=self.packet(db)
            compute=schema["properties"]["compute"]
        choice=dict(action="cpu",job=0,program="print(4)",purpose="Sample")
        self.assertTrue(model._matches(choice,compute))
        self.assertTrue(model._matches(dict(choice,fresh=True,seed=3,inputs=[4]),compute))
        self.assertFalse(model._matches(dict(choice,fresh=4),compute))

    def test_hosted_worker_strict_request_and_legacy_completion(self):
        from tests import test_cloud_provider as provider
        for extra in ({},dict(fresh=True,seed=0,inputs=[2])):
            with self.subTest(fresh=bool(extra)):
                fixture=provider.HostedProvider()
                self.addCleanup(fixture.doCleanups)
                fixture.setUp()
                swarm=fixture.started()
                swarm.org_cloud_engineering=True
                with store.database(swarm.db_path,write=True) as db:
                    org_fleet.sample(db,"fixture",1,"Fixture CPU",fixture.now,{},offer=True)
                result=dict(title="Check",report="Requested a measurement.",focus="Review the result.",
                    outlook="",memory="",signal="progress",revisit_minutes=60,
                    messages=[],read="",reference="",team_lesson="",
                    management=dict(action="",member_id="",rank="",role="",region="",reason=""),
                    project=dict(action="",id=0,title="",body="",status="",lead_id=""),
                    deliverable=dict(kind="",title="",body="",code="",fixture="",revision_of=0),
                    compute=dict(action="cpu",purpose="Measure",job=0,
                                 program="lookup-v1" if extra else "print(4)",**extra))
                fixture.http.getresponse.return_value=provider.reply(provider.response(result))
                self.assertTrue(org_runtime.process_one(swarm,clock=lambda:fixture.now))
                request=json.loads(fixture.http.request.call_args.kwargs["body"])
                choice=request["text"]["format"]["schema"]["properties"]["compute"]
                self.assertEqual(set(choice["required"]),set(choice["properties"]))
                self.assertTrue({"fresh","seed","inputs"}<=set(choice["required"]))
                with store.database(swarm.db_path) as db:
                    receipt=pool.evidence(db,1)
                self.assertEqual(receipt["actor"],"coordinator")
                self.assertEqual((receipt["state"],receipt["fresh"]),("queued",bool(extra)))
