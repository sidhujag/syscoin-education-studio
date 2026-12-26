"""Retained historical numeric receipts, never an authorization to start hosted compute."""
from hashlib import sha256
import json
from unittest import TestCase
from unittest.mock import patch

from studio import org_benchmark, org_compute as pool, org_knowledge, org_store as store
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace
from tests.native_pg_metrics import trace_statements

NOW=1_800_000_000
ACTOR="protocol-research"
WORKER="fixture-alpha"
IMAGE="sha256:"+"0"*64


class NumericTrials(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            guard=self.enterContext(patch(target,side_effect=AssertionError("Receipt only.")))
            self.addCleanup(guard.assert_not_called)
        self.path=seeded_roster.init(self,NOW)

    def seed(self,*,state="running",now=NOW,actor=ACTOR,worker=WORKER,device="cpu",
             program="print(4)",seed=None,inputs=(),benchmark="",expiration=150):
        """Synthetic prior row entered directly; no current admission or lease."""
        with store.database(self.path,write=True) as db:
            key=db.execute("SELECT coalesce(max(id),0)+1 FROM org_compute").fetchone()[0]
            db.execute("""INSERT INTO org_compute(id,actor,turn,epoch,policy,created,device,
                purpose,program,fingerprint,state,worker,started,deadline,execution_id,seed,inputs,benchmark,image)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (key,actor,key,store.settings(db)["epoch"],pool.policy(db)["revision"],now,
                 device,"Prior approved numeric fixture",program,sha256(program.encode()).hexdigest(),state,
                 worker if state=="running" else "",now if state=="running" else 0,now+expiration,
                 key if state=="running" else None,seed,store.compact(list(inputs)),benchmark,IMAGE))
            return key

    def exchange(self,now=NOW,worker=WORKER,device="cpu",**data):
        with store.database(self.path,write=True) as db:
            return pool.exchange(db,now,worker,device,data,accept=False,image=IMAGE)

    def receipt(self,ident):
        with store.database(self.path) as db:
            return pool.evidence(db,ident)

    def alias(self,original):
        with store.database(self.path,write=True) as db:
            key=db.execute("SELECT coalesce(max(id),0)+1 FROM org_compute").fetchone()[0]
            db.execute("""INSERT INTO org_compute(id,actor,turn,epoch,policy,created,device,purpose,program,
                fingerprint,state,started,finished,output,note,execution_id)
                SELECT %s,'engineering',%s,epoch,policy,created+20,device,purpose,program,fingerprint,
                    'completed',started,finished,output,note,id FROM org_compute WHERE id=%s""",(key,key,original))
            return key

    def test_existing_claim_is_exact_completion_only_and_cannot_be_replayed(self):
        job=self.seed()
        for output in ("[]","[true]","NaN","1e25","[null]",json.dumps([4]*65),"0"*2201):
            with self.subTest(output=output[:10]),self.assertRaises(ValueError):
                self.exchange(NOW+1,job=job,output=output)
        for worker,device in (("other","cpu"),(WORKER,"gpu")):
            with self.assertRaises(PermissionError):
                self.exchange(NOW+1,worker,device,job=job,output="4")
        self.assertEqual(self.exchange(NOW+1,job=job,output="4"),{"ok":True})
        self.assertEqual(self.exchange(NOW+2,job=job,output="4"),{"ok":True})
        with self.assertRaises(PermissionError):
            self.exchange(NOW+3,job=job,output="5")
        receipt=self.receipt(job)
        self.assertEqual((receipt["finished"],receipt["output"],receipt["samples"]),(NOW+1,"[4]",1))
        self.assertEqual(self.exchange(NOW+3),{"stop":True})

    def test_legacy_queued_work_never_receives_another_claim(self):
        job=self.seed(state="queued")
        self.assertEqual(self.exchange(),{"stop":True})
        result=self.receipt(job)
        self.assertEqual((result["state"],result["samples"],result["execution_id"]),("cancelled",0,None))

    def test_expired_claim_is_unknown_and_late_packet_cannot_change_history(self):
        job=self.seed(expiration=5)
        self.assertTrue(self.exchange(NOW+5,job=job,output="4")["expired"])
        first=self.receipt(job)
        self.assertEqual((first["state"],first["samples"],first["artifact_sha256"]),("unknown",0,None))
        self.assertTrue(self.exchange(NOW+6,job=job,output="7")["expired"])
        self.assertEqual(self.receipt(job),first)

    def test_failed_has_no_measurement(self):
        ident=self.seed()
        self.exchange(NOW+1,job=ident,output="failed")
        r=self.receipt(ident)
        self.assertEqual((r["state"],r["samples"],r["artifact_sha256"]),("failed",0,None))

    def test_aliases_share_execution_evidence_and_withdrawal(self):
        ident=self.seed()
        self.exchange(NOW+1,job=ident,output="0.375")
        alias=self.alias(ident)
        original,reused=self.receipt(ident),self.receipt(alias)
        self.assertEqual((original["samples"],reused["samples"]),(1,0))
        self.assertTrue(reused["reused"])
        for k in ("execution_id","execution_actor","started","finished","code_sha256","artifact_sha256",
                  "input_sha256","environment","output"):
            self.assertEqual(original[k],reused[k],k)
        with store.database(self.path,write=True) as db:
            self.assertEqual(pool.distinct_evidence(db,[alias,ident,alias]),[original])
            note,=db.execute("SELECT note FROM org_compute WHERE id=%s",(ident,)).fetchone()
            self.assertNotEqual(note,0)
            org_knowledge.withdraw(db,note,now=NOW+3)
        self.assertIsNone(self.receipt(ident))
        self.assertIsNone(self.receipt(alias))

    def test_legacy_alias_without_origin_never_invents_execution(self):
        ident=self.seed()
        self.exchange(NOW+1,job=ident,output="4")
        alias=self.alias(ident)
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_compute SET execution_id=NULL,finished=%s,started=0 WHERE id=%s",(NOW+20,alias))
        a=self.receipt(alias)
        self.assertTrue(a["reused"])
        self.assertIsNone(a["execution_id"])
        self.assertIsNone(a["finished"])
        self.assertEqual(a["samples"],0)
        with store.database(self.path) as db:
            self.assertEqual(len(pool.distinct_evidence(db,[ident,alias])),1)

    def test_readback_preserves_precise_values_and_no_host_or_code(self):
        job=self.seed()
        raw="[1.35e-412,1000000000000000000.125,1.35e-112,-0.0]"
        self.exchange(NOW+1,job=job,output=raw)
        prior=self.receipt(job)["output"]
        self.assertIn("1000000000000000000.125",prior)
        self.assertIn("1.35e-412",prior.lower())
        with store.database(self.path) as db:
            current=pool.overview(db,NOW+2)["jobs"]
        self.assertEqual(current[0]["output"],prior)
        self.assertNotIn(WORKER,str(current))
        self.assertNotIn("print(",str(current))

    def test_prior_rental_graph_keeps_embedded_seed_and_vector_shape(self):
        graph='[["uniform",20,12],["mean","$0"],["pack","$1",1]]'
        job=self.seed(program=graph,device="gpu")
        with self.assertRaises(ValueError):
            self.exchange(device="gpu",job=job,output="4")
        self.exchange(device="gpu",job=job,output="[0.4,1]")
        self.assertEqual(self.receipt(job)["seed"],12)
        self.assertEqual(self.receipt(job)["seeds"],[12])
        self.assertEqual(self.receipt(job)["environment"]["runner"],"vector-float32")
        self.assertEqual(self.exchange(device="gpu"),{"stop":True})

    def test_original_benchmark_counts_are_verified_and_negative_not_lost(self):
        numbers=[42,4096,256,7660639,7660639,3,12,0,1]+[4,2]*5
        for target,expected in ((2,"positive"),(3,"negative")):
            job=self.seed(program=org_benchmark.NAME,benchmark=org_benchmark.NAME,seed=42,inputs=[target])
            for bad in (numbers[:-1],[43]+numbers[1:],numbers[:4]+[0]+numbers[5:],
                        numbers[:-1]+[0],numbers[:-1]+[1.0]):
                with self.assertRaises(ValueError):
                    self.exchange(job=job,output=json.dumps(bad))
            self.exchange(job=job,output=json.dumps(numbers))
            r=self.receipt(job)
            self.assertEqual((r["outcome"],r["samples"],r["successes"]),(expected,1,int(target==2)))
            self.assertEqual(json.loads(r["output"]),numbers)

    def test_reopen_does_not_modify_receipt(self):
        ident=self.seed()
        self.exchange(NOW+1,job=ident,output="4")
        before=self.receipt(ident)
        previous=self.path
        self.path=reopen_workspace(self,previous)
        previous.pool.close()
        with store.database(self.path,write=True) as db:
            with trace_statements() as queries:
                pool.expire(db,NOW+2)
                pool.expire(db,NOW+2)
            self.assertFalse(any(q.lstrip().upper().startswith(("CREATE","ALTER","UPDATE","INSERT","DROP"))
                                 for q in queries),queries)
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual(pool.overview(db,NOW+2)["jobs"][0],before)
        self.assertEqual(self.receipt(ident),before)
