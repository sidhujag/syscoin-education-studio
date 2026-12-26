"""Offline zkSYS fixture and current native receipts, not hosted queue admission."""
from hashlib import sha256
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from scripts import benchmark_zksys
from studio import cloud_readings, operations, org_compute, org_evidence
from studio import org_knowledge, org_lineage, org_observations, org_rpc_benchmark as rpc, org_sessions
from studio import org_store as store
from tests import historical_session_fixture, test_org_compute as jobs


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

    def test_two_independent_local_processes_per_configuration(self):
        for chain in (57057,5700):
            report=benchmark_zksys.replay(42,chain)
            first,repeat=report["runs"]
            self.assertEqual((report["executions"],report["samples"],report["successes"]),
                             (2,2,2 if chain==57057 else 0))
            self.assertTrue(all("execution_id" not in row and "reused" not in row for row in report["runs"]))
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
                self.assertNotIn("cents",row)
                self.assertLessEqual(len(row["output"]),2200)
                self.assertEqual(len(json.loads(row["output"])),22)
                self.assertEqual(row["artifact_sha256"],sha256(row["output"].encode()).hexdigest())
                for k in ("python","architecture","output","artifact_sha256","code_sha256"):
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
        for seed,chain in ((-1,57057),(0,[]),(0,57057.0),(0,[57057,5700]),(0,1),(0,True)):
            with self.assertRaises(ValueError):
                rpc.source(seed,chain)
        seed,chain=42,5700
        program=rpc.source(seed,chain)
        key=lab.seed(program=program,seed=seed,inputs=[chain],benchmark=rpc.NAME)
        with store.database(lab.path,write=True) as db:
            db.execute("UPDATE org_compute SET code_commit=%s WHERE id=%s",("b"*40,key))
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
            old=lab.seed(state="queued",program=rpc.source(seed,chain),seed=seed,inputs=[chain],benchmark=rpc.NAME)
            other=lab.receipt(old)
            self.assertEqual(other["state"],"queued")
            self.assertNotEqual(other["input_sha256"],original["input_sha256"])
            self.assertNotEqual(other["code_sha256"],original["code_sha256"])

    def test_a_positive_lookup_cannot_stand_in_for_the_reader(self):
        from studio import org_benchmark
        lab=jobs.NumericTrials()
        self.addCleanup(lab.doCleanups)
        lab.setUp()
        original=lab.seed(program=org_benchmark.source(42),seed=42,inputs=[2],benchmark="lookup-v1")
        lab.exchange(jobs.NOW+1,job=original,output=json.dumps([42,4096,256,7660639,7660639,3,12,0,1]+[4,2]*5))
        receipt=lab.receipt(original)
        self.assertEqual(receipt["outcome"],"positive")
        with store.database(lab.path) as db:
            runs=org_compute.distinct_evidence(db,[original])
            rule=dict(trial_check="meet_target",minimum_executions=1,benchmark_minimums={rpc.NAME:1})
            self.assertFalse(org_evidence.proves(rule,runs))
            self.assertTrue(org_evidence.proves(dict(rule,benchmark_minimums={"lookup-v1":1}),runs))

    def test_negative_control_distinct_native_receipts_and_withdrawal(self):
        lab=jobs.NumericTrials()
        self.addCleanup(lab.doCleanups)
        lab.setUp()
        vector=[42,5700,3,12,1,1]+[-1]*5+[1066]+[-1]*10
        first=lab.seed(program=rpc.source(42,5700),seed=42,inputs=[5700],benchmark=rpc.NAME,actor="engineering")
        lab.exchange(jobs.NOW+1,job=first,output=store.compact(vector))
        alias=lab.alias(first)
        second=lab.seed(program=rpc.source(42,5700),seed=42,inputs=[5700],benchmark=rpc.NAME,actor="marketing",now=jobs.NOW+3)
        lab.exchange(jobs.NOW+4,job=second,output=store.compact(vector))
        rule=dict(trial_check="miss_target",minimum_executions=2,benchmark_minimums={rpc.NAME:2})
        with store.database(lab.path,write=True) as db:
            self.assertEqual(db.execute("""SELECT count(*) FROM org_notes WHERE source='Compute receipt'
                AND body LIKE '%10/16 synthetic RPC cases matched%' AND title LIKE '%negative'""").fetchone()[0],2)
            self.assertFalse(org_evidence.proves(rule,org_compute.distinct_evidence(db,[first,alias])))
            trials=org_compute.distinct_evidence(db,[alias,second])
            self.assertEqual([r["execution_id"] for r in trials],[first,second])
            for item in trials:
                self.assertEqual((item["value"],item["outcome"]),(10,"negative"))
                self.assertEqual(item["fixture"]["configured_chain_id"],5700)
                self.assertEqual(item["failed_cases"],["ordered","reversed","idle","zero","exact-limit","other-testnet"])
            self.assertFalse(org_evidence.proves(dict(rule,trial_check="meet_target"),trials))
            self.assertFalse(org_evidence.proves(dict(rule,benchmark_minimums={"lookup-v1":2}),trials))
            self.assertTrue(org_evidence.proves(rule,trials))
            note=db.execute("SELECT note FROM org_compute WHERE id=%s",(first,)).fetchone()[0]
            # Existing archived reader cites its own current compute source;
            # no hosted assignment, quality or inference writer is resurrected.
            archived,_=historical_session_fixture.seed_completed(db,jobs.NOW+5,"engineering",
                "Offline negative control matched ten of sixteen cases.")
            db.execute("INSERT INTO org_session_lookups VALUES(%s,%s,%s,%s)",
                       (archived,"@brief","",store.compact([note])))
            row=db.execute("SELECT * FROM org_sessions WHERE id=%s",(archived,)).fetchone()
            self.assertEqual(org_sessions.references(db,row),[note])
            self.assertTrue(org_sessions.sources_current(db,row,jobs.NOW+6,org_lineage.Inputs()))
            self.assertTrue(org_knowledge.withdraw(db,note,now=jobs.NOW+7))
            self.assertFalse(org_sessions.sources_current(db,row,jobs.NOW+8,org_lineage.Inputs()))
        with store.database(lab.path) as db:
            retained=org_compute.distinct_evidence(db,[first,alias,second])
            self.assertEqual([r["id"] for r in retained],[second])
            self.assertFalse(org_evidence.proves(rule,retained))
            self.assertIsNone(org_compute.evidence(db,first))
            self.assertIsNone(org_compute.evidence(db,alias))
