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
from tests import test_pg_dispatch as dispatch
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
            payload=json.loads(await proc.stdin.read())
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

    def offer(self):
        self.login()
        public=userkey()
        raw=request(dict(fingerprint=public.get_fingerprint(),host_key=public.export_public_key().decode()),userkey())
        raw["host"]="8.8.8.8"
        missing=servers.cloud_machine.IMAGE_ISSUES["image_missing"]
        poll=self.enterContext(patch.object(transport,"call",return_value=(SAMPLE,"active","",missing)))
        page=self.client.post(web.API+"resource",json=raw).json()
        slot=page["selected"]
        row=page["servers"][slot]
        self.assertTrue(row["prepare_cpu"])
        poll.assert_called_once()
        return dict(slot=slot,revision=1,action="prepare_cpu",observed=row["last_seen"],confirm=True)

    def test_only_fresh_owner_can_prepare_one_confirmed_missing_image(self):
        data=self.offer()
        call=self.enterContext(patch.object(transport,"prepare",return_value=(SAMPLE,"active",IMAGE)))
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

    def during_prepare(self, report):
        data=self.offer()
        def delayed(info):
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
        def overlap(_):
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
        reason=servers.cloud_machine.IMAGE_ISSUES["daemon_unreachable"]
        with patch.object(transport,"prepare",return_value=(SAMPLE,"active","",reason,True)):
            page=self.client.post(web.API+"resource",json=data).json()
        self.assertEqual(page["preparation"],"unconfirmed")
        self.assertFalse(page["servers"][data["slot"]]["available"])

    def test_login_change_after_dispatch_cannot_certify_the_new_target(self):
        data=self.offer()
        def sent(_):
            self.enterContext(patch.object(servers,"_select",side_effect=servers.Conflict("Changed")))
            return SAMPLE,"active",IMAGE
        with patch.object(transport,"prepare",side_effect=sent) as send:
            page=self.client.post(web.API+"resource",json=data).json()
        self.assertEqual(page,{"selected":data["slot"],"preparation":"unconfirmed"})
        send.assert_called_once()

    def test_failed_pull_is_still_failed_when_load_rises(self):
        data=self.offer()
        reason=servers.cloud_machine.IMAGE_ISSUES["image_missing"]
        with patch.object(transport,"prepare",return_value=({**SAMPLE,"load100":9999},"active","",reason,True)):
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
        f=self.f=dispatch.SharedDispatch()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.now=f.now
        self.path=f.owner.swarm.db_path

    def test_durable_alert_delivered_once_and_cleared_on_recovery(self):
        now=self.now
        self.f.start(50)
        def record(t,status="failed"):
            with store.database(self.path,write=True) as db:
                org_fleet.sample(db,"sequencer",1,"Testnet sequencers",now+t,SAMPLE,service=status)
        record(0)
        record(30)
        record(60)
        with store.database(self.f.cold().swarm.db_path) as db:
            alerts=db.execute("SELECT * FROM org_events WHERE kind='infrastructure'").fetchall()
            self.assertEqual(len(alerts),1)
            self.assertEqual(alerts[0]["peer_id"],"engineering")
            self.assertIn("Testnet sequencers",str(org_delivery.packet(db,"engineering")))
            self.assertEqual(org_fleet.inventory(db,now+65)[0]["issue"],"Monitored service failed")
        record(70,"active")
        with store.database(self.path,write=True) as db:
            self.assertNotIn("Testnet sequencers",str(org_delivery.packet(db,"engineering")))
            org_fleet.watch(db,now+170)
            org_fleet.watch(db,now+200)
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE kind='infrastructure' AND unread").fetchone()[0],1)
            self.assertIn("overdue",str(org_delivery.packet(db,"engineering")))
            org_fleet.configure(db,"sequencer",2,"",now+203)
            self.assertNotIn("overdue",str(org_delivery.packet(db,"engineering")))

    def test_declined_job_withdraws_the_offer_until_a_new_sample(self):
        self._decline_job()

    def test_report_committed_before_refusal_must_be_rechecked(self):
        self._decline_job("failed")

    def test_lost_recheck_does_not_restore_an_old_offer(self):
        self._decline_job("lost")

    def test_overlap_can_confirm_recovery_without_repeating_a_job(self):
        self._decline_job("active")

    def _decline_job(self, recheck=None):
        public=userkey()
        body=request(dict(fingerprint=public.get_fingerprint(),host_key=public.export_public_key().decode()),userkey())
        body["host"]="8.8.8.8"
        with patch.object(transport,"call",return_value=(SAMPLE,"active",IMAGE)):
            self.f.action("resource",**body)
            self.f.start(50)
            now=int(time.time())
            with store.database(self.path,write=True) as db:
                actor=store.member(db,"operations")
                ctx={}
                org_compute.attach(db,actor,now,ctx,dict(properties={},required=[]))
                org_compute.stage(db,actor,1,now,ctx,dict(job=0,action="cpu",program="print(42)",purpose="Check"))
            config,=servers._configs(self.f.worker)
            task=servers._probe(self.f.worker,*config)
            slot,revision,_=config
            def refuse(info,job=None,**options):
                if job is None:
                    self.assertEqual(options,{"timeout":8})
                    if recheck=="lost":
                        raise ValueError("Monitor timed out.")
                    return SAMPLE,recheck,IMAGE
                # The monitor reads healthy during handoff. Its reply can
                # arrive on either side of the refused dispatch receipt.
                with store.database(self.path,write=True) as db:
                    # Tie the overlap to the actual dispatch sample. Job
                    # staging can precede that sample by a clock tick.
                    self.sampled_at,=db.execute("""SELECT checked FROM org_server_observations
                        WHERE slot=? AND revision=?""",(slot,revision)).fetchone()
                    self.late=org_fleet.begin_probe(db,slot,revision)
                    if recheck:
                        self.assertTrue(org_fleet.sample(db,slot,revision,"RPC",self.sampled_at,SAMPLE,
                            service="active",offer=True,probe=self.late))
                return "unavailable"
            with patch.object(transport,"call",side_effect=refuse) as transport_call:
                servers._execute(self.f.worker,*task)
            self.assertEqual(transport_call.call_count,2 if recheck else 1)
            self.assertEqual(sum(len(c.args)>1 for c in transport_call.call_args_list),1)
            with store.database(self.f.cold().swarm.db_path,write=True) as db:
                self.assertFalse(org_fleet.sample(db,slot,revision,"RPC",self.sampled_at+1,SAMPLE,
                    service="active",offer=True,probe=self.late))
                self.assertEqual(bool(db.execute("SELECT 1 FROM org_compute_hosts").fetchone()),recheck=="active")
                self.assertEqual(org_compute.evidence(db,task[-1]["job"])["state"],"failed")
            self.assertTrue(servers._probe(self.f.worker,*config,monitor_only=True))
            with store.database(self.path) as db:
                self.assertTrue(db.execute("SELECT 1 FROM org_compute_hosts").fetchone())

    def test_controlled_dispatch_backpressure_and_receipt(self):
        public=userkey()
        body=request(dict(fingerprint=public.get_fingerprint(),host_key=public.export_public_key().decode()),userkey())
        body["host"]="8.8.8.8"
        calls=[]
        def login(config,task=None):
            calls.append(bool(task))
            return "[42]" if task else (SAMPLE,"active",IMAGE)
        self.enterContext(patch.object(transport,"call",side_effect=login))
        self.f.action("resource",**body)
        self.now=int(time.time())
        self.f.start(50)
        with store.database(self.path,write=True) as db:
            actor=store.member(db,"operations")
            ctx={}
            org_compute.attach(db,actor,self.now,ctx,dict(properties={},required=[]))
            self.assertIn("RPC and explorers",str(ctx))
            self.assertTrue(ctx["compute_pool"]["cpu"])
            self.assertNotIn("8.8.8.8",str(ctx))
            org_compute.stage(db,actor,1,self.now,ctx,dict(job=0,action="cpu",program="print(42)",purpose="Check"))
        with ThreadPoolExecutor(2) as runner:
            servers.tick(self.f.worker,runner)
            servers.tick(self.f.cold(),runner)
        self.assertEqual(calls.count(True),1)
        with store.database(self.path) as db:
            self.assertEqual(org_compute.overview(db,self.now)["jobs"][0]["output"],"[42]")
            self.assertEqual(org_compute.evidence(db,1)["environment"]["image"],IMAGE)
        self.f.stop()
        with store.database(self.path,write=True) as db:
            for sec in (10,40,70):
                org_fleet.sample(db,"faucet",1,"Faucet",self.now+sec,{**SAMPLE,"disk_free_mib":30},offer=True)
            self.assertFalse(db.execute("SELECT * FROM org_compute_hosts WHERE slot='faucet'").fetchone())
            self.assertFalse(db.execute("SELECT * FROM org_events WHERE kind='infrastructure' AND unread").fetchone())
