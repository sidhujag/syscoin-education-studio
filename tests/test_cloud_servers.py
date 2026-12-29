"""Disposable SSH endpoint, local PG and scripted choices. No user key or real host."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
import time
from threading import Thread
from unittest import TestCase, SkipTest
from unittest.mock import patch

if not os.getenv("STUDIO_TEST_PG_URL") or not importlib.util.find_spec("asyncssh"):
    raise SkipTest("Local SSH fixture and disposable PG required")
import asyncssh
from studio import cloud_ssh as transport, cloud_resources as vault, cloud_servers as servers
from studio import org_fleet, org_delivery, org_compute, org_store as store
from tests.independent_pg_fixture import IndependentService
from tests import test_vercel_http as web

SAMPLE=dict(cores=8,load100=10,ram_available_mib=32000,disk_free_mib=70000,disk_total_mib=86000)
IMAGE="sha256:"+"a"*64


def userkey():
    return asyncssh.generate_private_key("ssh-ed25519")


def request(host,key):
    return dict(slot="new",revision=0,action="connect",label="RPC and explorers",host="203.0.113.8",
                username="studio",unit="rpc.service",jobs=True,**host,
                key=key.export_private_key("openssh","test-only").decode(),passphrase="test-only")


class Transport(TestCase):
    def setUp(self):
        self.host=userkey()
        self.client=userkey()
        self.seen=[]
        self.loop=loop=asyncio.new_event_loop()
        thread=Thread(target=loop.run_forever,daemon=True)
        thread.start()
        self.addCleanup(loop.close)
        self.addCleanup(thread.join)
        self.addCleanup(loop.call_soon_threadsafe,loop.stop)
        entered=self.seen
        allowed=self.client.convert_to_public()

        class Fixture(asyncssh.SSHServer):
            def begin_auth(self,username):
                entered.append(username)
                return True
            def public_key_auth_supported(self):
                return True
            def validate_public_key(self,username,key):
                return username=="studio" and key==allowed

        async def serve(proc):
            raw=await proc.stdin.read()
            if not raw:  # A final authority refusal closes the empty stdin.
                proc.exit(0)
                return
            payload=json.loads(raw)
            entered.append((proc.command,payload))
            body=dict(output="[42]") if "program" in payload else dict(metrics=SAMPLE,status="active",image=IMAGE)
            proc.stdout.write(json.dumps(body))
            proc.exit(0)

        async def create():
            return await asyncssh.create_server(Fixture,"127.0.0.1",0,server_host_keys=[self.host],
                                               process_factory=serve,config=None)
        listener=asyncio.run_coroutine_threadsafe(create(),loop).result(5)
        self.addCleanup(loop.call_soon_threadsafe,listener.close)
        self.enterContext(patch.object(transport,"PORT",listener.get_port()))
        self.enterContext(patch.object(transport,"address",return_value="127.0.0.1"))

    def test_separate_owner_image_request_contains_no_program_or_external_target(self):
        config=transport.profile(request(transport.identity("fixture"),self.client))
        self.assertEqual(transport.prepare(config),(SAMPLE,"active",IMAGE))
        self.assertEqual(self.seen[1],(transport.COMMAND,dict(unit="rpc.service",jobs=True,prepare_cpu=True)))
        with self.assertRaises(ValueError):
            transport.prepare({**config,"jobs":False})
        self.assertEqual(len(self.seen),2)

    def test_prepare_final_guard_before_stdin(self):
        config=transport.profile(request(transport.identity("fixture"),self.client))
        calls=[]
        def denied():
            calls.append("denied")
            return False
        with self.assertRaises(ValueError):
            transport.prepare(config,before_send=denied)
        self.assertEqual(calls,["denied"])
        # Authentication can finish; the fixed process receives no payload.
        self.assertEqual(self.seen,["studio"])
        def allowed():
            calls.append("allowed")
            return True
        self.assertEqual(transport.prepare(config,before_send=allowed),(SAMPLE,"active",IMAGE))
        self.assertEqual(calls,["denied","allowed"])
        self.assertEqual(self.seen,["studio","studio",(transport.COMMAND,dict(unit="rpc.service",jobs=True,prepare_cpu=True))])

    def test_real_ssh_encrypted_key_host_pin_and_fixed_program(self):
        trust=transport.identity("fixture")
        self.assertEqual(trust["fingerprint"],self.host.get_fingerprint())
        self.assertEqual(self.seen,[])
        config=transport.profile(request(trust,self.client))
        self.assertNotIn("test-only",json.dumps(config))
        self.assertEqual(transport.call(config),(SAMPLE,"active",IMAGE))
        self.assertEqual(transport.call(config,dict(program="print(42)",image=IMAGE)),"[42]")
        self.assertEqual(len(self.seen),4)
        self.assertEqual([v[0] for v in self.seen[1::2]],[transport.COMMAND]*2)
        self.assertNotIn("print(42)",transport.COMMAND)
        self.assertNotIn("PRIVATE KEY",str(self.seen))
        with self.assertRaisesRegex(ValueError,"identity changed"):
            transport.call({**config,"host_key":userkey().export_public_key().decode()})
        self.assertEqual(len(self.seen),4)
        with self.assertRaisesRegex(ValueError,"declined"):
            transport.call(transport.profile(request(trust,userkey())))
        self.assertEqual(len(self.seen),5)


class Access(TestCase):
    setUp,open,cold,identity,login = (web.VercelHTTP.setUp,web.VercelHTTP.open,web.VercelHTTP.cold,
                                     web.VercelHTTP.identity,web.VercelHTTP.login)

    def prepared(self,result):
        def dispatch(info,*,before_send):
            self.assertTrue(before_send())
            return result
        return dispatch

    def offer(self):
        self.login()
        public=userkey()
        raw=request(dict(fingerprint=public.get_fingerprint(),host_key=public.export_public_key().decode()),userkey())
        raw["host"]="8.8.8.8"
        missing="image_missing"
        poll=self.enterContext(patch.object(transport,"call",return_value=(SAMPLE,"active","",missing)))
        page=self.client.post(web.API+"resource",json=raw).json()
        slot=page["selected"]
        row=page["servers"][slot]
        self.assertTrue(row["prepare_cpu"])
        self.assertEqual(row["cpu_reason_code"],"image_missing")
        self.assertIn("image missing",row["cpu_reason"])
        poll.assert_called_once()
        return dict(slot=slot,revision=1,action="prepare_cpu",observed=row["last_seen"],confirm=True)

    def test_only_fresh_owner_can_prepare_one_confirmed_missing_image(self):
        data=self.offer()
        call=self.enterContext(patch.object(transport,"prepare",side_effect=self.prepared((SAMPLE,"active",IMAGE))))
        reader=self.open()
        self.login("reader",reader)
        self.assertEqual(reader.post(web.API+"resource",json=data).status_code,403)
        for change in (dict(revision=0),dict(observed=data["observed"]-1),dict(confirm=1),dict(image=IMAGE)):
            self.assertIn(self.client.post(web.API+"resource",json={**data,**change}).status_code,(400,409))
        with patch.object(self.service.identity,"_clock",return_value=int(time.time())+301):
            self.assertEqual(self.client.post(web.API+"resource",json=data).status_code,428)
        call.assert_not_called()
        page=self.client.post(web.API+"resource",json=data).json()
        self.assertEqual(page["preparation"],"ready")
        row=page["servers"][data["slot"]]
        self.assertEqual(row["revision"],1)
        self.assertTrue(row["available"])
        self.assertNotIn("prepare_cpu",row)
        self.assertEqual(self.cold(self.client).post(web.API+"resource",json=data).status_code,409)
        call.assert_called_once()

    def test_revoked_before_initial_dispatch_releases_only_own_preparation(self):
        data=self.offer()
        token=self.client.cookies[web.cloud.SESSION]
        database=vault._database
        from contextlib import contextmanager
        first=True
        @contextmanager
        def after_reservation(service,*args,**kwargs):
            nonlocal first
            with database(service,*args,**kwargs) as pair:
                yield pair
            if first:
                first=False
                service.identity.logout(token)
        with patch.object(vault,"_database",side_effect=after_reservation), \
                patch.object(transport,"prepare") as dispatch:
            self.assertEqual(self.client.post(web.API+"resource",json=data).status_code,428)
            dispatch.assert_not_called()
        self.login()
        self.assertTrue(self.client.get(web.API+"resources").json()["servers"][data["slot"]]["prepare_cpu"])
        with patch.object(transport,"prepare",side_effect=self.prepared((SAMPLE,"active",IMAGE))) as dispatch:
            self.assertEqual(self.client.post(web.API+"resource",json=data).json()["preparation"],"ready")
            dispatch.assert_called_once()

    def test_revoked_before_dispatch_does_not_erase_a_newer_probe_fence(self):
        data=self.offer()
        token=self.client.cookies[web.cloud.SESSION]
        original=vault._database
        from contextlib import contextmanager
        first=True
        @contextmanager
        def after_reservation(service,*args,**kwargs):
            nonlocal first
            with original(service,*args,**kwargs) as pair:
                yield pair
            if first:
                first=False
                with store.database(service.swarm.db_path,write=True) as db:
                    self.assertIsNotNone(org_fleet.begin_probe(db,data["slot"],1))
                service.identity.logout(token)
        with patch.object(vault,"_database",side_effect=after_reservation), \
                patch.object(transport,"prepare") as dispatch:
            self.assertEqual(self.client.post(web.API+"resource",json=data).status_code,428)
            dispatch.assert_not_called()
        self.login()
        entry=self.client.get(web.API+"resources").json()["servers"][data["slot"]]
        self.assertNotIn("prepare_cpu",entry)
        with store.database(self.service.swarm.db_path) as db:
            started=db.execute("SELECT started FROM org_cpu_preparations WHERE slot=%s",(data["slot"],)).fetchone()[0]
            latest=next(iter(org_fleet.inventory(db,started,revisions={data["slot"]:1})))
            self.assertFalse(servers.can_prepare(db,entry,latest,started+149))
            self.assertTrue(servers.can_prepare(db,entry,latest,started+150))

    def test_revoked_after_ssh_setup_but_before_payload_is_not_dispatched(self):
        data=self.offer()
        token=self.client.cookies[web.cloud.SESSION]
        async def connected(config,job,*,prepare_cpu,before_send):
            self.assertIsNone(job)
            self.assertTrue(prepare_cpu)
            self.service.identity.logout(token)
            self.assertFalse(before_send())
            raise ValueError("No payload sent")
        with patch.object(transport,"_call",side_effect=connected) as send:
            self.assertEqual(self.client.post(web.API+"resource",json=data).status_code,428)
            send.assert_called_once()
        self.login()
        row=self.client.get(web.API+"resources").json()["servers"][data["slot"]]
        self.assertTrue(row["prepare_cpu"])
        self.assertFalse(row["available"])
        with patch.object(transport,"prepare",side_effect=self.prepared((SAMPLE,"active",IMAGE))) as send:
            self.assertEqual(self.client.post(web.API+"resource",json=data).json()["preparation"],"ready")
            send.assert_called_once()

    def test_replaced_server_after_ssh_setup_does_not_dispatch_or_clear_newer_probe(self):
        data=self.offer()
        other=self.open(cookies=self.client.cookies)
        async def connected(config,job,*,prepare_cpu,before_send):
            self.assertIsNone(job)
            self.assertTrue(prepare_cpu)
            reply=other.post(web.API+"resource",json=dict(slot=data["slot"],revision=1,action="update",
                label="No shared CPU",unit="rpc.service",jobs=False))
            self.assertEqual(reply.status_code,200)
            self.assertFalse(before_send())
            raise ValueError("No payload sent")
        with patch.object(transport,"_call",side_effect=connected) as send:
            self.assertEqual(self.client.post(web.API+"resource",json=data).status_code,409)
            send.assert_called_once()
        row=other.get(web.API+"resources").json()["servers"][data["slot"]]
        self.assertEqual(row["revision"],2)
        self.assertFalse(row["jobs"])
        self.assertFalse(row["available"])
        with store.database(self.service.swarm.db_path) as db:
            self.assertIsNotNone(db.execute("SELECT 1 FROM org_cpu_preparations WHERE slot=%s",(data["slot"],)).fetchone())

    def test_preparation_guard_does_not_clear_intervening_probe(self):
        data=self.offer()
        pending=[]
        async def connected(config,job,*,prepare_cpu,before_send):
            with store.database(self.service.swarm.db_path,write=True) as db:
                started,=db.execute("SELECT started FROM org_cpu_preparations WHERE slot=%s",(data["slot"],)).fetchone()
                pending.append(started)
                self.assertIsNotNone(org_fleet.begin_probe(db,data["slot"],1))
            self.assertFalse(before_send())
            raise ValueError("No payload sent")
        with patch.object(transport,"_call",side_effect=connected) as send:
            self.assertEqual(self.client.post(web.API+"resource",json=data).status_code,409)
            send.assert_called_once()
        with store.database(self.service.swarm.db_path) as db:
            self.assertEqual(db.execute("SELECT started FROM org_cpu_preparations WHERE slot=%s",(data["slot"],)).fetchone()[0],pending[0])

    def test_preparation_guard_does_not_clear_replaced_reservation(self):
        data=self.offer()
        replacement=[]
        async def connected(config,job,*,prepare_cpu,before_send):
            with store.database(self.service.swarm.db_path,write=True) as db:
                started,=db.execute("SELECT started FROM org_cpu_preparations WHERE slot=%s",(data["slot"],)).fetchone()
                replacement.append(started+1)
                db.execute("UPDATE org_cpu_preparations SET started=%s WHERE slot=%s",(replacement[0],data["slot"]))
            self.assertFalse(before_send())
            raise ValueError("No payload sent")
        with patch.object(transport,"_call",side_effect=connected) as send:
            self.assertEqual(self.client.post(web.API+"resource",json=data).status_code,409)
            send.assert_called_once()
        with store.database(self.service.swarm.db_path) as db:
            self.assertEqual(db.execute("SELECT started FROM org_cpu_preparations WHERE slot=%s",(data["slot"],)).fetchone()[0],replacement[0])

    def test_prepare_settles_once_after_original_session_is_revoked(self):
        data=self.offer()
        token=self.client.cookies[web.cloud.SESSION]
        def dispatched(_,*,before_send):
            self.assertTrue(before_send())
            self.service.identity.logout(token)
            return SAMPLE,"active",IMAGE
        with patch.object(transport,"prepare",side_effect=dispatched) as send, \
                patch.object(transport,"call") as probe:
            page=self.client.post(web.API+"resource",json=data)
            self.assertEqual(page.status_code,200)
            self.assertEqual(page.json(),{"selected":data["slot"],"preparation":"ready"})
            send.assert_called_once()
            probe.assert_not_called()
            self.login()
            inventory=self.client.get(web.API+"resources").json()
            self.assertTrue(inventory["servers"][data["slot"]]["available"])
            self.assertEqual(self.client.post(web.API+"resource",json=data).status_code,409)
            send.assert_called_once()

    def during_prepare(self, report):
        data=self.offer()
        def delayed(info,*,before_send):
            self.assertTrue(before_send())
            # A new sample starts and commits while the single pull is outside
            # both databases. Its available reading may now be obsolete.
            with patch.object(transport,"call",return_value=(SAMPLE,"active",IMAGE)):
                self.assertTrue(servers._probe(self.service,data["slot"],1,info,monitor_only=True))
            return SAMPLE,"failed",IMAGE
        with patch.object(transport,"prepare",side_effect=delayed) as send, \
             patch.object(transport,"call",side_effect=report) as read:
            page=self.client.post(web.API+"resource",json=data).json()
            send.assert_called_once()
            read.assert_called_once_with(send.call_args.args[0],timeout=8)
        return page["preparation"],page["servers"][data["slot"]]

    def test_overlap_rechecks_current_service_and_withdraws_capacity(self):
        state,row=self.during_prepare(lambda *a,**k:(SAMPLE,"failed",IMAGE))
        self.assertEqual(state,"ready")
        self.assertFalse(row["available"])
        self.assertIn("failed",row["issue"])

    def test_overlap_rechecks_current_capacity_once(self):
        state,row=self.during_prepare(lambda *a,**k:(SAMPLE,"active",IMAGE))
        self.assertEqual(state,"ready")
        self.assertTrue(row["available"])

    def test_overlap_lost_recheck_does_not_keep_an_old_offer(self):
        state,row=self.during_prepare(ValueError("Unavailable"))
        self.assertEqual(state,"unconfirmed")
        self.assertFalse(row["available"])

    def test_lost_receipt_no_retry_through_restart_or_another_tab(self):
        data=self.offer()
        other=self.cold(self.client)
        def overlap(_,*,before_send):
            self.assertTrue(before_send())
            self.assertEqual(other.post(web.API+"resource",json=data).status_code,409)
            raise ValueError("private")
        with patch.object(transport,"prepare",side_effect=overlap) as send:
            page=self.client.post(web.API+"resource",json=data).json()
            self.assertEqual(page["preparation"],"unconfirmed")
            self.assertNotIn("prepare_cpu",page["servers"][data["slot"]])
            self.assertEqual(self.cold(self.client).post(web.API+"resource",json=data).status_code,409)
            send.assert_called_once()

    def test_inspection_after_download_lost(self):
        data=self.offer()
        reason="daemon_unreachable"
        with patch.object(transport,"prepare",side_effect=self.prepared((SAMPLE,"active","",reason,True))):
            page=self.client.post(web.API+"resource",json=data).json()
        self.assertEqual(page["preparation"],"unconfirmed")
        self.assertFalse(page["servers"][data["slot"]]["available"])

    def test_login_change_after_dispatch_cannot_certify_the_new_target(self):
        data=self.offer()
        def sent(_,*,before_send):
            self.assertTrue(before_send())
            self.enterContext(patch.object(servers,"_select",side_effect=servers.Conflict("Changed")))
            return SAMPLE,"active",IMAGE
        with patch.object(transport,"prepare",side_effect=sent) as send:
            page=self.client.post(web.API+"resource",json=data).json()
        self.assertEqual(page,{"selected":data["slot"],"preparation":"unconfirmed"})
        send.assert_called_once()

    def test_failed_pull_is_still_failed_when_load_rises(self):
        data=self.offer()
        reason="image_missing"
        with patch.object(transport,"prepare",side_effect=self.prepared(({**SAMPLE,"load100":9999},"active","",reason,True))):
            page=self.client.post(web.API+"resource",json=data).json()
        self.assertEqual(page["preparation"],"failed")

    def test_fresh_file_login_revoke_and_private_inventory(self):
        public=userkey()
        raw=request(dict(fingerprint=public.get_fingerprint(),host_key=public.export_public_key().decode()),userkey())
        post=lambda payload:self.client.post(web.API+"resource",json=payload)
        self.assertEqual(post(raw).status_code,401)
        self.login("reader")
        self.assertEqual(post(raw).status_code,403)
        self.client=self.open()
        self.login()
        mock=self.enterContext(patch.object(transport,"call",return_value=(SAMPLE,"active",IMAGE)))
        # A private literal and a mismatched host pin are refused before connecting.
        for update in ({"host":"127.0.0.1"},{"host":"169.254.169.254"},{"host":"10.2.3.4"},
                       {"host":"localhost"},{"unit":"web;true"},{"username":"root"},
                       {"key":"bad"},{"passphrase":"wrong"},{"fingerprint":"changed"}):
            with self.subTest(field=list(update)):
                response=post({**raw,"host":"8.8.8.8",**update})
                self.assertEqual(response.status_code,400)
                self.assertNotIn("test-only",response.text)
        mock.assert_not_called()
        raw["host"]="8.8.8.8"
        saved=post(raw)
        self.assertEqual(saved.status_code,200)
        slot=saved.json()["selected"]
        self.assertTrue(saved.json()["servers"][slot]["available"])
        self.assertNotIn("PRIVATE KEY",saved.text)
        self.assertEqual(post(raw).status_code,409)
        with self.pool.connection() as pg:
            row=pg.execute("SELECT * FROM studio_resources WHERE slot=%s",(slot,)).fetchone()
            for value in ("PRIVATE KEY","test-only",raw["host"],raw["username"]):
                self.assertNotIn(value,str(row))
        self.client=self.cold(self.client)
        data=self.client.get(web.API+"resources")
        self.assertNotIn("PRIVATE KEY",data.text)
        self.assertEqual(data.json()["servers"][slot]["service"],"active")
        exposed=str(vault.capacity(self.service))
        self.assertIn(raw["label"],exposed)
        for private in ("PRIVATE KEY",raw["host"],raw["fingerprint"],raw["unit"],"test-only"):
            self.assertNotIn(private,exposed)
        self.assertEqual(post(dict(slot=slot,action="reveal",revision=1)).status_code,400)
        info=dict(slot=slot,action="update",revision=1,unit="",jobs=False,label="General")
        self.assertEqual(post(info).status_code,200)
        self.assertEqual(post(info).status_code,409)
        self.assertNotIn(slot,post(dict(slot=slot,action="revoke",revision=2)).json()["servers"])
        self.assertNotIn("General",str(vault.capacity(self.service)))
        with self.pool.connection() as db:
            db.execute("UPDATE studio_auth_sessions SET fresh_until=0")
        self.assertEqual(post(raw).status_code,428)


class Monitoring(TestCase):
    def setUp(self):
        f=self.f=IndependentService()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.now=f.now
        self.path=f.owner.swarm.db_path


    def test_independent_owner_monitor_persists_health_without_faking_an_agent_notification(self):
        public=userkey()
        raw=request(dict(fingerprint=public.get_fingerprint(),host_key=public.export_public_key().decode()),userkey())
        raw["host"]="8.8.8.8"
        calls=self.enterContext(patch.object(transport,"call",return_value=(SAMPLE,"active",IMAGE)))
        saved=self.f.action("resource",**raw)
        slot=saved["selected"]
        self.assertTrue(saved["servers"][slot]["available"])
        now=int(time.time())
        def refresh(offset,result):
            calls.return_value=result
            with patch.object(time,"time",return_value=now+offset):
                self.assertEqual(servers.refresh(self.f.worker)["refreshed"],1)
                return self.f.action("resources")["servers"][slot]
        self.assertEqual(refresh(30,(SAMPLE,"failed",IMAGE))["issue"],"Monitored service failed")
        failed=refresh(60,(SAMPLE,"failed",IMAGE))
        self.assertFalse(failed["available"])
        self.assertEqual(failed["service"],"failed")
        # No central turn or opaque legacy infrastructure event masquerades
        # as an independently signed message. CPU grant pressure is covered
        # separately by the signed supervisor status and revocation tests.
        with store.database(self.path) as db:
            self.assertFalse(store.settings(db)["enabled"])
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE kind='infrastructure'").fetchone())
        self.f.owner=self.f.cold()
        ready=refresh(70,(SAMPLE,"active",IMAGE))
        self.assertTrue(ready["available"])
        self.assertFalse(ready["issue"])
        with patch.object(time,"time",return_value=now+160):
            stale=self.f.action("resources")["servers"][slot]
            self.assertFalse(stale["available"])
            self.assertIn("overdue",stale["issue"])
        self.assertNotIn(slot,self.f.action("resource",slot=slot,revision=1,action="revoke")["servers"])
        calls.reset_mock()
        self.assertEqual(servers.refresh(self.f.worker)["checked"],0)
        calls.assert_not_called()
