"""Explicit prior rollout receipts: owner reconciliation, never launch a new operation."""
from unittest import TestCase

from studio import cloud_briefing, cloud_view, org_grants, org_operations, org_store as store
from studio.org_rpc_runbook import Receipt
from tests import test_service_plane_receipts as prior
from tests.borrowed_fixture import setup_fixture


class HistoricalOperations(TestCase):
    def setUp(self):
        self.f=setup_fixture(self,prior.RetiredReceipts())

    def expired_dispatch(self):
        # An old dispatch ended without a verified response. Record the exact
        # interrupted receipt locally and keep the reservation until settlement.
        f=self.f
        claim=f.seed("dispatch",deadline=f.now-1)
        row,record,usage=f.read()
        self.assertEqual((row["state"],record["outcome"],usage),("dispatch","pending",(0,100,1)))
        self.assertLess(row["deadline"],f.now)
        self.assertFalse(f.scheduled())
        with store.database(f.path,write=True) as db:
            org_operations.report(db,f.now,row,Receipt("unknown","worker_interrupted",(),0,True))
        row,record,usage=f.read()
        self.assertEqual((row["state"],row["reason"],record["outcome"],record["spent_micros"],usage),
                         ("unknown","worker_interrupted","unknown",None,(0,100,1)))
        self.assertFalse(f.scheduled())
        return claim

    def notice(self):
        return [item for item in cloud_briefing.read(self.f.service.swarm,self.f.now)["items"]
                if item["category"]=="RPC rollout"]

    def test_expired_dispatch_after_replacement_reports_unconfirmed_outcome_to_owner(self):
        f=self.f
        claim=self.expired_dispatch()
        self.assertFalse(self.notice())
        with store.database(f.path,write=True) as db:
            successor=store.retire(db,f.now,store.member(db,"visual"),"Changed team",True)
        notice,=self.notice()
        self.assertIn("Outcome unconfirmed",notice["title"])
        self.assertEqual(notice["lead_id"],"visual")
        row,receipt,usage=f.read()
        self.assertEqual((receipt["actor"],usage),("visual",(0,100,1)))
        self.assertEqual(self.notice(),[notice])
        self.assertNotIn(row["reference"],str(notice))
        self.assertNotIn(row["target"],str(notice))
        self.assertNotIn("Outcome unconfirmed",str(cloud_view.snapshot(f.service.swarm,f.now)))
        with store.database(f.path,write=True) as db:
            self.assertIsNone(org_grants.find(db,f.now,successor,"rpc_rollout",row["scope"]))
            org_operations.reconcile(db,f.now,claim=claim,reference=row["reference"],serving="previous",
                                     spent_micros=12,journal_digest="a"*64)
        self.assertFalse(self.notice())
        self.assertEqual(f.read()[2],(12,0,1))
        settled=f.read()
        self.assertEqual(settled[0]["state"],"reconciled")
        self.assertFalse(f.scheduled())
        self.assertEqual(f.read(),settled)

    def test_retirement_after_verified_rollout_needs_no_owner_notice(self):
        f=self.f
        self.expired_dispatch()
        row,_,_=f.read()
        with store.database(f.path,write=True) as db:
            org_operations.reconcile(db,f.now,claim=row["claim"],reference=row["reference"],
                                     serving="candidate",spent_micros=70,journal_digest="a"*64)
            store.retire(db,f.now,store.member(db,"visual"),"Changed team",False)
        self.assertFalse(self.notice())
        self.assertEqual(f.read()[2],(70,0,1))
        self.assertFalse(f.scheduled())


class PostgresHistoricalOperations(HistoricalOperations):
    def expired_dispatch(self):
        claim=super().expired_dispatch()
        before=self.f.read()
        self.f.restart()
        self.assertEqual(self.f.read(),before)
        return claim
