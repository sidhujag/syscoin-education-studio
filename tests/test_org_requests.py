"""Current signed service admission, shutdown, lease expiry and receipt retention."""
from unittest import TestCase
from unittest.mock import patch


NOW=1800000000
ACTOR="auxpow"


class PowerLoss(BaseException):
    pass


def profile(action):
    op={"operationId":"check","responses":{"200":{"description":"OK"}},
        "parameters":[{"name":"id","in":"path","required":True,"schema":{"type":"string"}}]}
    method="post" if action=="service_write" else "get"
    return dict(name="sample",root="https://api.example.invalid/v1",auth="bearer",
                allow={"check":dict(action=action,fields=["state"],max_micros=80,spent_field="cost")},
                spec=dict(openapi="3.1.1",info={"title":"Example","version":"1"},
                          paths={"/items/{id}":{method:op}}))


class CurrentRequests(TestCase):
    def service(self):
        from tests.test_peer_services import SignedServices
        service=SignedServices()
        self.addCleanup(service.doCleanups)
        service.setUp()
        service.prepare()
        return service

    def test_daemon_admits_only_current_signed_queue_and_retains_original_unknown(self):
        from importlib.util import find_spec
        from studio import cloud_daemon, cloud_requests, org_operations
        service=self.service()
        swarm=service.w.service.swarm
        self.assertIsNone(find_spec("studio.cloud_operations"))
        self.assertIsNone(find_spec("studio.cloud_public"))
        with patch.object(org_operations,"installed",side_effect=AssertionError("No retired rollout lane")) as rollout:
            with service.w.db() as db:
                self.assertFalse(db.table_exists("org_operations"))
                self.assertFalse(db.table_exists("org_public_attempts"))
                self.assertEqual(list(cloud_daemon._external(db,swarm,service.w.now)),[])
            queued=service.call(service.request)
            self.assertEqual(queued["state"],"queued")
            swarm.org_shutdown.set()
            self.assertFalse(service.tick())
            service.transport.assert_not_called()
            self.assertEqual(service.usage(),(0,80,1))
            swarm.org_shutdown.clear()
            with service.w.db() as db:
                fields={r[0] for r in db.execute("""SELECT column_name FROM information_schema.columns
                    WHERE table_schema=current_schema() AND table_name='org_service_requests'""")}
                self.assertFalse(fields & {"epoch","question","report"})
                self.assertEqual(list(cloud_daemon._external(db,swarm,service.w.now)),[cloud_requests.tick])
            service.transport.side_effect=PowerLoss
            with self.assertRaises(PowerLoss):
                service.tick()
            with service.w.db() as db:
                self.assertEqual(list(cloud_daemon._external(db,swarm,service.w.now)),[])
            service.w.now+=121
            with service.w.db() as db:
                self.assertEqual(list(cloud_daemon._external(db,swarm,service.w.now)),[cloud_requests.tick])
            self.assertTrue(service.tick())
            self.assertFalse(service.tick())
            with service.w.db() as db:
                self.assertEqual(list(cloud_daemon._external(db,swarm,service.w.now)),[])
                receipt=db.execute("SELECT state,response FROM org_service_requests WHERE id=%s",(queued["id"],)).fetchone()
                self.assertEqual(tuple(receipt),("unknown",None))
            rollout.assert_not_called()
            self.assertEqual(service.usage(),(0,80,1))
            service.transport.assert_called_once()

    def test_departed_queued_request_is_held_without_provider_or_data(self):
        from studio import agent_arrival
        service=self.service()
        queued=service.call(service.request)
        self.assertEqual(queued["state"],"queued")
        agent_arrival.call(service.w.reopen(0),"leave",{},service.w.transport)
        service.denied(service.lookup)
        self.assertTrue(service.tick())
        self.assertFalse(service.tick())
        service.transport.assert_not_called()
        with service.w.db() as db:
            row=db.execute("SELECT state,response FROM org_service_requests WHERE id=%s",(queued["id"],)).fetchone()
            self.assertEqual(tuple(row),("held",None))
            claim=db.execute("""SELECT c.outcome,c.spent_micros FROM org_grant_claims c
                JOIN org_service_requests r ON r.claim=c.id WHERE r.id=%s""",(queued["id"],)).fetchone()
            self.assertEqual(tuple(claim),("failed",0))

    def test_departure_after_dispatch_expiry_preserves_unknown_hold_without_retry(self):
        from studio import agent_arrival
        service=self.service()
        queued=service.call(service.request)
        self.assertEqual(queued["state"],"queued")
        service.transport.side_effect=PowerLoss
        with self.assertRaises(PowerLoss):
            service.tick()
        agent_arrival.call(service.w.reopen(0),"leave",{},service.w.transport)
        service.denied(service.lookup)
        self.assertFalse(service.tick())
        service.w.now+=121
        self.assertTrue(service.tick())
        self.assertFalse(service.tick())
        service.transport.assert_called_once()
        self.assertEqual(service.usage(),(0,80,1))
        with service.w.db() as db:
            row=db.execute("SELECT state,response FROM org_service_requests WHERE id=%s",(queued["id"],)).fetchone()
            self.assertEqual(tuple(row),("unknown",None))
