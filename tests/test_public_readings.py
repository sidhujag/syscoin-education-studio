"""Synthetic public responses over the real worker transaction boundary. Disposable native PG; no provider keys or live sockets."""
from datetime import datetime,timezone
import json
import os
from threading import Event
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud_readings as sampler, operations, org_signals, org_store, org_briefs, research_feed
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace


def stamp(now):
    return datetime.fromtimestamp(now,timezone.utc).isoformat().replace("+00:00","Z")


class Reply:
    def __init__(self,data,status=200,**headers):
        self.status,self.headers = status,headers
        self.raw = data if isinstance(data,bytes) else json.dumps(data).encode()
    def __enter__(self): return self
    def __exit__(self,*args): pass
    def getheader(self,k): return self.headers.get(k)
    def read(self,limit): return self.raw[:limit]


class MonitorFixture:
    """Store-only fixture; no hosted model configuration."""
    def __init__(self,testcase):
        self.testcase=testcase
        self.now=1800000000
        self.path=seeded_roster.init(testcase,self.now)
        self.request=Mock(side_effect=AssertionError("No model calls"))
        self.restart(cold=False)

    def restart(self,*,cold=True):
        if cold:
            self.path=reopen_workspace(self.testcase,self.path)
        self.swarm=SimpleNamespace(db_path=self.path,org_shutdown=Event())

    def update(self,sql,*args):
        with org_store.database(self.path,write=True) as db:
            db.execute(sql,args)

    def rows(self,sql,*args):
        with org_store.database(self.path) as db:
            return db.execute(sql,args).fetchall()

    def one(self,sql,*args):
        row,=self.rows(sql,*args)
        return row

    def stop(self):
        self.update("UPDATE org_control SET enabled=0,epoch=epoch+1")

    def ask(self,recipient):
        with org_store.database(self.path,write=True) as db:
            org_store.event(db,self.now,"owner","message","Owner question","Review",peer=recipient,notify=True)


class Readings(TestCase):
    def setUp(self):
        self.f=MonitorFixture(self)
        for target in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            guard=self.enterContext(patch(target,side_effect=AssertionError("Offline fixture")))
            self.addCleanup(guard.assert_not_called)
        self.bind()
        self.enterContext(patch.dict(os.environ,STUDIO_PUBLIC_READINGS="1"))
        self.calls=[]
        self.head=123
        self.rpc=None
        self.github=None
        self.enterContext(patch.object(sampler,"HTTPSConnection",side_effect=self.transport))
        self.enterContext(patch.object(operations,"HTTPSConnection",side_effect=self.transport))

    def bind(self):
        self.f.swarm.org_shutdown=Event()
        self.service=SimpleNamespace(swarm=self.f.swarm)

    def transport(self,host,*,timeout):
        self.assertEqual(timeout,4)
        def send(method,path,body=None,headers=None):
            self.calls.append((host,method,path))
            self.assertFalse(any(k.lower() in ("authorization","cookie") for k in headers))
            if host=="api.github.com":
                self.assertEqual(method,"GET")
                self.assertIsNone(body)
                repo,route=path.removeprefix("/repos/").rsplit("/",1)
                self.assertIn(repo,sampler.REPOS)
                self.assertIn(route,(research_feed.ROUTES["pulls"],"releases?per_page=6"))
                if self.github:
                    result=self.github()
                elif route.startswith("pulls"):
                    result=Reply([dict(number=411,html_url=f"https://github.com/{repo}/pull/411",
                             state="open",title="RPC fix by synthetic-stranger",updated_at=stamp(self.f.now-60))])
                else:
                    result=Reply([dict(draft=False,prerelease=False,tag_name="v1.2.3",published_at=stamp(self.f.now-65),
                        html_url=f"https://github.com/{repo}/releases/tag/v1.2.3")])
            else:
                chain={"rpc-zk.tanenbaum.io":57057,"rpc.tanenbaum.io":5700}[host]
                self.assertEqual((method,path),("POST","/"))
                self.assertEqual(json.loads(body),[dict(id=i,method=m,jsonrpc="2.0",params=[]) for i,m in
                    enumerate(("eth_chainId","eth_blockNumber"),1)])
                result=self.rpc(chain) if self.rpc else self.height(chain)
            client.getresponse.return_value=result
        client=Mock()
        client.request.side_effect=send
        return client

    def height(self,chain):
        return Reply([dict(id=2,jsonrpc="2.0",result=hex(self.head)),
                      dict(id=1,jsonrpc="2.0",result=hex(chain))])

    def tick(self,after=0):
        self.f.now+=after
        return sampler.tick(self.service,clock=lambda:self.f.now)

    def view(self,after=0):
        with org_store.database(self.f.path) as db:
            return sampler.status(db,self.f.now+after,running=True)

    def reading(self,key="rpc",after=0):
        now = self.f.now + after
        if key in ("upstream", "developers"):
            return (org_briefs.engineering if key == "upstream" else org_briefs.developers)(self.f.path, now)
        with org_store.database(self.f.path) as db:
            return sampler.network(db, now, key)

    def test_explicit_public_opt_in_and_process_shutdown_gate_requests(self):
        for disabled in ("","0","True","1,https://example.invalid/"):
            with patch.dict(os.environ,STUDIO_PUBLIC_READINGS=disabled):
                self.assertFalse(self.tick())
                self.assertIsNone(self.view())
                self.assertEqual(self.reading("zksys")["status"],"off")
        self.f.swarm.org_shutdown.set()
        self.assertFalse(self.tick())
        self.bind()
        self.assertEqual(self.calls,[])
        self.assertFalse(self.f.rows("SELECT 1 FROM operations_poll"))
        self.f.stop()  # Legacy model Stop is not the public transport opt-in.
        self.assertTrue(self.tick())
        self.assertEqual(len(self.calls),3)
        for fn,args in ((sampler._rpc,("nevm",)),(sampler._github,("other/other","pulls",self.f.now)),
                        (sampler._github,(sampler.REPOS[0],"../private",self.f.now))):
            with self.assertRaises(ValueError):fn(*args)

    def test_authorized_measurements_cold_cache_and_agent_read_without_network(self):
        self.assertEqual(self.view()["testnet"],"pending")
        self.assertTrue(self.tick())
        self.assertEqual(len(self.calls),3)
        self.f.restart()
        self.bind()
        self.assertFalse(self.tick(1))
        self.assertEqual(self.view()["research"]["fresh"],1)
        self.assertEqual(self.view()["research"]["total"],2*len(sampler.REPOS))
        self.assertIn("#123",self.view()["summary"])
        self.assertIn("57057",self.reading("zksys")["body"])
        self.assertIn("5700",self.reading("tanenbaum")["body"])
        self.assertEqual(self.reading()["items"][0]["age_seconds"],1)
        for reading in ("upstream","developers"):
            content=self.reading(reading)
            self.assertIn("RPC",content["body"])
            self.assertIn("sampled",content["body"])
            self.assertEqual(content["sources"][0]["url"],"https://github.com/syscoin/syscoin/pull/411")
            self.assertNotIn("synthetic-stranger",str(content))
        self.assertNotIn("synthetic-stranger",self.f.one("SELECT items FROM research_activity WHERE last_checked>0")[0])
        self.assertFalse(self.f.request.called)
        self.assertEqual(len(self.calls),3)
        self.assertEqual(self.view(180)["testnet"],"stale")
        self.assertIsNone(self.reading("rpc",180)["items"][0]["head"])
        self.assertIn("No fresh",self.reading("upstream",7200)["body"])
        self.assertIn("1 stale",self.view(7200)["summary"])
        self.assertEqual(len(self.calls),3)

    def test_poll_round_cadence_coverage_and_bounded_history(self):
        for i in range(len(sampler.REPOS)*2):
            self.assertTrue(self.tick(30 if i else 0))
        self.assertEqual(len([c for c in self.calls if c[0]=="api.github.com"]),len(sampler.REPOS)*2)
        self.assertEqual(len([c for c in self.calls if c[0]!="api.github.com"]),len(sampler.REPOS)*2)
        self.assertEqual(self.view()["research"]["status"],"ready")
        self.assertIn("release published",self.reading("upstream")["body"])
        self.assertFalse(self.tick(1))
        for i in range(operations.HISTORY+1):
            self.head+=3
            self.assertTrue(self.tick(60))
        self.assertEqual(len(self.reading()["items"][0]["history"]),operations.HISTORY)
        self.assertEqual(self.reading()["items"][1]["delta"],3)
        self.head=1
        self.assertTrue(self.tick(60))
        self.assertIn("height fell",self.view()["summary"])
        self.assertEqual(self.reading()["status"],"warning")
        self.assertFalse(self.f.request.called)

    def test_failure_is_not_success_and_stale_cache_does_not_survive_failed_refresh(self):
        self.tick()
        self.f.update("UPDATE research_activity SET next_due=10000000000 WHERE last_checked=0")
        self.rpc=lambda chain:self.height(57) if chain==57057 else Reply([{"id":"private-error"}])
        self.github=lambda:Reply(b"private-error")
        self.assertTrue(self.tick(3600))
        self.assertEqual(self.view()["research"]["failed"],1)
        self.assertEqual(self.view()["research"]["fresh"],0)
        self.assertEqual(self.reading()["status"],"unavailable")
        self.assertIn("wrong network",self.reading()["body"])
        self.assertIn("invalid response",self.reading()["body"])
        self.assertIsNone(self.reading()["items"][0]["head"])
        self.assertNotIn("private-error",str(self.reading()))
        self.assertIn("No fresh",self.reading("upstream")["body"])
        self.assertEqual(tuple(self.f.one("SELECT problem,items FROM research_activity WHERE last_checked>0")),("invalid","[]"))
        self.rpc=self.github=None
        self.assertTrue(self.tick(3600))
        self.assertEqual(self.view()["testnet"],"observed")
        self.assertEqual(self.view()["research"]["failed"],0)

    def test_rate_hold_is_shared_and_does_not_stop_rpc(self):
        self.github=lambda:Reply({},429,**{"Retry-After":"180"})
        self.assertTrue(self.tick())
        self.f.restart()
        self.bind()
        self.assertFalse(self.tick(30))
        self.assertTrue(self.tick(30))
        self.assertEqual(len(self.calls),5)
        self.github=lambda:Reply([],200,**{"X-RateLimit-Remaining":"0","X-RateLimit-Reset":str(self.f.now+300)})
        self.assertTrue(self.tick(120))
        self.assertEqual(len(self.calls),8)
        self.assertTrue(self.tick(60))
        self.assertEqual(len(self.calls),10)

    def test_stop_between_endpoints_and_expired_lease_discard_observations(self):
        def stop(chain):
            self.f.stop()
            return self.height(chain)
        self.rpc=stop
        self.assertFalse(self.tick())
        self.assertEqual(len(self.calls),1)
        self.assertFalse(self.f.rows("SELECT * FROM operations_samples"))
        self.f.restart()
        self.bind()
        self.f.update("UPDATE org_control SET enabled=1")
        def expired():
            self.f.now+=sampler.LEASE
            return Reply([])
        self.rpc=None
        self.github=expired
        self.assertFalse(self.tick(sampler.LEASE))
        self.assertFalse(self.f.rows("SELECT * FROM operations_samples"))
        self.assertFalse(self.f.rows("SELECT * FROM research_activity"))
        self.github=None
        self.assertTrue(self.tick())

    def test_overlapping_worker_and_unrelated_writes_do_not_duplicate_a_poll(self):
        def overlap(chain):
            self.assertFalse(self.tick())
            self.f.ask("engineering")
            return self.height(chain)
        self.rpc=overlap
        self.assertTrue(self.tick())
        self.assertEqual(len(self.calls),3)
        self.assertEqual(len(self.f.rows("SELECT * FROM org_events WHERE kind='message'")),2)
        with org_store.database(self.f.path) as db:
            report=org_signals._testnet(db,None,self.f.now)
            self.assertTrue(org_signals.same_public_reading(db,self.f.now+12,report,"What is the latest height?"))
            self.assertFalse(org_signals.same_public_reading(db,self.f.now+181,report,"What is the latest height?"))

    def test_daemon_pulse_stages_one_sampler_without_an_owner_message(self):
        try:
            from studio import cloud_daemon
        except ImportError:
            self.skipTest("Requires the hosted daemon dependencies")
        self.service.config=SimpleNamespace(workers=1)
        self.service.heartbeat=Mock()
        self.f.swarm.org_server_capacity=Mock()
        def finish(stop,*args):
            self.assertTrue(done.wait(2))
            stop.set()
        done=Event()
        original=sampler.tick
        def complete(service):
            try:
                return original(service,clock=lambda:self.f.now)
            finally:
                done.set()
        for module in ("cloud_servers","cloud_email_invites"):
            self.enterContext(patch(f"studio.{module}.tick",return_value=False))
        self.enterContext(patch.object(sampler,"tick",side_effect=complete))
        self.enterContext(patch.object(cloud_daemon,"_wait",side_effect=finish))
        cloud_daemon._schedule(self.service,5,30)
        self.service.heartbeat.assert_called_once()
        self.assertEqual(len(self.calls),3)
        self.assertFalse(self.f.request.called)

    def test_malformed_github_and_http_redirects_cannot_introduce_new_assets(self):
        for unexpected in [Reply([],301,Location="https://invalid.example/studio"),Reply(b"x"*(operations.MAX_REPLY+1)),
                           Reply([dict(state="open",updated_at=stamp(self.f.now),title="RPC",number=32,
                                       html_url="https://example.invalid/not-approved")]),
                           Reply([dict(draft=False,prerelease=False,tag_name="v1.2.4",
                               published_at=stamp(self.f.now-60),html_url="https://example.invalid/not-approved")])]:
            self.github=lambda:unexpected
            self.assertTrue(self.tick(30))
        self.assertEqual(len([c for c in self.calls if c[1]=="GET"]),4)
        self.assertTrue(all(c[0]=="api.github.com" for c in self.calls if c[1]=="GET"))
        self.assertEqual(self.view()["research"]["failed"],4)
        self.assertEqual(self.view()["research"]["status"],"failed")
        self.assertIn("No fresh",self.reading("developers")["body"])
        self.assertNotIn("example.invalid",str(self.view()))

    def test_reauthorization_and_queued_shutdown_before_fetch(self):
        def changed(chain):
            self.f.update("UPDATE org_control SET epoch=epoch+1")
            return self.height(chain)
        self.rpc=changed
        self.assertFalse(self.tick())
        self.assertEqual(len(self.calls),1)
        self.assertFalse(self.f.rows("SELECT * FROM operations_samples"))
        def shutdown(chain):
            self.f.swarm.org_shutdown.set()
            return self.height(chain)
        self.rpc=shutdown
        self.assertFalse(self.tick(sampler.LEASE))
        self.assertEqual(len(self.calls),2)
        self.assertFalse(self.f.rows("SELECT * FROM operations_samples"))

    def test_release_merge_and_title_classification_survive_sampling_without_free_text(self):
        self.github=lambda:Reply([
            dict(state="closed",updated_at=stamp(self.f.now-10),merged_at=stamp(self.f.now-20),title="Blobs and notes",
                 number=60,html_url="https://github.com/syscoin/syscoin/pull/60"),
            dict(state="closed",merged_at=None,number=61),
            dict(state="open",updated_at=stamp(self.f.now-20),title="Title with https://example.invalid",
                 number=62,html_url="https://github.com/syscoin/syscoin/pull/62")])
        self.assertTrue(self.tick())
        report=self.reading("upstream",30)
        self.assertIn("batch data",report["body"])
        self.assertIn("PR merged",report["body"])
        self.assertIn("(30s ago)",report["body"])
        self.assertNotIn("example.invalid",str(report))
        self.assertNotIn("notes",str(report))
        self.github=lambda:Reply([dict(draft=True,prerelease=False),dict(draft=False,prerelease=True)])
        self.assertTrue(self.tick(30))
        self.assertNotIn("release published",self.reading("upstream")["body"])
