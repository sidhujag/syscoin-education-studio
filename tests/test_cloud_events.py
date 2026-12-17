"""Signed provider notifications, in-process Studio and real SDK with offline transports."""
import asyncio
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
from types import SimpleNamespace
from unittest import TestCase, SkipTest
from unittest.mock import MagicMock, patch

try:
    import httpx2
    import openai
except ImportError:
    raise SkipTest("Install the hosted dependencies for offline provider notification tests.")
from studio import cloud, cloud_events as events, cloud_background as background, cloud_sessions as sessions
from studio import org_capacity, org_sessions, org_store as store
from tests.hosted_fixture import authorize
from tests.test_cloud_provider import response

SECRET = "whsec_"+base64.b64encode(b"offline test signing payload only").decode()
SECOND = "whsec_"+base64.b64encode(b"second isolated test signing route").decode()
URL = "/api/studio?op=openai-events"
ORIGIN = "https://studio.invalid"


def signed(raw, *, secret=SECRET, delivery="wh_first", timestamp=None):
    stamp=str(int(time.time()) if timestamp is None else timestamp)
    signature=hmac.new(base64.b64decode(secret[6:]),f"{delivery}.{stamp}.".encode()+raw,hashlib.sha256)
    return {"webhook-id":delivery,"webhook-timestamp":stamp,
            "webhook-signature":"v1,"+base64.b64encode(signature.digest()).decode(),
            "content-type":"application/json"}


class Notifications(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"OPENAI_WEBHOOK_SECRET":SECRET,
                                                 "TMPDIR":os.environ.get("TMPDIR",os.getcwd())},clear=True))
        for target in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            self.enterContext(patch(target,side_effect=AssertionError("Offline only")))
        self.path=Path(self.enterContext(TemporaryDirectory()))/"test.db"
        self.now=int(time.time())
        store.init(self.path,self.now)
        self.revision=3
        self.override=False
        routes=lambda:{"openai":dict(configured=True,revision=self.revision),
                       "engineering":dict(configured=self.override,revision=self.revision)}
        vault=SimpleNamespace(routes=routes,metadata=lambda:routes()["openai"],
                              for_sector=lambda sector:"test-fixture-route")
        swarm=SimpleNamespace(db_path=self.path,org_parallelism=4,org_shutdown=Event(),model_provider="api")
        authorize(swarm,self.now,lambda:None)
        self.service=SimpleNamespace(vault=vault,swarm=swarm,config=SimpleNamespace(origin=ORIGIN,alias=""))
        self.start=self.now
        self.app=cloud.routes(self.service)
        self.wire=[]
        self.remote=None
        self.phase="in_progress"
        self.during=None
        self.lose=False
        self.headers={}
        self.enterContext(patch.object(openai,"DefaultHttpxClient",
            side_effect=lambda **kwargs:httpx2.Client(transport=httpx2.MockTransport(self.provider),**kwargs)))
        with self.db(True) as db:
            db.execute("UPDATE org_control SET enabled=1")
            org_sessions.configure(db,self.now,dict(daily=500,revision=0,model=swarm.org_api_model,
                key_revision=3,confirm_spend=True),model=swarm.org_api_model,key_revision=3)
            who=store.member(db,"engineering")
            db.execute("""INSERT INTO org_turns(id,member_id,epoch,started_at,deadline,model,status)
                VALUES(1,'engineering',0,?,?,'test-hosted','completed')""",(self.now,self.now+60))
            context={}
            org_sessions.attach(db,who,self.now,context,dict(properties={},required=[]))
            org_sessions.stage(db,who,1,self.now,context,
                dict(kind="review",title="Check",brief="Review the example.",cents=25,helpers=0))

    def db(self,write=False):
        return store.database(self.path,write=write)

    def row(self,sql="SELECT * FROM org_sessions"):
        with self.db() as db:
            return db.execute(sql).fetchone()

    def tick(self,after=0,**kwargs):
        self.now+=after
        return sessions.tick(self.service,clock=lambda:self.now,**kwargs)

    def provider(self, request):
        path=request.url.path
        self.assertEqual(request.url.host,"api.openai.com")
        self.assertEqual(request.headers.get("authorization"),"Bearer test-fixture-route")
        self.wire.append((request.method,path))
        if path.startswith("/v1/responses/"):
            if self.phase=="busy":
                return httpx2.Response(429,json={"error":{"code":"rate_limit_exceeded"}},headers=self.headers)
            data=response(id="resp_known") if self.phase=="done" else dict(id="resp_known",status="in_progress")
            return httpx2.Response(200,json=data,headers=self.headers)
        if path.startswith("/v1/agents/memory_stores/"):
            return httpx2.Response(200,json=dict(data=[],has_more=False,object="list"))
        if request.method=="POST" and path=="/v1/agents/sessions":
            body=json.loads(request.content)
            for tool in body["agent"]["tools"]:
                if tool["type"] in ("memory","history"):
                    tool["store_id"]=tool["type"]+"-member"
            self.remote=dict(body,id="sess_1",object="agent.session",status="in_progress",required_actions=[],
                             created_at=self.now,last_active_at=self.now,vault_ids=[])
            if self.during:
                hook,self.during=self.during,None
                hook()
            if self.lose:
                raise httpx2.ReadTimeout("Synthetic timeout",request=request)
            return httpx2.Response(201,json=self.remote)
        if path=="/v1/agents/sessions/sess_1/events":
            self.tools=json.loads(request.content)["events"]
            return httpx2.Response(202,json={})
        if path=="/v1/agents/sessions":
            self.assertEqual(request.url.params["metadata[studio_request]"],self.remote["metadata"]["studio_request"])
            return httpx2.Response(200,json=dict(data=[],has_more=False,object="list"))
        if path=="/v1/agents/sessions/sess_1":
            if self.during:
                hook,self.during=self.during,None
                hook()
            if self.phase=="busy":
                return httpx2.Response(429,json={"error":{"code":"rate_limit_exceeded"}},headers=self.headers)
            result=dict(self.remote,status=self.phase)
            result["spend_control"]=dict(result["spend_control"],consumed=7)
            return httpx2.Response(200,json=result,headers=self.headers)
        if path.endswith("/turns"):
            data=[dict(id="root",session_id="sess_1",status="completed",subagent_id=None)]
        elif path.endswith("/items"):
            data=[dict(id="final",turn_id="root",status="completed",type="message",role="assistant",
                       phase="final_answer",content=[dict(type="output_text",text="Checked from provider.")])]
        else:
            raise AssertionError("Unexpected request "+path)
        return httpx2.Response(200,json=dict(data=data,has_more=False,object="list"))

    def event(self,kind="agent.session.idle",remote="sess_1",event="evt_first"):
        return json.dumps(dict(type=kind,id=event,object="event",created_at=self.start,
                          data=dict(id=remote,extra="never store this fixture data"))).encode()

    def post(self,raw=None,headers=None,url=URL,**kwargs):
        raw=self.event() if raw is None else raw
        headers=signed(raw,**kwargs) if headers is None else headers
        async def issue():
            async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=self.app),
                                           base_url=ORIGIN) as client:
                result=await client.post(url,content=raw,headers=headers)
                self.assertEqual(result.json(),{"ok":result.status_code==200})
                return result.status_code
        return asyncio.run(issue())

    def running(self):
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["state"],"running")
        self.assertTrue(self.tick(5))
        self.assertEqual(self.row()["due"],self.now+30)

    def ready(self):
        with self.db() as db:
            return events.ready(db,self.now)

    def test_event_is_only_a_wake_across_restart(self):
        self.running()
        self.assertEqual(len(self.wire),2)
        self.assertEqual(self.post(),200)
        self.assertEqual(len(self.wire),2)
        self.assertEqual(self.row()["state"],"running")
        self.assertFalse(self.row()["answer"])
        self.assertEqual(self.ready(),{"session":1})
        store.init(self.path,self.now)
        self.phase="idle"
        self.assertTrue(self.tick(hint=1))
        self.assertEqual(self.row()["answer"],"Checked from provider.")
        self.assertEqual(self.row()["spent"],7)
        self.assertFalse(self.tick(hint=1))
        self.assertEqual(self.post(),200)
        self.assertFalse(self.ready())
        self.assertEqual(sum(r[0]=="POST" for r in self.wire),1)
        self.assertNotIn(b"never store",self.path.read_bytes())

    def test_duplicate_headers_and_event_ids_dont_rewake(self):
        self.running()
        self.assertEqual(self.post(),200)
        self.assertTrue(self.tick(hint=1))
        self.assertEqual(self.post(self.event(event="evt_second")),200)
        self.assertEqual(self.post(delivery="wh_second"),200)
        self.assertFalse(self.ready())
        self.assertEqual(self.row("SELECT count(*) FROM org_provider_receipts")[0],1)
        self.assertEqual(self.post(self.event("agent.session.action_required",event="evt_new"),
                                   delivery="wh_new"),200)
        self.assertEqual(self.ready(),{"session":1})

    def test_in_flight_does_not_break_lease_and_followup_is_durable(self):
        self.running()
        def early():
            token=self.row()["token"]
            self.assertTrue(token)
            self.assertEqual(self.post(),200)
            self.assertFalse(self.ready())
            self.assertFalse(self.tick(hint=1))
            self.assertEqual(self.row()["token"],token)
        self.during=early
        self.assertTrue(self.tick(30))
        self.assertEqual(self.ready(),{"session":1})
        self.phase="idle"
        self.assertTrue(self.tick(hint=1))
        self.assertEqual(self.row()["state"],"completed")
        self.assertEqual(sum(r[0]=="POST" for r in self.wire),1)

    def test_ambiguous_create_is_only_looked_up_by_nonce(self):
        self.lose=True
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["state"],"unknown")
        self.assertEqual(self.post(self.event("agent.session.created")),200)
        self.assertFalse(self.ready())
        self.assertFalse(self.tick(hint=1))
        self.assertTrue(self.tick(11))
        self.assertEqual(self.row()["session"],"")
        self.assertEqual(self.wire,[("POST","/v1/agents/sessions"),("GET","/v1/agents/sessions")])

    def test_route_configuration_default_closed_and_no_private_status(self):
        self.running()
        with self.db() as db:
            status=events.status(db)
        self.assertEqual(status,dict(configured_routes=["openai"],last_matched=None,polling=True))
        os.environ.pop("OPENAI_WEBHOOK_SECRET")
        self.assertEqual(self.post(),404)
        self.assertFalse(self.ready())
        self.phase="idle"
        self.assertTrue(self.tick(30))
        self.assertEqual(self.row()["state"],"completed")
        with self.db() as db:
            self.assertEqual(events.status(db)["configured_routes"],[])

    def test_bytes_timestamp_ambiguous_queries_and_untrusted_headers(self):
        self.running()
        raw=self.event()
        signed_headers=signed(raw)
        for data,headers,code in ((raw+b" ",signed_headers,400),
                (raw,signed(raw,timestamp=self.start-420),400),
                (raw,signed(raw,timestamp=self.start+420),400),
                (raw,signed(raw,secret=SECOND),400),
                (raw,{**signed_headers,"host":"unrelated.invalid"},403),
                (raw,{**signed_headers,"authorization":"Bearer unrelated"},400),
                (raw,{**signed_headers,"cookie":"__Host-studio=other"},400),
                (raw,{**signed_headers,"content-encoding":"gzip"},415),
                (raw,{**signed_headers,"content-type":"text/plain"},415),
                (raw,[*signed_headers.items(),("webhook-id","extra")],400),
                (raw,[*signed_headers.items(),("webhook-signature","extra")],400),
                (b"x"*32769,signed_headers,413)):
            with self.subTest(code=code):
                self.assertEqual(self.post(data,headers),code)
        for bad in (b'null',b'[]',b'{"type":1,"type":"agent.session.failed"}',
                    raw.replace(b'"evt_first"',b'null'),raw.replace(b'"sess_1"',b'"../bad"')):
            self.assertEqual(self.post(bad),400)
        self.assertEqual(self.post(url=URL+"&op=openai-events"),400)
        self.assertEqual(self.post(url=URL+"&member=engineering"),400)
        self.assertFalse(self.ready())
        self.assertEqual(self.row()["due"],self.now+30)
        self.assertEqual(self.post(),200)
        self.assertTrue(self.ready())

    def test_cross_project_wrong_id_old_revision_and_nonwebhook_stream_event(self):
        self.running()
        self.override=True
        os.environ["OPENAI_WEBHOOK_SECRET_ENGINEERING"]=SECOND
        self.assertEqual(self.post(),200)
        self.assertFalse(self.ready())
        self.assertEqual(self.post(self.event(remote="sess_other"),secret=SECOND),200)
        self.assertEqual(self.post(self.event("agent.session.requires_action"),secret=SECOND),200)
        self.revision+=1
        self.assertEqual(self.post(secret=SECOND),200)
        self.assertFalse(self.ready())
        self.revision-=1
        self.assertEqual(self.post(secret=SECOND),200)
        self.assertTrue(self.ready())
        with self.db() as db:
            status=events.status(db)
        self.assertGreaterEqual(status["last_matched"],self.start)
        self.assertNotIn("whsec",str(status))
        self.assertNotIn("sess_1",str(status))
        self.assertEqual(len(self.wire),2)

    def test_provider_hold_and_recent_transport_failure_not_overridden(self):
        self.running()
        self.headers={"Retry-After":"120"}
        self.phase="busy"
        self.assertTrue(self.tick(30))
        after=self.row()["due"]
        self.assertGreaterEqual(after,self.now+120)
        self.assertEqual(self.post(),200)
        self.assertFalse(self.ready())
        self.assertFalse(self.tick(119))
        self.assertEqual(self.row()["due"],after)
        self.phase="idle"
        self.headers={}
        self.assertTrue(self.tick(1))
        self.assertEqual(self.row()["state"],"completed")

    def test_fallback_is_bounded_and_becomes_less_frequent(self):
        os.environ.pop("OPENAI_WEBHOOK_SECRET")
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["due"],self.now+5)
        self.assertTrue(self.tick(61))
        self.assertEqual(self.row()["due"],self.now+10)
        self.assertTrue(self.tick(300))
        self.assertEqual(self.row()["due"],self.now+30)
        self.phase="idle"
        self.assertTrue(self.tick(30))
        self.assertEqual(self.row()["state"],"completed")

    def test_database_failure_leaves_provider_free_to_retry(self):
        self.running()
        with patch.object(self.service.vault,"routes",side_effect=OSError("internal detail")):
            self.assertEqual(self.post(),503)
        self.assertFalse(self.ready())
        self.assertEqual(self.post(),200)
        self.assertTrue(self.ready())

    def test_disabled_work_and_unstarted_ids_cannot_launch_on_hints(self):
        self.assertEqual(self.post(),200)
        self.assertFalse(self.tick(hint=1))
        self.assertEqual(self.wire,[])
        self.running()
        with self.db(True) as db:
            db.execute("UPDATE org_control SET enabled=0")
        self.assertEqual(self.post(),200)
        self.assertFalse(self.ready())
        self.assertFalse(self.tick(hint=1))

    def step(self):
        with self.db(True) as db:
            now=self.now
            db.execute("""INSERT INTO org_turns(id,member_id,epoch,started_at,deadline,model,status,charged)
                VALUES(2,'engineering',0,?,?,'test-hosted','working',1)""",(now,now+1800))
            db.execute("""INSERT INTO org_cases(id,revision,lead_id,title,criteria,next_action,due_at,call_budget,
                remaining_calls,status,created_at,updated_at)
                VALUES(1,1,'engineering','Check','Tests','Review',?,5,4,'unanswered',?,?)""",(now+700,now,now))
            db.execute("""INSERT INTO org_repositories(name,path,identity,base,target,can_submit,registration)
                       VALUES('studio','fixture','identity','base','main',0,'registration')""")
            db.execute("""INSERT INTO org_coding(id,case_id,revision,lead,engineer_id,epoch,repo,
                registration,base,target,branch,description,submit_pr,request_id,status,detail,
                updated_at,lease,deadline,turn_id)
                VALUES(1,1,1,'engineering','engineering',0,'studio','registration','base','main','work',
                'Synthetic',0,'request','working','',?,'active',?,2)""",(now,now+1800))
            background.enable(db,1)
            db.execute("""INSERT INTO org_response_steps(turn,job,attempt,ordinal,digest,spec,route_revision,
                deadline,due,status,remote) VALUES(2,1,1,1,'pinned',?,3,?,?,'poll','resp_known')""",
                (json.dumps(dict(type="object",properties=dict(title=dict(type="string")),required=["title"])),
                 now+1800,now))

    def poll(self,after=0,**kwargs):
        self.now+=after
        return background.tick(self.service,clock=lambda:self.now,**kwargs)

    def test_background_wakes_only_pinned_get_and_never_a_create(self):
        self.step()
        self.assertTrue(self.poll(10))
        self.assertEqual(self.wire,[("GET","/v1/responses/resp_known")])
        self.assertFalse(self.poll())
        self.assertEqual(self.post(self.event("response.completed","resp_other")),200)
        self.assertFalse(self.ready())
        self.assertEqual(self.post(self.event("response.completed","resp_known")),200)
        self.assertEqual(self.ready(),{"response":2})
        self.assertFalse(self.tick(hint=2))
        self.assertFalse(self.poll(hint=1))
        self.phase="done"
        self.assertTrue(self.poll(hint=2))
        self.assertEqual(self.row("SELECT status FROM org_response_steps")[0],"completed")
        self.assertEqual(self.row("SELECT input_tokens FROM org_turns WHERE id=2")[0],125)
        self.assertEqual(self.post(self.event("response.completed","resp_known")),200)
        self.assertFalse(self.poll(hint=2))
        self.assertEqual(self.wire,[("GET","/v1/responses/resp_known")]*2)

    def test_background_first_receipt_already_due_can_wake_before_maintenance(self):
        self.step()
        self.assertEqual(self.post(self.event("response.completed","resp_known")),200)
        self.assertEqual(self.ready(),{"response":2})
        self.phase="done"
        self.assertTrue(self.poll(hint=2))
        self.assertFalse(self.poll())
        self.assertEqual(self.wire,[("GET","/v1/responses/resp_known")])

    def test_background_explicit_hold_not_reduced_by_notification(self):
        self.step()
        self.headers={"Retry-After":"80"}
        self.phase="busy"
        self.assertTrue(self.poll())
        self.assertEqual(self.post(self.event("response.failed","resp_known")),200)
        self.assertFalse(self.ready())
        self.assertFalse(self.poll(79))
        self.phase="done"
        self.headers={}
        self.assertTrue(self.poll(1))
        self.assertEqual(self.row("SELECT status FROM org_response_steps")[0],"completed")

    def test_daemon_picks_up_exact_wake_between_maintenance_passes(self):
        from studio import cloud_daemon, cloud_rental, cloud_mail, cloud_servers
        self.running()
        self.phase="idle"
        service=self.service
        service.config.workers=4
        service.heartbeat=lambda:None
        service.swarm.org_server_capacity=lambda:None
        ordinary,finished=Event(),Event()
        attempts=[]
        real_tick=sessions.tick
        def worker(service, *, hint=None):
            attempts.append(hint)
            result=real_tick(service,clock=lambda:self.now,hint=hint)
            (ordinary if hint is None else finished).set()
            return result
        for task in (background,cloud_mail,cloud_rental,cloud_servers):
            self.enterContext(patch.object(task,"tick",return_value=False))
        self.enterContext(patch.object(sessions,"tick",side_effect=worker))
        self.enterContext(patch.object(cloud_daemon.cloud_source,"configure"))
        self.enterContext(patch.object(cloud_daemon.org_runtime,"_ready",return_value=False))
        def wake(stop,*args):
            self.assertTrue(ordinary.wait(3))
            if not getattr(self,"sent",False):
                self.sent=True
                self.assertEqual(self.post(),200)
            else:
                self.assertTrue(finished.wait(3))
                stop.set()
        with patch.object(cloud_daemon,"_wait",side_effect=wake):
            cloud_daemon._schedule(service,30,60)
        self.assertEqual(attempts,[None,1])
        self.assertEqual(self.row()["state"],"completed")

    def test_parallel_duplicate_deliveries_have_one_wake_and_one_retrieval(self):
        from concurrent.futures import ThreadPoolExecutor
        self.running()
        self.phase="idle"
        with ThreadPoolExecutor(max_workers=4) as workers:
            replies=list(workers.map(lambda _:self.post(),range(8)))
            self.assertEqual(replies,[200]*8)
            self.assertEqual(self.row("SELECT count(*) FROM org_provider_receipts")[0],1)
            claimed=list(workers.map(lambda _:sessions.tick(self.service,clock=lambda:self.now,hint=1),range(4)))
        self.assertEqual(sum(claimed),1)
        self.assertEqual(self.wire.count(("GET","/v1/agents/sessions/sess_1")),2)
        self.assertEqual(self.row()["state"],"completed")

    def test_worker_still_authenticates_remote_identity_before_using_results(self):
        self.running()
        self.phase="idle"
        self.assertEqual(self.post(),200)
        self.remote["metadata"]["studio_request"]="other-request"
        self.assertTrue(self.tick(hint=1))
        self.assertEqual(self.row()["state"],"running")
        self.assertFalse(self.row()["answer"])
        self.assertFalse(self.ready())
        self.assertFalse(any(path.endswith("/items") for _,path in self.wire))

    def test_event_during_throttled_request_preserves_backoff(self):
        self.running()
        self.phase="busy"
        self.headers={"Retry-After":"120"}
        self.during=lambda:self.assertEqual(self.post(),200)
        self.assertTrue(self.tick(30))
        self.assertFalse(self.ready())
        self.assertEqual(self.row()["due"],self.now+120)
        self.assertFalse(self.tick(119,hint=1))
        self.assertEqual(self.wire.count(("GET","/v1/agents/sessions/sess_1")),2)

    def test_unsubscribed_override_keeps_fast_local_fallback(self):
        self.override=True
        self.assertTrue(self.tick())
        self.assertTrue(self.tick(5))
        self.assertEqual(self.row()["due"],self.now+5)
        self.assertEqual(self.post(),200)
        self.assertFalse(self.ready())
        self.phase="idle"
        self.assertTrue(self.tick(5))
        self.assertEqual(self.row()["state"],"completed")

    def test_early_terminal_event_not_used_as_a_result(self):
        self.running()
        self.during=lambda:self.assertEqual(self.post(),200)
        self.phase="idle"
        self.assertTrue(self.tick(30))
        self.assertEqual(self.row()["state"],"completed")
        self.assertEqual(self.row("SELECT count(*) FROM org_provider_wait")[0],0)
        self.assertFalse(self.tick(hint=1))

    def test_all_documented_session_events_require_current_get(self):
        self.running()
        for i,kind in enumerate(("created","in_progress","action_required","idle","failed")):
            raw=self.event("agent.session."+kind,event=f"evt_{i}")
            self.assertEqual(self.post(raw,delivery=f"wh_{i}"),200)
            self.assertEqual(self.ready(),{"session":1})
            self.assertTrue(self.tick(hint=1))
            self.assertEqual(self.row()["state"],"running")
        self.assertEqual(self.wire.count(("GET","/v1/agents/sessions/sess_1")),6)
        self.assertEqual(sum(r[0]=="POST" for r in self.wire),1)

    def test_all_response_events_use_matched_route(self):
        self.step()
        self.override=True
        os.environ["OPENAI_WEBHOOK_SECRET_ENGINEERING"]=SECOND
        self.assertTrue(self.poll(8))
        for i,kind in enumerate(("completed","failed","incomplete","cancelled")):
            raw=self.event("response."+kind,"resp_known",f"evt_{i}")
            self.assertEqual(self.post(raw,delivery=f"wh_{i}"),200)
            self.assertFalse(self.ready())
            self.assertEqual(self.post(raw,delivery=f"wh_{i}",secret=SECOND),200)
            self.assertEqual(self.ready(),{"response":2})
            self.assertTrue(self.poll(hint=2))
            self.assertEqual(self.row("SELECT status FROM org_response_steps")[0],"poll")
        self.assertEqual(self.wire,[("GET","/v1/responses/resp_known")]*5)

    def test_matched_event_cannot_override_authorization_changed_during_delivery(self):
        self.running()
        self.assertEqual(self.post(),200)
        self.revision+=1
        self.assertTrue(self.tick(hint=1))
        self.assertEqual(len(self.wire),2)
        self.assertFalse(self.ready())
        self.assertEqual(self.row()["state"],"running")

    def test_early_event_during_slow_create_does_not_attach_or_delay_initial_poll(self):
        def before_receipt():
            self.now+=12
            self.assertEqual(self.post(),200)
            self.assertFalse(self.ready())
            self.assertEqual(self.row()["session"],"")
        self.during=before_receipt
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["due"],self.now+5)
        self.phase="idle"
        self.assertTrue(self.tick(5))
        self.assertEqual(self.row()["state"],"completed")
        self.assertEqual(sum(r[0]=="POST" for r in self.wire),1)

    def test_background_wake_rechecks_new_hold_from_another_dispatcher(self):
        self.step()
        self.assertTrue(self.poll(8))
        self.assertEqual(self.post(self.event("response.completed","resp_known")),200)
        self.assertEqual(self.ready(),{"response":2})
        with self.db(True) as db:
            org_capacity.signal(db,self.now,self.now,90)
        self.assertFalse(self.poll(hint=2))
        self.assertFalse(self.poll(89))
        self.assertEqual(len(self.wire),1)
        self.phase="done"
        self.assertTrue(self.poll(1))
        self.assertEqual(self.row("SELECT status FROM org_response_steps")[0],"completed")

    def test_bad_signing_configuration_does_not_change_poll_fallback(self):
        os.environ["OPENAI_WEBHOOK_SECRET"]="whsec_"+("!"*30)
        self.assertEqual(self.post(),404)
        self.assertTrue(self.tick())
        self.assertTrue(self.tick(5))
        self.assertEqual(self.row()["due"],self.now+5)

    def test_standby_maintenance_cannot_cancel_a_queued_task_or_claim_a_response(self):
        self.step()
        queued=dict(self.row())
        for field,wrong in (("org_deployment","old"),("org_parallelism",8),("org_api_model","other")):
            with self.subTest(field=field), patch.object(self.service.swarm,field,wrong,create=True):
                self.assertFalse(self.tick())
                self.assertFalse(self.poll())
                self.assertEqual(dict(self.row()),queued)
                self.assertEqual(self.wire,[])
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["state"],"running")
        self.assertTrue(self.poll())
        self.assertEqual(self.wire.count(("POST","/v1/agents/sessions")),1)
        self.assertEqual(self.wire.count(("GET","/v1/responses/resp_known")),1)

    def test_signed_wake_survives_standby_tick_for_the_authorized_worker(self):
        self.running()
        self.assertEqual(self.post(),200)
        self.assertEqual(self.ready(),{"session":1})
        calls=list(self.wire)
        with patch.object(self.service.swarm,"org_deployment","standby",create=True):
            self.assertFalse(self.tick(hint=1))
            self.assertEqual(self.ready(),{"session":1})
            self.assertEqual(self.wire,calls)
        self.phase="idle"
        self.assertTrue(self.tick(hint=1))
        self.assertEqual(self.row()["state"],"completed")

    def test_standby_cannot_delay_compute_on_a_late_quote(self):
        from studio import cloud_rental, org_compute
        with self.db(True) as db:
            org_compute.install(db)
            revision=org_compute.policy(db)["revision"]
        sql="SELECT retry,issue FROM org_compute_policy"
        with patch.object(self.service.swarm,"org_deployment","other",create=True):
            cloud_rental._wait(self.service,revision,self.now,"old")
            self.assertEqual(tuple(self.row(sql)),(0,""))
        cloud_rental._wait(self.service,revision,self.now,"current")
        self.assertEqual(tuple(self.row(sql)),(self.now+cloud_rental._DELAY,"current"))

    def test_scheduler_heartbeats_without_maintenance_until_stop(self):
        from studio import cloud_daemon, cloud_rental, cloud_mail, cloud_servers, cloud_readings
        service=self.service
        service.config.workers=4
        service.heartbeat=MagicMock()
        service.swarm.org_server_capacity=lambda:None
        service.swarm.org_deployment="standby"
        jobs=[self.enterContext(patch.object(m,"tick",return_value=False)) for m in
              (sessions,background,cloud_rental,cloud_mail,cloud_servers)]
        extra=self.enterContext(patch.object(cloud_daemon,"_external",return_value=()))
        self.enterContext(patch.object(cloud_readings,"enabled",return_value=False))
        self.enterContext(patch.object(cloud_daemon.cloud_source,"configure"))
        self.enterContext(patch.object(cloud_daemon,"_wait",side_effect=lambda stop,*args:stop.set()))
        cloud_daemon._schedule(service,5,30)
        service.heartbeat.assert_called_once()
        extra.assert_not_called()
        for job in jobs:
            job.assert_not_called()
        with self.db(True) as db:
            db.execute("UPDATE org_control SET enabled=0,epoch=epoch+1")
        service.swarm.org_shutdown.clear()
        cloud_daemon._schedule(service,5,30)
        self.assertEqual(service.heartbeat.call_count,2)
        extra.assert_called_once()
        jobs[0].assert_called_once_with(service)
        self.assertIsNone(sessions._claim(service.swarm,lambda:self.now))
        self.assertEqual(self.row()["state"],"cancelled")
        self.assertFalse(self.wire)

    def test_authorized_deployment_required_to_wake(self):
        self.running()
        self.service.swarm.org_deployment="different"
        self.assertEqual(self.post(),200)
        self.assertFalse(self.ready())
        self.assertEqual(self.row()["due"],self.now+30)
        self.service.swarm.org_deployment=""
        self.assertEqual(self.post(),200)
        self.assertEqual(self.ready(),{"session":1})

    def test_inactive_member_cannot_be_woken_by_a_signed_delivery(self):
        self.running()
        with self.db(True) as db:
            db.execute("UPDATE org_members SET active=0,retired_at=? WHERE id='engineering'",(self.now,))
        self.assertEqual(self.post(),200)
        self.assertFalse(self.ready())
        self.assertEqual(self.row()["due"],self.now+30)

    def test_cancelled_case_gets_no_webhook_wake(self):
        self.step()
        self.assertTrue(self.poll(8))
        with self.db(True) as db:
            db.execute("UPDATE org_coding SET status='cancelled'")
        self.assertEqual(self.post(self.event("response.completed","resp_known")),200)
        self.assertFalse(self.ready())
        self.assertEqual(self.row("SELECT due FROM org_response_steps")[0],self.now+30)

    def test_action_arguments_and_tool_identity_only_from_authenticated_get(self):
        self.running()
        self.phase="requires_action"
        self.remote["required_actions"]=[dict(type="function_call",name="search_studio",turn_id="root",
                                             arguments={"query":"marigold"},call_id="call_real")]
        raw=json.loads(self.event("agent.session.action_required"))
        raw["data"]["required_actions"]=[dict(type="function_call",name="unavailable",
                                         arguments={"query":"payload-only"},call_id="other")]
        self.assertEqual(self.post(json.dumps(raw).encode()),200)
        self.assertEqual(len(self.wire),2)
        self.assertTrue(self.tick(hint=1))
        self.assertEqual(self.wire[2:],[("GET","/v1/agents/sessions/sess_1"),
                                       ("POST","/v1/agents/sessions/sess_1/events")])
        self.assertEqual([t["call_id"] for t in self.tools],["call_real"])
        self.assertNotIn("payload-only",str(self.tools))
        self.assertNotIn(b"payload-only",self.path.read_bytes())

    def test_settings_expose_only_configuration_and_last_match(self):
        self.running()
        self.assertEqual(self.post(),200)
        service=self.service
        service.pool=MagicMock()
        service.presence=lambda:(self.now,True)
        service.config=SimpleNamespace(model=service.swarm.org_api_model,workers=4,deployment="")
        with patch("studio.cloud_media.usage",return_value={}), patch("studio.cloud_maintenance.view",return_value={}):
            settings=cloud.Service.settings(service)
        summary=settings["provider_events"]
        self.assertEqual(set(summary),{"configured_routes","last_matched","polling"})
        self.assertGreaterEqual(summary["last_matched"],self.start)
        self.assertFalse(any(text in str(settings) for text in (SECRET,"webhook-id","sess_1","evt_first")))
