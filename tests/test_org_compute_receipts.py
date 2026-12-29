"""Independent compute evidence, reuse and withdrawal."""
from unittest import TestCase

from studio import org_compute, org_store as store
from tests import seeded_roster

NOW = 1_800_000_000


class ComputeReceipts(TestCase):
    def test_retained_negative_positive_alias_receipts_and_withdrawal(self):
        from studio import org_benchmark, org_knowledge
        workspace=seeded_roster.init(self,now=NOW)
        with store.database(workspace,write=True) as db:
            actor=store.member(db,"rpc")
            program=org_benchmark.source(42)
            jobs=[]
            # The central compute queue/admission was removed in favor of
            # signed peer CPU work. Test the retained real numeric receipt
            # reader over explicit completed synthetic execution records.
            for n in (0,2):
                t=NOW+2*n
                values=[42,4096,256,7660639,7660639,3,12,0,1]+[4+2*n,2]*5
                # Notes deduplicate by content. Keep each measured result in its receipt.
                output=store.compact(values)
                note=store.remember(db,t+1,"rpc","personal",actor,"note","Compute receipt",
                                    f"Recorded synthetic lookup-v1 result: {output}","Compute receipt")
                job=db.execute("""INSERT INTO org_compute(actor,epoch,policy,created,device,purpose,
                    program,fingerprint,state,worker,started,finished,output,note,fresh,seed,inputs,benchmark)
                    VALUES('rpc',1,0,%s,'cpu','Measure batched lookups',%s,'fixture','completed',
                        'fixture-worker',%s,%s,%s,%s,1,42,'[3]','lookup-v1') RETURNING id""",
                    (t,program,t,t+1,output,note)).fetchone()[0]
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
            requests=[alias,*jobs]
            self.assertCountEqual([r["execution_id"] for r in org_compute.distinct_evidence(db,requests)],jobs)
            note=db.execute("SELECT note FROM org_compute WHERE id=%s",(original,)).fetchone()[0]
            org_knowledge.withdraw(db,note,now=NOW+8)
            self.assertIsNone(org_compute.evidence(db,original))
            self.assertIsNone(org_compute.evidence(db,alias))
            self.assertIsNotNone(org_compute.evidence(db,jobs[1]))
            self.assertEqual(org_compute.distinct_evidence(db,requests),[org_compute.evidence(db,jobs[1])])
