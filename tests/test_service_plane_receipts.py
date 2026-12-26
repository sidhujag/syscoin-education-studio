"""Historical reservations remain exact; retirement never sends work."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_operations as worker, cloud_public, cloud_resources, org_grants, org_operations, org_public
from studio import org_store as store
from tests import seeded_roster


class RetiredReceipts(TestCase):
    now=1800000000

    def setUp(self):
        self.path=Path(self.enterContext(TemporaryDirectory()))/"workspace.db"
        seeded_roster.init(self.path,self.now)
        self.service=SimpleNamespace(swarm=SimpleNamespace(db_path=self.path,org_shutdown=Event()))
        for symbol in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            guard=self.enterContext(patch(symbol,side_effect=AssertionError("Receipt-only test")))
            self.addCleanup(guard.assert_not_called)

    def use_workspace(self,pool):
        from studio import pg_workspace
        with patch.object(pg_workspace,"_initial_image",return_value=self.path.read_bytes()):
            self.path=self.service.swarm.db_path=pg_workspace.Workspace(pool,None)

    def restart(self):
        from studio import pg_workspace
        if isinstance(self.path,pg_workspace.Workspace):
            self.path=self.service.swarm.db_path=pg_workspace.Workspace(self.path.pool,None)
        else:
            seeded_roster.init(self.path,self.now)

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
            db.execute("""INSERT INTO org_operations(job_id,actor,target,peer,scope,plan,reference,claim,epoch,created,
                       deadline,state,updated,receipt) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       ("prior","visual","testnet-rpc-a","testnet-rpc-b",scope,"{}",ref,claim,
                        store.settings(db)["epoch"] if epoch is None else epoch,self.now,
                        deadline,state,self.now,store.compact(receipt or {})))
        return claim

    def read(self):
        with store.database(self.path) as db:
            row=dict(db.execute("SELECT * FROM org_operations").fetchone())
            claim=dict(db.execute("SELECT * FROM org_grant_claims WHERE id=?",(row["claim"],)).fetchone())
            return row,claim,tuple(org_grants._usage(db,self.now,claim["grant_id"]))

    def tick(self):
        return worker.tick(self.service,clock=lambda:self.now)

    def test_old_queued_claim_released_only_after_stop_or_obsolete_epoch(self):
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
        self.seed()
        self.restart()
        self.assertFalse(self.tick())
        self.assertEqual(self.read()[2],(0,100,1))
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET epoch=epoch+1")
        self.assertTrue(self.tick())
        row,claim,usage=self.read()
        self.assertEqual((row["state"],claim["outcome"],usage),("held","failed",(0,0,1)))
        self.assertFalse(self.tick())

    def test_expired_dispatch_is_unknown_no_retry_customer_budget_still_reserved(self):
        claim=self.seed("dispatch",deadline=self.now-1)
        self.restart()
        self.assertTrue(self.tick())
        row,record,usage=self.read()
        self.assertEqual((row["state"],record["outcome"],record["spent_micros"],usage),
                         ("unknown","unknown",None,(0,100,1)))
        self.restart()
        self.assertFalse(self.tick())
        with store.database(self.path,write=True) as db:
            with self.assertRaises(store.Conflict):
                org_operations.reconcile(db,self.now,claim=claim,reference="wrong",serving="candidate",
                                         spent_micros=70,journal_digest="a"*64)
            org_operations.reconcile(db,self.now,claim=claim,reference=row["reference"],serving="candidate",
                                     spent_micros=70,journal_digest="a"*64)
        row,record,usage=self.read()
        self.assertEqual((row["state"],record["outcome"],usage),("reconciled","succeeded",(70,0,1)))
        self.assertFalse(self.tick())

    def test_shutdown_stops_even_receipt_settlement(self):
        self.seed()
        self.service.swarm.org_shutdown.set()
        self.assertFalse(self.tick())
        self.assertEqual(self.read()[0]["state"],"queued")

    def test_saved_partial_cost_remains_until_exact_reconciliation(self):
        self.seed("dispatch",deadline=self.now-1,receipt=dict(state="unknown",reason="worker_interrupted",
            stages=[],known_cost_micros=30,cost_unconfirmed=True))
        self.assertTrue(self.tick())
        self.assertEqual(self.read()[2],(30,70,1))

    def test_retired_central_setup_and_paid_verification_rejected_before_any_access(self):
        with patch("studio.cloud_resources._database",side_effect=AssertionError("No vault access")) as vault:
            for action in ("save","reconcile"):
                with self.assertRaisesRegex(ValueError,"independent agents"):
                    cloud_public.edit(self.service,dict(action=action))
            for action in ("approve_registration","attach_registration","verify_registration"):
                with self.assertRaisesRegex(ValueError,"Agents manage"):
                    cloud_resources.edit(self.service,dict(action=action))
        vault.assert_not_called()

    def test_expired_public_claim_preserved_without_provider_reconciliation(self):
        with store.database(self.path,write=True) as db:
            for stmt in org_public.SCHEMA:db.execute(stmt)
            scope="x:123"
            target=dict(action="social_read",target=scope,minimum_micros=100,label="Prior read")
            grant=org_grants.manage(db,self.now-200,dict(action="grant",operation="social_read",actor="visual",
                team=False,target=scope,day_limit=2,expires_at=self.now+3600,max_micros=100,limit_micros=140,
                evidence="prior approval",remedy="prior remedy",confirm=True),[target])
            claim=org_grants.claim(db,self.now-200,"visual","social_read",scope,"prior-read",evidence="prior-ref",
                                   grant_id=grant["id"],max_micros=100)
            db.execute("""INSERT INTO org_public_attempts(provider,account_id,revision,operation,claim,
                epoch,started,status,fee) VALUES('x','123',1,'verify',?,?,?,'checking',100)""",
                (claim,store.settings(db)["epoch"],self.now-200))
        self.assertTrue(cloud_public.tick(self.service,clock=lambda:self.now))
        self.assertFalse(cloud_public.tick(self.service,clock=lambda:self.now))
        with store.database(self.path) as db:
            self.assertEqual(tuple(db.execute("SELECT status,ended FROM org_public_attempts").fetchone()),
                             ("unknown",self.now))
            self.assertEqual(tuple(org_grants._usage(db,self.now,grant["id"])),(0,100,1))


class PostgresRetiredReceipts(RetiredReceipts):
    def setUp(self):
        from tests.pg_fixture import pg_pool
        pool=self.enterContext(pg_pool())
        super().setUp()
        self.use_workspace(pool)
