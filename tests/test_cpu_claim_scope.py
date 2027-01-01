"""Claim one actual signed CPU job without opening unrelated current roster paths."""
from contextlib import contextmanager
from time import perf_counter
from unittest import TestCase
from unittest.mock import patch

from studio import org_arrivals, org_peer_access as access, org_peer_compute as cpu, org_roster
from tests.borrowed_fixture import setup_fixture
from tests.native_pg_metrics import measure_reads
from tests.test_peer_compute import Queue, NOW, SLOT, IMAGE, PROGRAM, PURPOSE, wire


@contextmanager
def original_claim_view():
    current=cpu._View
    def full(db,now,deployment="",*,actors=None):
        # The existing expiry sweep uses its own no-deployment bounded view.
        return current(db,now,deployment,actors=None if deployment=="fixture" else actors)
    with patch.object(cpu,"_View",side_effect=full):
        yield


class CpuClaimScope(TestCase):
    def test_sparse_signed_queue_claim_and_receipt(self):
        self._check(0)

    def test_dense_signed_queue_claim_and_receipt(self):
        self._check(1000)

    def _check(self,count):
        f=setup_fixture(self,Queue())
        f.grant(limit=3)
        actor=f.member.actor
        with f.write() as db:
            if count:
                db.executemany(org_roster._INSERT,((f"cpu-other-{i:05d}","coordinator","studio","staff",
                    f"Other CPU reader {i:05d}","Reviewer","Global","","",NOW) for i in range(count)))
                db.execute("ANALYZE org_members,org_arrivals,org_reading")
            wide=cpu._View(db,NOW,"fixture")
            narrow=cpu._View(db,NOW,"fixture",actors=[actor])
            self.assertEqual(wide.members[actor],narrow.members[actor])
            self.assertEqual(wide.hosts[SLOT],narrow.hosts[SLOT])
            self.assertEqual(set(narrow.members),{actor})
            self.assertGreaterEqual(len(wide.scope._members),count+4)
            self.assertEqual(set(narrow.scope._members),{actor,"protocol","engineering","coordinator"})
            grant=cpu._grant(db,1)
            self.assertEqual(wide.state(grant),narrow.state(grant))
            self.assertEqual(narrow.state(grant),"active")

            def signed(now,**data):
                packet=f.member.sign(**data)
                reply=org_arrivals.exchange(db,now,packet,handler=True,deployment="fixture")
                return wire._verify(f.member.workspace,b"reply",reply)["result"]

            def submit(now,operation):
                return signed(now,action="submit",grant=f.token,operation=operation,
                              purpose=PURPOSE,program=PROGRAM)

            def settle(job,task,now):
                self.assertEqual(task,dict(peer=True,job=job["id"],program=PROGRAM,image=IMAGE))
                self.assertTrue(cpu.eligible(db,now,SLOT,1,task,deployment="fixture"))
                self.assertTrue(cpu.preflight(db,now,SLOT,1,task,deployment="fixture"))
                self.assertFalse(cpu.preflight(db,now,SLOT,1,task,deployment="fixture"))
                self.assertTrue(cpu.finish(db,now+1,SLOT,1,task,"[10,4]"))
                self.assertFalse(cpu.finish(db,now+1,SLOT,1,task,"[10,4]"))
                receipt=signed(now+2,action="pull",grant=f.token,id=job["id"])
                self.assertEqual((receipt["state"],receipt["output"]),("completed","[10,4]"))
                self.assertEqual(cpu.inspect(db,now+2,job["id"])["request"],receipt["request"])
                self.assertEqual(signed(now+2,action="pull",grant=f.token,id=job["id"]),receipt)
                return receipt

            first=submit(NOW,"old-claim")
            start=perf_counter()
            with original_claim_view(),measure_reads() as before:
                old=cpu.claim(db,NOW,SLOT,1,IMAGE,deployment="fixture")
            old_s=perf_counter()-start
            first_receipt=settle(first,old,NOW)
            second=submit(NOW+2,"current-claim")
            start=perf_counter()
            with patch.object(access,"_full_roster",wraps=access._full_roster) as whole,measure_reads() as after:
                actual=cpu.claim(db,NOW+2,SLOT,1,IMAGE,deployment="fixture")
            new_s=perf_counter()-start
            whole.assert_not_called()
            second_receipt=settle(second,actual,NOW+2)
            self.assertEqual({k:v for k,v in old.items() if k!="job"},
                             {k:v for k,v in actual.items() if k!="job"})
            self.assertNotEqual(first["id"],second["id"])
            self.assertEqual(first_receipt["output_sha256"],second_receipt["output_sha256"])
            self.assertEqual(first_receipt["program_sha256"],second_receipt["program_sha256"])
            self.assertEqual(first_receipt["grant_id"],second_receipt["grant_id"])
            self.assertEqual(cpu._grant(db,1)["used"],2)
            self.assertIsNone(cpu.claim(db,NOW+4,SLOT,1,IMAGE,deployment="fixture"))
            print("CPU_CLAIM_SCOPE_PG",dict(unrelated=count,
                before=dict(queries=len(before.statements),blocks=before.blocks,traced_s=round(old_s,4)),
                after=dict(queries=len(after.statements),blocks=after.blocks,traced_s=round(new_s,4))),flush=True)
            if count:
                self.assertLess(after.blocks,before.blocks)
