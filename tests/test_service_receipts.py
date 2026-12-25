"""Synthetic service worker and owner evidence for retained requests. No remote calls."""
from hashlib import sha256
from unittest import TestCase

from studio import cloud_learning, org_grants, org_requests
from studio import org_store as store
from tests import test_org_requests as fixture

ACTOR=fixture.ACTOR
FINGERPRINT=sha256(b"synthetic-service-record-19").hexdigest()


class Receipts(TestCase):
    def setUp(self):
        self.f=fixture.Requests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()


    def read(self):
        with store.database(self.f.path) as db:
            db.execute("PRAGMA query_only=ON")
            return cloud_learning.view(db,self.f.now)["service_reviews"]

    def record(self,data):
        with store.database(self.f.path,write=True) as db:
            return cloud_learning.decide(db,self.f.now,data)

    def prior_receipt(self,state="succeeded",*,spent=25,receipt=True):
        """Seed a previously committed service receipt, never dispatch old epoch work."""
        with store.database(self.f.path,write=True) as db:
            row=db.execute("SELECT * FROM org_service_requests ORDER BY id DESC LIMIT 1").fetchone()
            self.assertIsNotNone(row)
            if row["state"]=="queued":
                db.execute("UPDATE org_service_requests SET state='dispatch',deadline=? WHERE id=?",
                           (self.f.now+120,row["id"]))
                row=db.execute("SELECT * FROM org_service_requests WHERE id=?",(row["id"],)).fetchone()
            digest=sha256(f"historical-receipt:{row['id']}:{state}".encode()).hexdigest() if receipt else ""
            org_requests.report(db,row,self.f.now,state,spent=spent,receipt=digest,
                response=store.compact({"state":"private-result"}) if state=="succeeded" else None)
        self.assertEqual(self.f.calls,0)

    def lost(self,*,args='{"id":"private-input"}'):
        self.assertIn("queued",self.f.seed(arguments=args))
        self.f.now+=121
        self.prior_receipt("unknown",spent=None,receipt=False)
        self.f.restart()
        self.assertFalse(self.f.tick())

    def review(self,index=0,**fields):
        row=self.read()[index]
        return dict(dict(action="service_review",id=row["id"],binding=row["binding"],
            evidence=FINGERPRINT,observation="recorded",confirm=True,request_id="owner-review"),**fields)

    def accounting(self):
        with store.database(self.f.path) as db:
            return tuple(org_grants._usage(db,self.f.now,self.f.grant["id"]))

    def test_lost_write_review_cannot_settle_refund_retry_or_create_work(self):
        f=self.f
        f.permit(action="service_write",limit_micros=500)
        self.lost()
        self.assertEqual(self.accounting(),(0,80,1))
        self.assertEqual(f.rows("SELECT plan,state,receipt,response FROM org_service_requests"),
                         [("","unknown","",None)])
        f.update("UPDATE org_events SET unread=0 WHERE kind='service'")
        row,=self.read()
        self.assertEqual((row["actor"],row["grant_id"],row["connection"],row["operation"]),
                         (ACTOR,f.grant["id"],"sample","check"))
        for value in ("private-input","synthetic-offline-example","api.example.invalid"):
            self.assertNotIn(value,str(row))
        request=self.review()
        receipt=self.record(request)
        self.assertEqual(self.accounting(),(0,80,1))
        f.restart(f.now+5)
        self.assertEqual(self.record(request),receipt)
        self.assertEqual(receipt["result"]["status"],"reviewed")
        self.assertNotIn("binding",self.read()[0])
        self.assertEqual(self.read()[0]["evidence"],FINGERPRINT)
        self.assertEqual(self.read()[0]["observation"],"recorded")
        with self.assertRaises(store.Conflict):self.record(dict(request,observation="declined"))
        with self.assertRaises(store.Conflict):self.record(dict(request,request_id="new"))
        f.update("UPDATE org_minds SET turns=turns+1 WHERE id=?",ACTOR)
        self.assertIn("held",f.seed())
        self.assertEqual(self.accounting(),(0,80,1))
        f.revoke()
        f.permit(action="service_write",limit_micros=500,expires_at=f.now+3600)
        self.assertIn("held",f.seed())
        self.assertEqual(self.accounting(),(0,0,0))
        self.assertFalse(f.tick())
        self.assertEqual(f.calls,0)
        self.assertEqual(f.rows("SELECT outcome,spent_micros FROM org_grant_claims"),[("unknown",None)])
        self.assertFalse(f.rows("SELECT id FROM org_work"))
        self.assertFalse(f.rows("SELECT message FROM org_chat_answers"))

    def test_partial_cost_late_signed_worker_receipt_remains_authoritative(self):
        f=self.f
        f.permit(action="service_compute")
        self.assertIn("queued",f.seed())
        self.prior_receipt("unknown",spent=None,receipt=False)
        self.assertEqual(self.read()[0]["state"],"unknown")
        self.record(self.review(observation="declined"))
        self.assertEqual(self.accounting(),(0,80,1))
        # An earlier authenticated late receipt settles cost even after the
        # owner reviewed an unknown outcome; it cannot become new delivery.
        self.prior_receipt("withheld",spent=25)
        self.assertEqual(self.accounting(),(25,0,1))
        self.assertEqual(f.calls,0)
        row,=self.read()
        self.assertEqual((row["state"],row["spent_micros"],row["observation"]),("withheld",25,"declined"))
        self.assertNotIn("binding",row)
        self.assertNotIn("response",row)
        self.assertFalse(f.rows("SELECT id FROM org_work"))

    def test_owner_cannot_inject_results_or_reuse_another_file(self):
        f=self.f
        self.assertEqual(self.read(),[])
        f.permit(limit_micros=500)
        self.lost()
        original=self.review()
        for fields in ({"id":2},{"id":True},{"confirm":1},{"binding":"old"},{"observation":"succeeded"},
                       {"evidence":"raw provider details"},{"evidence":"0"*64},{"evidence":sha256(b"").hexdigest()},
                       {"evidence":original["binding"]},{"spent_micros":0},{"response":{"ok":True}}):
            with self.subTest(fields=fields),self.assertRaises(ValueError):
                self.record(dict(original,**fields))
        self.assertEqual(f.rows("SELECT count(*) FROM org_receipts"),[(0,)])
        f.update("UPDATE org_minds SET turns=turns+1 WHERE id=?",ACTOR)
        self.lost(args='{"id":"second"}')
        self.record(original)
        self.assertEqual(self.read()[0]["id"],2)
        with self.assertRaises(store.Conflict):
            self.record(self.review(request_id="second"))
        self.assertEqual(self.accounting(),(0,160,2))
        self.assertEqual(f.calls,0)

    def test_partial_known_charge_and_unknown_delivery_stay_held(self):
        f=self.f
        f.permit()
        self.assertIn("queued",f.seed())
        self.prior_receipt("unknown",spent=23)
        self.assertEqual(self.accounting(),(23,57,1))
        self.record(self.review(observation="declined"))
        self.assertEqual(self.accounting(),(23,57,1))
        self.assertFalse(f.tick())


    def test_fresh_owner_only_local_review_across_cold_routes(self):
        from tests import test_cloud_learning
        if getattr(test_cloud_learning.OwnerRoute,"__unittest_skip__",False):
            self.skipTest("Requires the hosted HTTP dependencies.")
        self.f.permit(action="service_write")
        self.lost()
        decision=self.review()
        route=test_cloud_learning.OwnerRoute()
        self.addCleanup(route.doCleanups)
        route.setUp()
        route.swarm.db_path=self.f.path
        route.now=self.f.now
        route.http(decision,session="anonymous",status=401)
        route.http(session="viewer",status=403)
        route.http(decision,session="viewer",status=403)
        route.http(decision,session="old",status=428)
        self.assertNotIn("private-input",str(route.http()["service_reviews"]))
        route.http(dict(decision,binding="old"),status=409)
        result=route.http(decision)
        route.restart()
        route.http(decision,session="old",status=428)
        current=route.http(decision)
        self.assertEqual(current["result"],result["result"])
        self.assertEqual(current["service_reviews"][0]["state"],"unknown")
        self.assertEqual(current["grants"][0]["held_micros"],80)
        self.assertEqual(self.f.calls,0)


    def test_review_after_revoke_is_audit_only_and_a_late_receipt_blocks_stale_review(self):
        f=self.f
        f.permit()
        self.assertIn("queued",f.seed())
        self.prior_receipt("unknown",spent=None,receipt=False)
        old=self.review()
        self.prior_receipt("withheld",spent=25)
        with self.assertRaises(store.Conflict):self.record(old)
        self.assertEqual(self.accounting(),(25,0,1))
        f.update("UPDATE org_minds SET turns=turns+1 WHERE id=?",ACTOR)
        self.lost(args='{"id":"second"}')
        f.revoke()
        f.update("UPDATE org_control SET enabled=0")
        signal=self.record(self.review(request_id="audit-only"))
        self.assertEqual(signal["result"]["status"],"reviewed")
        self.assertEqual(self.accounting(),(25,80,2))
        f.now+=store.DAY+1
        self.assertEqual(self.accounting(),(25,80,1))
        self.assertFalse(f.tick())
        self.assertEqual(f.calls,0)


class PostgresReceipts(Receipts):
    def setUp(self):
        from tests.pg_fixture import pg_pool
        pool=self.enterContext(pg_pool())
        super().setUp()
        self.f.use_workspace(pool)
