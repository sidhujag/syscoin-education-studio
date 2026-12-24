"""Offline zkSYS fixture compared with the real Studio reader, queue and grader."""
from hashlib import sha256
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from scripts import benchmark_zksys
from studio import cloud_agents, cloud_readings, operations, org_compute, org_evidence, org_fleet
from studio import org_growth, org_knowledge, org_observations, org_quality, org_rpc_benchmark as rpc
from studio import org_sessions, org_store as store
from tests import test_org_compute as jobs, test_org_evidence as receipts, test_org_quality as quality


class GenesisFixture(TestCase):
    def setUp(self):
        for name in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(name,side_effect=AssertionError("Offline fixture only")))

    def test_export_tracks_the_pinned_network_and_the_real_reader(self):
        status=(Path(__file__).resolve().parents[1]/"sources/network-status.md").read_text()
        self.assertIn("/"+rpc.PIN+"/docs/intro/status.mdx",status)
        self.assertIn("zkSYS application execution on chain ID **57057**",status)
        self.assertIn("Tanenbaum NEVM on chain ID **5700**",status)
        fixture=rpc.fixture(42)
        self.assertEqual(fixture["requests"],[dict(jsonrpc="2.0",id=i,method=method,params=[])
                         for i,method in enumerate(("eth_chainId","eth_blockNumber"),1)])
        self.assertEqual(len({case["name"] for case in fixture["cases"]}),16)
        self.assertEqual([c["expected_height"] for c in fixture["cases"]],
                         [1066,1067,1067,0,2**53-1]+[None]*11)
        for chain,host in (("zksys","rpc-zk.tanenbaum.io"),("tanenbaum","rpc.tanenbaum.io")):
            actual=[]
            for case in fixture["cases"]:
                with self.subTest(chain=chain,case=case["name"]),patch.object(
                        operations,"_request",return_value=case["replies"]) as request:
                    try:
                        height,_=cloud_readings._rpc(chain)
                    except (ValueError,org_observations._Incomplete):
                        height=None
                    request.assert_called_once_with(host,[("eth_chainId",[]),("eth_blockNumber",[])])
                    actual.append(height)
            self.assertEqual(rpc.score(42,actual)["value"],16 if chain=="zksys" else 10)
            if chain=="zksys":
                self.assertEqual(actual,[c["expected_height"] for c in fixture["cases"]])
            else:
                self.assertEqual(actual,[None]*5+[1066]+[None]*10)

    def test_local_reader_gets_diagnostics_without_a_worker_receipt(self):
        heights=[c["expected_height"] for c in rpc.fixture(42)["cases"]]
        heights[3]=False  # A boolean is not the decoded integer zero.
        heights[5]=1066
        result=rpc.score(42,heights)
        self.assertEqual((result["value"],result["target"],result["failed_cases"]),(14,16,["zero","other-testnet"]))
        self.assertNotIn("execution_id",result)
        self.assertNotIn("samples",result)
        with self.assertRaises(ValueError):
            rpc.score(42,heights[:-1])

    def test_two_processes_and_a_cache_control_per_configuration(self):
        for chain in (57057,5700):
            report=benchmark_zksys.replay(42,chain)
            first,cached,repeat=report["runs"]
            self.assertEqual((report["executions"],report["samples"],report["successes"]),
                             (2,2,2 if chain==57057 else 0))
            self.assertEqual((first["execution_id"],cached["execution_id"],repeat["execution_id"]),(1,1,3))
            self.assertTrue(cached["reused"])
            self.assertEqual((cached["samples"],cached["successes"]),(0,0))
            self.assertEqual((repeat["replication_of"],repeat["same_worker"]),(1,True))
            self.assertNotEqual(first["execution_actor"],repeat["execution_actor"])
            program=rpc.source(42,chain).encode()
            self.assertEqual(first["code_sha256"],sha256(program).hexdigest())
            self.assertNotIn(b"http",program)
            self.assertLessEqual(len(program),6000)
            for row in report["runs"]:
                self.assertEqual((row["benchmark"],row["seed"],row["inputs"]),("zksys-rpc-v1",42,[chain]))
                self.assertEqual((row["metric"],row["unit"],row["target"]),(rpc.METRIC,"cases",16))
                self.assertEqual(row["fixture"]["configured_chain_id"],chain)
                self.assertEqual(row["fixture"]["expected_chain_id"],57057)
                self.assertEqual(row["fixture"]["source_pin"],rpc.PIN)
                self.assertIsNone(row["cents"])
                self.assertLessEqual(len(row["output"]),2200)
                self.assertEqual(len(json.loads(row["output"])),22)
                self.assertEqual(row["artifact_sha256"],sha256(row["output"].encode()).hexdigest())
                for k in ("environment","input_sha256","output","artifact_sha256","code_sha256"):
                    self.assertEqual(row[k],first[k])
                if chain==57057:
                    self.assertEqual((row["value"],row["outcome"],row["failed_cases"]),(16,"positive",[]))
                    self.assertEqual(json.loads(row["output"])[6:],[1066,1067,1067,0,2**53-1]+[-1]*11)
                else:
                    self.assertEqual((row["value"],row["outcome"]),(10,"negative"))
                    self.assertEqual(row["failed_cases"],["ordered","reversed","idle","zero","exact-limit","other-testnet"])
                    self.assertEqual(json.loads(row["output"])[6:],[-1]*5+[1066]+[-1]*10)

    def test_reject_bad_configuration_and_mismatched_results_before_saving_a_score(self):
        lab=jobs.NumericTrials()
        self.addCleanup(lab.doCleanups)
        lab.setUp()
        def experiment(seed,inputs):
            with store.database(lab.path) as db:
                return org_compute._experiment(db,dict(recent=[]),dict(action="cpu",job=0,program=rpc.NAME,
                                                                     seed=seed,inputs=inputs))
        for seed,inputs in ((-1,[57057]),(0,[]),(0,[57057.0]),(0,[57057,5700]),(0,[1]),(0,[True])):
            with self.assertRaises(ValueError):
                experiment(seed,inputs)
        with patch.dict("os.environ",{"VERCEL_GIT_COMMIT_SHA":"b"*40}):
            program,_,seed,inputs,benchmark,_,commit=experiment(42,[5700])
        self.assertEqual(program,rpc.source(42,5700))
        key=lab.seed(program=program,seed=seed,inputs=json.loads(inputs),benchmark=benchmark)
        with store.database(lab.path,write=True) as db:
            db.execute("UPDATE org_compute SET code_commit=? WHERE id=?",(commit,key))
        self.assertEqual(lab.receipt(key)["samples"],0)
        vector=[42,5700,3,12,1,1]+[-1]*5+[1066]+[-1]*10
        for bad in (vector[:-1],vector+[0],[41]+vector[1:],[42,57057]+vector[2:],
                    vector[:6]+[1066]+vector[7:],vector[:-1]+[-1.0],vector[:6]+[-1]*16):
            with self.assertRaises(ValueError):
                lab.exchange(jobs.NOW+1,job=key,output=json.dumps(bad))
        self.assertEqual(lab.receipt(key)["state"],"running")
        lab.exchange(jobs.NOW+1,job=key,output=json.dumps(vector))
        original=lab.receipt(key)
        self.assertEqual((original["outcome"],original["code_commit"]),("negative","b"*40))
        for seed,chain in ((43,5700),(42,57057)):
            program,_,current,inputs,benchmark,_,_=experiment(seed,[chain])
            old=lab.seed(state="queued",program=program,seed=current,inputs=json.loads(inputs),benchmark=benchmark)
            other=lab.receipt(old)
            self.assertEqual(other["state"],"queued")
            self.assertNotEqual(other["input_sha256"],original["input_sha256"])
            self.assertNotEqual(other["code_sha256"],original["code_sha256"])

    def test_a_positive_lookup_cannot_stand_in_for_the_reader(self):
        lab=jobs.NumericTrials()
        self.addCleanup(lab.doCleanups)
        lab.setUp()
        from studio import org_benchmark
        original=lab.seed(program=org_benchmark.source(42),seed=42,inputs=[2],benchmark="lookup-v1")
        lab.exchange(jobs.NOW+1,job=original,output=json.dumps([42,4096,256,7660639,7660639,3,12,0,1]+[4,2]*5))
        self.assertEqual(lab.receipt(original)["outcome"],"positive")
        with store.database(lab.path) as db:
            context=dict(compute_pool=dict(recent=[lab.receipt(original)]))
            choice=dict(kind="review",title="Check zksys-rpc-v1",evidence_jobs=[original],trial_check="meet_target",
                        minimum_executions=1,benchmark_minimums={rpc.NAME:1})
            with self.assertRaises(store.Conflict):
                org_evidence.prepare(db,context,choice)
            with self.assertRaises(store.Conflict):
                org_evidence.prepare(db,context,dict(choice,title="Check lookup-v1"))
            matched=dict(choice,benchmark_minimums={"lookup-v1":1})
            self.assertTrue(org_evidence.prepare(db,context,matched)[0])

    def test_negative_control_through_member_review_and_withdrawal(self):
        lab=receipts.Evidence()
        self.addCleanup(lab.doCleanups)
        lab.setUp()
        with lab.write() as db:
            db.execute("UPDATE org_control SET enabled=1")
            now=quality.NOW
            org_fleet.sample(db,"fixture",1,"Offline CPU",now,{},offer=True)
            def offer(actor):
                who=store.member(db,actor)
                ctx,schema=lab.fixture.offer(db,actor)
                guide=org_compute.attach(db,who,now,ctx,schema)
                self.assertIn("zksys-rpc-v1",guide)
                org_sessions.attach(db,who,now,ctx,schema)
                return who,ctx
            for n,actor in enumerate(("engineering","engineering","marketing"),1):
                who,ctx=offer(actor)
                request=dict(action="cpu",job=0,purpose="Offline Genesis control",program=rpc.NAME,seed=42,inputs=[5700])
                if n==3:
                    request.update(fresh=True,job=2,program="",seed=-1,inputs=[])
                self.assertEqual(org_compute.stage(db,who,n,now,ctx,request),n)
                if n!=2:
                    self.assertEqual(org_compute.exchange(db,now,actor,"cpu",{})["job"],n)
                    vector=[42,5700,3,12,1,1]+[-1]*5+[1066]+[-1]*10
                    org_compute.exchange(db,now+1,actor,"cpu",dict(job=n,output=store.compact(vector)))
                now+=2
            owner=org_compute.overview(db,now)["jobs"]
            _,ctx=offer(quality.AUTHOR)
            self.assertEqual(ctx["compute_pool"]["recent"],owner)
            self.assertEqual(db.execute("""SELECT count(*) FROM org_notes WHERE source='Compute receipt'
                AND body LIKE '%10/16 synthetic RPC cases matched%' AND title LIKE '%negative'""").fetchone()[0],2)
            task=dict(title="Review zksys-rpc-v1",verify="Confirm the negative control misses its target.",
                      targets=[dict(subject="Offline reader",test="Did both runs miss the target?",accept="yes")],
                      minimum_executions=2,trial_check="miss_target",benchmark_minimums={rpc.NAME:2})
            with self.assertRaises(store.Conflict):
                lab.trial_task(db,ctx,[1,2],**task)
            job=lab.trial_task(db,ctx,[2,3],**task)
            row=db.execute("SELECT * FROM org_sessions WHERE id=?",(job,)).fetchone()
            assignment=org_quality.assignment(db,row)
            trials=assignment["compute_trials"]
            self.assertEqual([r["execution_id"] for r in trials],[1,3])
            for r in trials:
                for k in ("fixture","metric","unit","value","target","outcome","failed_cases"):
                    self.assertEqual(r[k],owner[0][k])
            plan=cloud_agents.plan(dict(row,**assignment,history="",memory=""))
            self.assertIn("synthetic",plan["agent"]["instructions"])
            finding="Offline reader matched 10/16 synthetic cases on execution IDs 1 and 3."
            lab.fixture.finish(db,job,"[1 yes] "+finding,helpers=0)
            review,=lab.fixture.offer(db,lab.boss)[0]["quality_inbox"]
            self.assertEqual(review["compute_trials"],trials)
            self.assertFalse(org_evidence.satisfied(dict(review,trial_check="meet_target")))
            self.assertEqual(review["benchmark_minimums"],{rpc.NAME:2})
            self.assertTrue(org_evidence.satisfied(dict(review,title="Review lookup-v1")))
            self.assertFalse(org_evidence.satisfied(dict(review,benchmark_minimums={"lookup-v1":2})))
            vote=quality.vote(job,evidence=[dict(target=1,disposition="yes",quote=finding)])
            self.assertEqual(lab.fixture.review(db,vote),"met")
            self.assertEqual(dict(org_growth._at_work(db,quality.AUTHOR)),{"verified":1})
            note=db.execute("SELECT note FROM org_compute WHERE id=1").fetchone()[0]
            org_knowledge.withdraw(db,note,now=now+1)
        with lab.write() as db:
            self.assertEqual([r["id"] for r in org_compute.distinct_evidence(db,[1,2,3])],[3])
            self.assertFalse(org_evidence.current(db,job))
            self.assertNotIn("verified",dict(org_growth._at_work(db,quality.AUTHOR)))
