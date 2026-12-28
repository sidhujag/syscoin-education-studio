"""Historical reservations remain exact; retirement never sends work."""
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_daemon, cloud_public, cloud_resources, org_grants, org_operations
from studio import org_store as store
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace


class RetiredReceipts(TestCase):
    now=1800000000

    def setUp(self):
        self.path=seeded_roster.init(self,self.now)
        self.service=SimpleNamespace(swarm=SimpleNamespace(db_path=self.path,org_shutdown=Event()))
        for symbol in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            guard=self.enterContext(patch(symbol,side_effect=AssertionError("Receipt-only test")))
            self.addCleanup(guard.assert_not_called)

    def restart(self):
        self.path=self.service.swarm.db_path=reopen_workspace(self,self.path)

    def seed(self,state="queued",receipt=None,deadline=None,epoch=None):
        """Restore an exact synthetic prior authorization/receipt, not a live queue."""
        with store.database(self.path,write=True) as db:
            scope="fixture-receipt"
            target=dict(action="rpc_rollout",target=scope,minimum_micros=100,label="Prior operation")
            grant=org_grants.manage(db,self.now,dict(action="grant",operation="rpc_rollout",actor="visual",
                team=False,target=scope,day_limit=2,expires_at=self.now+3600,max_micros=100,limit_micros=140,
                evidence="prior approval",remedy="prior remedy",confirm=True),[target])
            ref="prior-reference"
            claim=org_grants.claim(db,self.now,"visual","rpc_rollout",scope,"rpc-prior",evidence=ref,
                                   grant_id=grant["id"],max_micros=100)
            self.assertIsNotNone(claim)
            org_operations._install(db)
            db.execute("""INSERT INTO org_operations(id,job_id,actor,target,peer,scope,plan,reference,claim,epoch,created,
                       deadline,state,updated,receipt) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                       (1,"prior","visual","testnet-rpc-a","testnet-rpc-b",scope,"{}",ref,claim,
                        store.settings(db)["epoch"] if epoch is None else epoch,self.now,
                        deadline,state,self.now,store.compact(receipt or {})))
        return claim

    def read(self):
        with store.database(self.path) as db:
            row=dict(db.execute("SELECT * FROM org_operations").fetchone())
            claim=dict(db.execute("SELECT * FROM org_grant_claims WHERE id=%s",(row["claim"],)).fetchone())
            return row,claim,tuple(org_grants._usage(db,self.now,claim["grant_id"]))

    def scheduled(self):
        with store.database(self.path) as db:
            return list(cloud_daemon._external(db,self.service.swarm,self.now))

    def test_old_queue_never_enters_current_service_scheduler(self):
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
        self.seed()
        self.restart()
        before=self.read()
        self.assertEqual(before[2],(0,100,1))
        self.assertEqual(self.scheduled(),[])
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=0,epoch=epoch+1")
        self.assertEqual(self.scheduled(),[])
        self.assertEqual(self.read(),before)
        self.service.swarm.org_shutdown.set()
        self.assertEqual(self.scheduled(),[])
        self.assertEqual(self.read(),before)

    def test_exact_retained_unknown_receipt_and_explicit_reconciliation(self):
        claim=self.seed("unknown",receipt=dict(known_cost_micros=30,cost_unconfirmed=True))
        with store.database(self.path,write=True) as db:
            self.assertTrue(org_grants.finish(db,self.now,claim,"unknown",spent_micros=30))
        self.restart()
        row,record,usage=self.read()
        self.assertEqual((row["state"],record["outcome"],usage),("unknown","unknown",(30,70,1)))
        self.assertEqual(self.scheduled(),[])
        with store.database(self.path,write=True) as db:
            with self.assertRaises(store.Conflict):
                org_operations.reconcile(db,self.now,claim=claim,reference="wrong",serving="candidate",
                                         spent_micros=70,journal_digest="a"*64)
            org_operations.reconcile(db,self.now,claim=claim,reference=row["reference"],serving="candidate",
                                     spent_micros=70,journal_digest="a"*64)
            with self.assertRaises(store.Conflict):
                org_operations.reconcile(db,self.now,claim=claim,reference=row["reference"],serving="candidate",
                                         spent_micros=70,journal_digest="a"*64)
        self.restart()
        row,record,usage=self.read()
        self.assertEqual((row["state"],record["outcome"],usage),("reconciled","succeeded",(70,0,1)))
        self.assertEqual(self.scheduled(),[])

    def test_retired_owner_notice_keeps_prior_identity_and_private_receipt_hidden(self):
        claim=self.seed("unknown",receipt=dict(known_cost_micros=30,private="private receipt"))
        with store.database(self.path,write=True) as db:
            org_grants.finish(db,self.now,claim,"unknown",spent_micros=30)
            self.assertEqual(list(org_operations.owner_notices(db)),[])
            db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id='visual'",(self.now+1,))
        self.restart()
        before=self.read()
        with store.database(self.path) as db:
            notice,=org_operations.owner_notices(db)
            self.assertEqual((notice["id"],notice["lead_id"],notice["status"],notice["updated_at"]),
                             (1,"visual","blocked",self.now+1))
            self.assertNotIn("private receipt",str(notice))
        self.assertEqual(self.read(),before)
        self.assertEqual(self.scheduled(),[])

    def test_retired_central_setup_and_paid_verification_rejected_before_any_access(self):
        with patch("studio.cloud_resources._database",side_effect=AssertionError("No vault access")) as vault:
            for action in ("save","reconcile"):
                with self.assertRaisesRegex(ValueError,"independent agents"):
                    cloud_public.edit(self.service,dict(action=action))
            for action in ("approve_registration","attach_registration","verify_registration"):
                with self.assertRaisesRegex(ValueError,"Agents manage"):
                    cloud_resources.edit(self.service,dict(action=action))
        vault.assert_not_called()

    def test_prior_public_reservation_remains_unknown_without_provider_scheduler(self):
        with store.database(self.path,write=True) as db:
            scope="x:123"
            target=dict(action="social_read",target=scope,minimum_micros=100,label="Prior read")
            grant=org_grants.manage(db,self.now-200,dict(action="grant",operation="social_read",actor="visual",
                team=False,target=scope,day_limit=2,expires_at=self.now+3600,max_micros=100,limit_micros=140,
                evidence="prior approval",remedy="prior remedy",confirm=True),[target])
            claim=org_grants.claim(db,self.now-200,"visual","social_read",scope,"prior-read",evidence="prior-ref",
                                   grant_id=grant["id"],max_micros=100)
            self.assertTrue(org_grants.finish(db,self.now,claim,"unknown"))
        self.restart()
        self.assertEqual(self.scheduled(),[])
        with store.database(self.path) as db:
            self.assertEqual(tuple(org_grants._usage(db,self.now,grant["id"])),(0,100,1))
            self.assertEqual(db.execute("SELECT outcome FROM org_grant_claims WHERE id=%s",(claim,)).fetchone()[0],"unknown")
