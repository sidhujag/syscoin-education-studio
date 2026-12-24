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

from studio import cloud_requests, cloud_services, model, org_delivery, org_grants, org_knowledge, org_requests, org_store as store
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

    def offer(self,actor=ACTOR,**context):
        with store.database(self.path) as db:
            db.execute("PRAGMA query_only=ON")
            context.setdefault("you",{"id":actor})
            schema=dict(type="object",properties={},required=[],additionalProperties=False)
            org_requests.offer(db,store.member(db,actor),context,schema,self.now)
            if "services" in context:
                self.assertTrue(model._matches({"service_request":None},schema))
            return context

    def submit(self,context=None,actor=ACTOR,**values):
        item=dict(target=self.target,action="send",operation="check",arguments='{"id":"private-input"}',
                  question=0,recipe="")
        item.update(values)
        if context is None:
            context=self.offer(actor)
        with store.database(self.path,write=True) as db:
            return org_requests.apply(db,store.member(db,actor),context,dict(service_request=item),self.now)

    def tick(self):
        return cloud_requests.tick(self.service,lambda:self.now)

    def status(self,actor=ACTOR):
        with store.database(self.path) as db:
            return org_requests.status(db,actor)

    def test_granted_team_preview_recipe_and_denied_shared_requests(self):
        self.assertNotIn("services",self.offer())
        self.assertFalse(self.tick())
        self.permit(actor="engineering",team=True)
        self.assertNotIn("services",self.offer("marketing"))
        for context in (dict(simulation=True),dict(group_request={"posts":[1]}),
                        dict(voice_request={"source":"Meet"})):
            self.assertNotIn("services",self.offer(**context))
        offer=self.offer()
        self.assertIn("check",str(offer["services"]))
        self.assertIn("No request sent",self.submit(offer,operation="GET /items/{id}",action="preview"))
        for args in ('{"id":"a","id":"b"}','{"other":"x"}','[]','{'):
            self.assertIn("held",self.submit(offer,action="preview",arguments=args))
        self.assertIn("Shared recipe",self.submit(action="share",arguments="{}",recipe="Use a short example."))
        self.assertIn("held",self.submit(action="share",recipe="Do not copy my arguments."))
        with store.database(self.path) as db:
            notes=org_knowledge.search(db,"short example",sector="engineering",member_id="rpc")
            self.assertIn("short example",str(notes))
            self.assertNotIn("private-input",str(notes))
        self.assertEqual(self.rows("SELECT count(*) FROM org_grant_claims"),[(0,)])
        self.assertEqual(self.calls,0)


    def expire_dispatch(self):
        self.now+=121
        self.assertTrue(self.tick())
        item,=self.status()
        self.assertEqual((item["state"],item["spent_micros"]),("unknown",None))
        self.assertIsNotNone(item["notice"])
        return item["notice"]


    def test_private_service_menu_preserves_complete_operations(self):
        self.permit()
        info=self.offer()["services"][0]
        original=info["operations"][0]
        info["operations"]=[dict(original,operation=f"status{i}",path="/"+("a"*600)) for i in range(16)]
        seen=set()
        for turn in range(16):
            menu=org_requests._menu([info],turn)
            self.assertLessEqual(len(store.compact(menu).encode()),8192)
            for op in menu[0]["operations"]:
                self.assertIn(op,info["operations"])
                seen.add(op["operation"])
        self.assertEqual(len(seen),16)

    def test_retired_queued_request_is_held_without_provider_or_data(self):
        self.permit()
        self.assertIn("queued",self.submit())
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
        self.assertIn("queued",self.submit())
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
