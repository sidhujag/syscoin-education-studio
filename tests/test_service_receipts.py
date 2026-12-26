"""Synthetic service worker and owner evidence for retained requests. No remote calls."""
from hashlib import sha256
from unittest import TestCase

from studio import cloud_learning, org_requests
from studio import org_store as store
from tests.test_org_requests import PowerLoss
from tests.test_peer_services import SignedServices
FINGERPRINT=sha256(b"synthetic-service-record-19").hexdigest()


class Receipts(TestCase):
    def setUp(self):
        self.f=f=SignedServices()
        self.addCleanup(f.doCleanups)
        f.setUp(postgres=True)
        self.number=0

    def permit(self, action="service_read", **change):
        f=self.f
        f.connection(action)
        f.share()
        f.approve(dict(f.permission(), **change))

    def queue(self, args="private-input"):
        f=self.f
        menu=f.menu()
        service,=menu["services"]
        fields=dict(action="preview",grant=menu["grant"],grant_id=service["grant_id"],
                    revision=service["revision"],target=service["target"],method="check",
                    arguments=dict(id=args),purpose="Verify the release candidate.")
        self.number+=1
        f.lookup=dict(action="result",grant=menu["grant"],operation=f"attempt-{self.number}")
        f.request=dict(fields,action="request",digest=f.call(fields)["digest"],operation=f.lookup["operation"])
        queued=f.call(f.request)
        self.assertEqual(queued["state"],"queued")
        return queued

    def read(self):
        with self.f.w.db() as db:
            return cloud_learning.view(db,self.f.w.now,deployment=self.f.deployment)["service_reviews"]

    def record(self,data):
        with self.f.w.db(write=True) as db:
            return cloud_learning.decide(db,self.f.w.now,data,deployment=self.f.deployment)

    def rows(self,sql):
        with self.f.w.db() as db:
            return [tuple(r) for r in db.execute(sql)]

    def prior_receipt(self,state,*,spent=None,receipt=False):
        """Record a cumulative receipt on an exact current signed leased attempt."""
        f=self.f
        with f.w.db(write=True) as db:
            row=db.execute("SELECT * FROM org_service_requests ORDER BY id DESC LIMIT 1").fetchone()
            self.assertIn(row["state"], ("dispatch","unknown"))
            digest=sha256(f"receipt:{row['id']}:{state}".encode()).hexdigest() if receipt else ""
            org_requests.report(db,row,f.w.now,state,spent=spent,receipt=digest)

    def lost(self,args="private-input",*,expire=True):
        f=self.f
        queued=self.queue(args)
        f.transport.side_effect=PowerLoss
        with self.assertRaises(PowerLoss):
            f.tick()
        if expire:
            f.w.now+=121
            self.assertTrue(f.tick())
            self.assertFalse(f.tick())
            self.assertEqual(f.call(f.lookup)["state"],"unknown")
        return queued

    def review(self,index=0,**fields):
        row=self.read()[index]
        return dict(dict(action="service_review",id=row["id"],binding=row["binding"],
            evidence=FINGERPRINT,observation="recorded",confirm=True,request_id="owner-review"),**fields)

    def accounting(self):
        return self.f.usage()

    def test_lost_read_review_cannot_settle_refund_retry_or_create_work(self):
        f=self.f
        self.permit(limit_micros=500)
        self.lost()
        self.assertEqual(self.accounting(),(0,80,1))
        self.assertEqual(self.rows("SELECT plan,state,receipt,response FROM org_service_requests"),
                         [("","unknown","",None)])
        row,=self.read()
        self.assertEqual((row["actor"],row["grant_id"],row["connection"],row["operation"]),
                         (f.actor,f.approved["id"],"sample","check"))
        for value in ("private-input","synthetic-offline-example","api.example.invalid"):
            self.assertNotIn(value,str(row))
        request=self.review()
        receipt=self.record(request)
        self.assertEqual(self.accounting(),(0,80,1))
        f.w.now+=5
        self.assertEqual(self.record(request),receipt)
        self.assertEqual(receipt["result"]["status"],"reviewed")
        self.assertNotIn("binding",self.read()[0])
        self.assertEqual(self.read()[0]["evidence"],FINGERPRINT)
        self.assertEqual(self.read()[0]["observation"],"recorded")
        with self.assertRaises(store.Conflict):self.record(dict(request,observation="declined"))
        with self.assertRaises(store.Conflict):self.record(dict(request,request_id="new"))
        self.assertEqual(f.call(f.request)["state"],"unknown")
        self.assertEqual(self.accounting(),(0,80,1))
        f.revoke()
        self.assertNotIn("response",f.call(f.lookup))
        self.assertFalse(f.tick())
        f.transport.assert_called_once()
        self.assertEqual(self.rows("SELECT outcome,spent_micros FROM org_grant_claims"),[("unknown",None)])
        self.assertFalse(self.rows("SELECT id FROM org_work"))

    def test_partial_cost_late_signed_worker_receipt_remains_authoritative(self):
        f=self.f
        self.permit(action="service_compute")
        self.lost()
        self.assertEqual(self.read()[0]["state"],"unknown")
        self.record(self.review(observation="declined"))
        self.assertEqual(self.accounting(),(0,80,1))
        # An earlier authenticated late receipt settles cost even after the
        # owner reviewed an unknown outcome; it cannot become new delivery.
        self.prior_receipt("withheld",spent=25,receipt=True)
        self.assertEqual(self.accounting(),(25,0,1))
        f.transport.assert_called_once()
        row,=self.read()
        self.assertEqual((row["state"],row["spent_micros"],row["observation"]),("withheld",25,"declined"))
        self.assertNotIn("binding",row)
        self.assertNotIn("response",row)
        self.assertFalse(self.rows("SELECT id FROM org_work"))

    def test_owner_cannot_inject_results_or_reuse_another_file(self):
        f=self.f
        self.assertEqual(self.read(),[])
        self.permit(limit_micros=500)
        self.lost()
        original=self.review()
        before=self.rows("SELECT count(*) FROM org_receipts")
        for fields in ({"id":original["id"]+100},{"id":True},{"confirm":1},{"binding":"old"},{"observation":"succeeded"},
                       {"evidence":"raw provider details"},{"evidence":"0"*64},{"evidence":sha256(b"").hexdigest()},
                       {"evidence":original["binding"]},{"spent_micros":0},{"response":{"ok":True}}):
            with self.subTest(fields=fields),self.assertRaises(ValueError):
                self.record(dict(original,**fields))
        self.assertEqual(self.rows("SELECT count(*) FROM org_receipts"),before)
        second=self.lost("second")
        self.record(original)
        self.assertEqual(self.read()[0]["id"],second["id"])
        with self.assertRaises(store.Conflict):
            self.record(self.review(request_id="second"))
        self.assertEqual(self.accounting(),(0,160,2))
        self.assertEqual(f.transport.call_count,2)

    def test_partial_known_charge_and_unknown_delivery_stay_held(self):
        f=self.f
        self.permit()
        self.lost(expire=False)
        self.prior_receipt("unknown",spent=23,receipt=True)
        self.assertEqual(self.accounting(),(23,57,1))
        self.record(self.review(observation="declined"))
        self.assertEqual(self.accounting(),(23,57,1))
        self.assertFalse(f.tick())


    def test_fresh_owner_only_local_review_across_cold_routes(self):
        from tests import test_cloud_learning
        if getattr(test_cloud_learning.OwnerRoute,"__unittest_skip__",False):
            self.skipTest("Requires the hosted HTTP dependencies.")
        self.permit()
        self.lost()
        decision=self.review()
        route=test_cloud_learning.OwnerRoute()
        self.addCleanup(route.doCleanups)
        import os
        service_config={k:os.environ[k] for k in ("CLOUD_SERVICE_CONNECTIONS","STUDIO_CONNECTION_SAMPLE_KEY")}
        route.setUp()
        os.environ.update(service_config)
        route.swarm.db_path=self.f.w.workspace
        route.swarm.org_deployment=self.f.deployment
        route.now=self.f.w.now
        from dataclasses import replace
        for role, principal in route.people.items():
            route.people[role]=replace(principal,expires_at=route.now+3600,
                fresh_until=route.now if role=="old" else route.now+300)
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
        self.f.transport.assert_called_once()


    def test_review_after_revoke_is_audit_only_and_a_late_receipt_blocks_stale_review(self):
        f=self.f
        self.permit()
        self.lost()
        old=self.review()
        self.prior_receipt("withheld",spent=25,receipt=True)
        with self.assertRaises(store.Conflict):self.record(old)
        self.assertEqual(self.accounting(),(25,0,1))
        self.lost("second")
        f.revoke()
        f.share(False)
        signal=self.record(self.review(request_id="audit-only"))
        self.assertEqual(signal["result"]["status"],"reviewed")
        self.assertEqual(self.accounting(),(25,80,2))
        f.w.now+=store.DAY+1
        self.assertEqual(self.accounting(),(25,80,1))
        self.assertFalse(f.tick())
        self.assertEqual(f.transport.call_count,2)
