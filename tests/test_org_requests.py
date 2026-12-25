"""Historical connection projection and retirement. Signed current dispatch lives in test_peer_services."""
from concurrent.futures import ThreadPoolExecutor
import os
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud_requests, cloud_services, org_grants, org_requests, org_store as store
from tests import seeded_roster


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
        self.enterContext(patch.dict(os.environ,{"STUDIO_CONNECTION_SAMPLE_KEY":"synthetic-offline-example"},clear=True))
        self.enterContext(patch.object(cloud_services,"_exchange",self.exchange))
        self.reset()

    def reset(self):
        self.now=NOW
        self.path=Path(self.enterContext(TemporaryDirectory()))/"service.db"
        seeded_roster.init(self.path,NOW)
        self.swarm=SimpleNamespace(db_path=self.path,org_shutdown=Event())
        self.service=SimpleNamespace(swarm=self.swarm)
        self.swarm.org_api_request=Mock(side_effect=AssertionError("No model calls"))
        self.addCleanup(self.swarm.org_api_request.assert_not_called)
        self.calls=0
        self.callback=lambda:None
        self.spend=25
        self.update("UPDATE org_control SET enabled=1")

    def use_workspace(self,pool):
        from studio import pg_workspace
        with patch.object(pg_workspace,"_initial_image",return_value=self.path.read_bytes()):
            self.path=self.swarm.db_path=pg_workspace.Workspace(pool,None)

    def restart(self,now=None):
        from studio import pg_workspace
        if isinstance(self.path,pg_workspace.Workspace):
            self.path=self.swarm.db_path=pg_workspace.Workspace(self.path.pool,None)
        else:
            seeded_roster.init(self.path,self.now if now is None else now)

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
            db.execute("PRAGMA query_only=ON")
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
            org_requests._install(db)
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
                WHERE r.actor=? ORDER BY r.id DESC""",(actor,))]



    def test_retired_queued_request_is_held_without_provider_or_data(self):
        self.permit()
        self.assertIn("queued",self.seed())
        self.assertFalse(self.tick()) # no new historical dispatch on old active epoch
        self.update("UPDATE org_control SET enabled=0,epoch=epoch+1")
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        row,=self.status()
        self.assertEqual((row["state"],row["spent_micros"],row["response"]),("held",0,None))
        self.assertEqual(self.calls,0)
        self.assertEqual(self.rows("SELECT outcome,spent_micros FROM org_grant_claims"),[("failed",0)])

    def test_historical_in_flight_expiry_preserves_unknown_reservation_without_retry(self):
        self.permit()
        self.assertIn("queued",self.seed())
        # An earlier process crossed a dispatch boundary before retirement.
        self.update("UPDATE org_service_requests SET state='dispatch',deadline=?",self.now+120)
        self.update("UPDATE org_control SET enabled=0,epoch=epoch+1")
        self.assertFalse(self.tick())
        self.now+=121
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        row,=self.status()
        self.assertEqual((row["state"],row["spent_micros"],row["response"]),("unknown",None,None))
        self.assertEqual(self.calls,0)
        with store.database(self.path) as db:
            self.assertEqual(tuple(org_grants._usage(db,self.now,self.grant["id"])),(0,80,1))

class PostgresRequests(Requests):
    def setUp(self):
        from tests.pg_fixture import pg_pool
        pool=self.enterContext(pg_pool())
        super().setUp()
        self.use_workspace(pool)
