"""Real hosted scheduler and private SQLite. All outside interactions are fixtures."""
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud_background, cloud_daemon as daemon, cloud_mail, cloud_operations, cloud_public
from studio import cloud_readings, cloud_rental, cloud_requests, cloud_rpc_runner, cloud_servers, cloud_services
from studio import cloud_sessions, org_grants, org_operations, org_public, org_requests, org_runtime, org_social
from studio import org_store as store
from tests.hosted_fixture import authorize
from tests.test_org_requests import ACTOR, profile
from tests.test_rpc_runbook import Controller, NOW, PLAN


class ExternalWorker(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{},clear=True))
        for target in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            blocked=self.enterContext(patch(target,side_effect=AssertionError("Offline only")))
            self.addCleanup(blocked.assert_not_called)
        self.now=NOW
        self.path=Path(self.enterContext(TemporaryDirectory()))/"fixture.db"
        store.init(self.path,NOW)
        self.reads=[]
        self.swarm=SimpleNamespace(db_path=SimpleNamespace(org_database=self.open),org_shutdown=Event(),
                                   org_server_capacity=lambda:1)
        self.service=SimpleNamespace(swarm=self.swarm,config=SimpleNamespace(workers=1),heartbeat=Mock())
        authorize(self.swarm,NOW,lambda *a,**k:self.fail("No inference"))
        self.addCleanup(self.swarm.org_api_request.assert_not_called)
        self.update("UPDATE org_control SET enabled=1")
        self.enterContext(patch.object(daemon.cloud_source,"configure"))
        self.enterContext(patch.object(cloud_readings,"enabled",return_value=False))
        self.ready=self.enterContext(patch.object(org_runtime,"_ready",return_value=False))
        self.process=self.enterContext(patch.object(org_runtime,"process_one"))
        clock=lambda:self.now
        self.enterContext(patch.object(daemon,"time",SimpleNamespace(time=clock,monotonic=clock)))
        for mod in (cloud_sessions,cloud_rental,cloud_background,cloud_mail,cloud_servers):
            self.enterContext(patch.object(mod,"tick",return_value=False))
        self.ticks=[]
        for module in (cloud_operations,cloud_requests,cloud_public):
            real=module.tick
            self.ticks.append(self.enterContext(patch.object(module,"tick",wraps=lambda s,fn=real:fn(s,clock))))
        self.controller=Controller()
        self.rpc=self.enterContext(patch.object(cloud_rpc_runner,"LocalRunner",return_value=self.controller))
        self.call=self.enterContext(patch.object(cloud_services,"_exchange",return_value=(200,b'{"state":"ok","cost":12}')))
        self.key=self.enterContext(patch.object(cloud_public,"_key",return_value="offline"))
        self.identity=self.enterContext(patch.object(org_social,"identity",return_value=dict(account_id="42",handle="Sample")))
        self.send=self.enterContext(patch.object(org_social,"submit",side_effect=AssertionError("No post")))
        self.addCleanup(self.send.assert_not_called)
        self.reads.clear()

    @contextmanager
    def open(self,write=False):
        self.reads.append(write)
        with store.database(self.path,write=write) as db:
            if not write:
                db.execute("PRAGMA query_only=ON")
            yield db

    def update(self,sql):
        with store.database(self.path,write=True) as db:
            db.execute(sql)

    def rows(self,sql):
        with store.database(self.path) as db:
            return [tuple(r) for r in db.execute(sql)]

    def run_cycles(self,count=1,*,blocked=None,failures=0):
        # Advance time only after every runnable future in this pass settles.
        pending=[]
        blocked_calls=[]
        class Workers(ThreadPoolExecutor):
            def submit(self,fn,*args,**kwargs):
                if fn is blocked:
                    blocked_calls.append(fn)
                    return Future()
                result=super().submit(fn,*args,**kwargs)
                pending.append(result)
                return result
        errors=[]
        def advance(stop,*args):
            nonlocal count
            for f in pending:
                if e:=f.exception(timeout=5):
                    errors.append(e)
            pending.clear()
            count-=1
            self.now+=5
            if not count:
                stop.set()
        self.swarm.org_shutdown.clear()
        with patch.object(daemon,"ThreadPoolExecutor",Workers),patch.object(daemon,"_wait",side_effect=advance):
            daemon._schedule(self.service,5,30)
        self.assertEqual(len(errors),failures,errors)
        return len(blocked_calls)

    def permit(self,db,actor,target,limit=4):
        data=dict(action="grant",operation=target["action"],actor=actor,target=target["target"],team=False,
                  day_limit=limit,expires_at=NOW+7200,max_micros=400000,limit_micros=2000000,
                  evidence="Checked receipt",remedy="Inspect ambiguous results",confirm=True)
        return org_grants.manage(db,self.now,data,[target])

    def queue(self):
        os.environ["STUDIO_CONNECTION_SAMPLE_KEY"]="fixture-synthetic-sample"
        os.environ["CLOUD_SERVICE_CONNECTIONS"]=json.dumps([profile("service_read")])
        os.environ["STUDIO_RPC_ROLLOUTS"]=json.dumps(dict(enabled=True,plans=[asdict(PLAN)]))
        schema=lambda:dict(properties={},required=[])
        with store.database(self.path,write=True) as db:
            target,=cloud_services.targets(db,self.now)
            self.permit(db,ACTOR,target)
            who,ctx=store.member(db,ACTOR),{}
            org_requests.offer(db,who,ctx,schema(),self.now)
            request=dict(action="send",target=target["target"],operation="check",arguments='{"id":"one"}',recipe="",question=0)
            self.assertIn("queued",org_requests.apply(db,who,ctx,dict(service_request=request),self.now))
            self.permit(db,"visual",org_operations.targets(db,self.now)[0])
            who,ctx=store.member(db,"visual"),{}
            org_operations.offer(db,who,ctx,schema(),self.now)
            result=dict(rpc_rollout=ctx["rpc_rollouts"][0]["reference"])
            self.assertIn("queued",org_operations.apply(db,who,ctx,result,self.now))

    def account(self,allow=True,writable=False):
        with store.database(self.path,write=True) as db:
            org_public.configure(db,self.now,"x",1,dict(member_id="marketing",account_id="42",handle="Sample",
                approved=True,subreddit="",writable=writable,custodian="Fixture",purpose="support",fee=400000))
            if allow:
                self.permit(db,"marketing",dict(action="social_read",target="x:42"),limit=1)

    def test_idle_stopped_and_ungranted_need_only_the_scheduler_read(self):
        self.run_cycles(2)
        self.account(allow=False)
        self.run_cycles(2)
        self.update("UPDATE org_control SET enabled=0")
        self.run_cycles(2)
        self.assertEqual(self.reads,[False]*6)
        self.assertFalse(any(t.called for t in self.ticks))
        self.assertFalse(self.process.called or self.rpc.called or self.call.called or self.key.called)

    def test_three_real_ledgers_and_exhausted_read_grant(self):
        self.queue()
        self.account()
        self.run_cycles(3)
        self.assertEqual([t.call_count for t in self.ticks],[1,1,1])
        self.assertEqual(self.rows("SELECT state FROM org_operations"),[("verified",)])
        self.assertEqual(self.rows("SELECT state,response FROM org_service_requests"),[("succeeded",'{"state":"ok"}')])
        self.assertEqual(self.rows("SELECT state FROM org_public_accounts"),[("ready",)])
        self.assertEqual(self.rows("SELECT outcome,spent_micros FROM org_grant_claims ORDER BY id"),
                         [("succeeded",12),("succeeded",7),("succeeded",None)])
        self.assertEqual((self.rpc.call_count,self.call.call_count,self.identity.call_count),(1,1,1))
        self.reads.clear()
        self.run_cycles()
        self.assertEqual(self.reads,[False])

    def test_stop_settles_queued_jobs_without_dispatch(self):
        self.queue()
        self.account()
        self.update("UPDATE org_control SET enabled=0,epoch=epoch+1")
        self.run_cycles(2)
        self.assertEqual(self.rows("SELECT state FROM org_operations"),[("held",)])
        self.assertEqual(self.rows("SELECT state FROM org_service_requests"),[("held",)])
        self.assertEqual(self.rows("SELECT outcome,spent_micros FROM org_grant_claims"),[("failed",0)]*2)
        self.assertFalse(self.rpc.called or self.call.called or self.key.called)
        self.assertEqual([t.call_count for t in self.ticks],[1,1,0])

    def test_no_credential_reads_on_stale_pin_or_provider_wait(self):
        self.account()
        self.swarm.org_deployment="changed"
        self.run_cycles()
        self.swarm.org_deployment=""
        self.update("UPDATE org_public_accounts SET retry_at=next_at+20")
        self.run_cycles(3)
        self.assertEqual(self.reads,[False]*4)
        self.key.assert_not_called()
        self.run_cycles()
        self.identity.assert_called_once()

    def test_changed_pin_after_reservation_prevents_identity_request(self):
        self.account()
        def rotate(*args):
            self.swarm.org_deployment="other"
            return "offline"
        self.key.side_effect=rotate
        self.run_cycles(2)
        self.identity.assert_not_called()
        self.assertEqual(self.rows("SELECT outcome,spent_micros FROM org_grant_claims"),[("failed",0)])

    def test_one_failed_worker_does_not_interrupt_peers_or_retry_an_ambiguous_send(self):
        self.queue()
        self.call.side_effect=TimeoutError
        self.ticks[0].side_effect=[RuntimeError("sensitive diagnostics"),False]
        with self.assertLogs(daemon.LOG,level="ERROR") as logs:
            self.run_cycles(2,failures=1)
        self.assertNotIn("sensitive",str(logs.output))
        self.assertEqual([t.call_count for t in self.ticks],[2,1,0])
        self.assertEqual(self.rows("SELECT state FROM org_service_requests"),[("unknown",)])
        self.call.assert_called_once()

    def test_busy_actor_and_slow_dispatch_do_not_starve_or_duplicate_work(self):
        self.account()
        self.update("UPDATE org_public_accounts SET retry_at=next_at+5")
        self.ready.return_value=True
        self.assertEqual(self.run_cycles(3,blocked=self.process),1)
        self.identity.assert_called_once()
        self.ready.return_value=False
        self.queue()
        self.assertEqual(self.run_cycles(3,blocked=self.ticks[1]),1)
        self.call.assert_not_called()
        self.rpc.assert_called_once()

    def test_inspection_failure_is_isolated_from_another_ledger(self):
        self.queue()
        with patch.object(cloud_public,"due",side_effect=ValueError("private details")),self.assertLogs(daemon.LOG) as logs:
            self.run_cycles()
        self.assertNotIn("private details",str(logs.output))
        self.call.assert_called_once()
        self.rpc.assert_called_once()

    def test_expired_reservation_recovered_once_while_stopped(self):
        self.account()
        with store.database(self.path,write=True) as db:
            self.assertTrue(cloud_public._reserve(db,self.swarm,self.now))
        self.update("UPDATE org_control SET enabled=0,epoch=epoch+1")
        self.now+=cloud_public.TIMEOUT
        self.run_cycles(2)
        self.assertEqual(self.rows("SELECT status FROM org_public_attempts"),[("unknown",)])
        self.assertEqual(self.rows("SELECT outcome,spent_micros FROM org_grant_claims"),[("unknown",None)])
        self.ticks[2].assert_called_once()
        self.key.assert_not_called()

    def reviewed(self):
        self.account(writable=True)
        self.run_cycles()
        with store.database(self.path,write=True) as db:
            grant=self.permit(db,"marketing",dict(action="publish",target="x:42"))
            for actor in ("marketing","coordinator"):
                context={}
                who=store.member(db,actor)
                org_public.offer(db,who,context,dict(properties={},required=[]),self.now)
                item=dict(action="draft",post_id=0,stage="guide",provider="x",source="https://syscoin.org/learn",
                          copy="Try a local example before connecting to a test network.",digest="")
                if actor=="coordinator":
                    row=db.execute("SELECT id,digest FROM org_public_posts").fetchone()
                    item.update(action="approve",post_id=row[0],digest=row[1])
                receipt=org_public.apply(db,who,context,dict(public_post=item),self.now)
                self.assertIn("review" if actor=="marketing" else "queued",receipt)
        return grant

    def test_recheck_authorization_after_identity_before_submission(self):
        self.reviewed()
        def changed(*args):
            self.swarm.org_api_model="different-model"
            return dict(account_id="42",handle="Sample")
        self.identity.side_effect=changed
        self.run_cycles(2)
        self.assertEqual(self.rows("SELECT state FROM org_public_posts"),[("held",)])
        self.assertEqual(self.rows("SELECT status FROM org_public_attempts ORDER BY id"),[("succeeded",),("failed",)])

    def test_revoked_review_held_without_reading_credentials_again(self):
        grant=self.reviewed()
        with store.database(self.path,write=True) as db:
            org_grants.manage(db,self.now,dict(action="revoke",**grant),[])
        self.run_cycles(2)
        self.assertEqual(self.rows("SELECT state FROM org_public_posts"),[("held",)])
        self.key.assert_called_once()

    def test_expired_review_held_without_reading_credentials_again(self):
        self.reviewed()
        self.now+=store.DAY
        self.run_cycles(2)
        self.assertEqual(self.rows("SELECT state FROM org_public_posts"),[("held",)])
        self.key.assert_called_once()
