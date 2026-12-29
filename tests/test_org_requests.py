"""Historical connection projection and retirement. Signed current dispatch lives in test_peer_services."""
import os
import json
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud_requests, cloud_services, org_grants, org_requests, org_store as store, pg_workspace
from tests import seeded_roster
from tests.native_pg_fixture import native_workspace


NOW=1800000000
ACTOR="auxpow"
QUESTION="Check my private reference."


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


class Requests(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            guard=self.enterContext(patch(target,side_effect=AssertionError("Offline only")))
            self.addCleanup(guard.assert_not_called)
        self._pg_url=os.environ["STUDIO_TEST_PG_URL"]
        self.enterContext(patch.dict(os.environ,{"STUDIO_CONNECTION_SAMPLE_KEY":"synthetic-offline-example"},clear=True))
        self.enterContext(patch.object(cloud_services,"_exchange",self.exchange))
        self.reset()

    def reset(self):
        self.now=NOW
        with patch.dict(os.environ,{"STUDIO_TEST_PG_URL":self._pg_url}):
            self.path=self.enterContext(native_workspace("demo",now=NOW))
        self.swarm=SimpleNamespace(db_path=self.path,org_shutdown=Event())
        self.service=SimpleNamespace(swarm=self.swarm)
        self.swarm.org_api_request=Mock(side_effect=AssertionError("No model calls"))
        self.addCleanup(self.swarm.org_api_request.assert_not_called)
        self.calls=0
        self.callback=lambda:None
        self.spend=25
        self.update("UPDATE org_control SET enabled=1")

    def use_workspace(self,pool):
        # Existing receipt-reader fixtures can select a fresh native pool;
        # no serialized state is copied.
        with seeded_roster.workspace("demo"):
            self.path=self.swarm.db_path=pg_workspace.Workspace(pool,None)
        self.update("UPDATE org_control SET enabled=1")

    def restart(self,now=None):
        self.path=self.swarm.db_path=pg_workspace.Workspace(self.path.pool,None)

    def exchange(self,*_):
        self.calls+=1
        self.callback()
        return 200,json.dumps(dict(state="private-result",ignored="not approved",cost=self.spend)).encode()

    def update(self,sql,*args):
        with store.database(self.path,write=True) as db:
            db.execute(sql,args)

    def rows(self,sql):
        with store.database(self.path) as db:
            return [tuple(r) for r in db.execute(sql)]

    def permit(self,action="service_read",actor=ACTOR,**change):
        with store.database(self.path,write=True) as db:
            os.environ["CLOUD_SERVICE_CONNECTIONS"]=json.dumps([profile(action)])
            targets=cloud_services.targets(db,self.now)
            self.target=next(t["target"] for t in targets if t["action"]==action)
            data=dict(action="grant",operation=action,target=self.target,actor=actor,team=False,day_limit=3,
                      expires_at=NOW+3600,max_micros=80,limit_micros=120,evidence="Current receipt",
                      remedy="Inspect before another attempt",confirm=True)
            data.update(change)
            self.grant=org_grants.manage(db,self.now,data,targets)

    def revoke(self):
        with store.database(self.path,write=True) as db:
            org_grants.manage(db,self.now,dict(self.grant,action="revoke"),[])

    def ask(self,actor=ACTOR):
        with store.database(self.path,write=True) as db:
            key=store.event(db,self.now,"owner","message","Question",QUESTION,peer=actor,notify=True)
            return dict(sender="owner",kind="message",body=QUESTION,id=key)

    def inventory(self,actor=ACTOR):
        with store.database(self.path) as db:
            choices=org_requests.discover(db,actor,self.now)
            return {"services":choices} if choices else {}

    def seed(self,actor=ACTOR,arguments='{"id":"private-input"}',question=0):
        """Historical fixture only: create an old ledger row without a hosted turn."""
        with store.database(self.path,write=True) as db:
            choices=org_requests.discover(db,actor,self.now,self.target)
            if not choices:
                return "held"
            selected,=choices
            plan,encoded=org_requests.prepare(selected,"check",json.loads(arguments))
            request="historical:"+org_requests._key(actor,db.execute(
                "SELECT count(*) FROM org_service_requests").fetchone()[0])
            key=org_requests.enqueue(db,self.now,store.member(db,actor),selected,plan,encoded,request,question or None)
            return "queued" if key else "held"

    def tick(self):
        return cloud_requests.tick(self.service,lambda:self.now)

    def status(self,actor=ACTOR):
        with store.database(self.path) as db:
            return [dict(r,response=json.loads(r["response"]) if r["response"] else None) for r in db.execute("""
                SELECT r.*,c.spent_micros FROM org_service_requests r JOIN org_grant_claims c ON r.claim=c.id
                WHERE r.actor=%s ORDER BY r.id DESC""",(actor,))]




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
        from studio import cloud_daemon, cloud_public, cloud_requests, org_operations
        service=self.service()
        swarm=service.w.service.swarm
        self.assertIsNone(find_spec("studio.cloud_operations"))
        self.assertFalse(hasattr(cloud_public,"due"))
        self.assertFalse(hasattr(cloud_public,"tick"))
        with patch.object(org_operations,"installed",side_effect=AssertionError("No retired rollout lane")) as rollout:
            with service.w.db() as db:
                self.assertFalse(db.table_exists("org_operations"))
                self.assertFalse(db.table_exists("org_public_attempts"))
                self.assertEqual(list(cloud_daemon._external(db,swarm,service.w.now)),[])
            queued=service.call(service.request)
            self.assertEqual(queued["state"],"queued")
            with service.w.db() as db:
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
