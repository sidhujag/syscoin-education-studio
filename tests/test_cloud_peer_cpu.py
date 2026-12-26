"""Signed CPU jobs through the real scheduler and SSH framing, with offline transports."""
from contextlib import nullcontext
from hashlib import sha256
from importlib.util import find_spec
import json
from threading import Event
from types import SimpleNamespace
from unittest import SkipTest, TestCase
from unittest.mock import AsyncMock, MagicMock, Mock, patch

if not find_spec("psycopg") or not find_spec("cryptography"):
    raise SkipTest("Hosted worker dependencies required.")

from studio import cloud_servers as servers, cloud_ssh as ssh, org_compute, org_fleet
from studio import org_peer_compute as jobs, org_shared_work, org_store as store
from tests import test_peer_compute as fixture
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace


class Dispatch(TestCase):
    def setUp(self):
        for name in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            guard=self.enterContext(patch(name,side_effect=AssertionError("Offline only.")))
            self.addCleanup(guard.assert_not_called)
        self.now=fixture.NOW
        self.path=seeded_roster.init(self,self.now)
        self.swarm=SimpleNamespace(db_path=self.path,org_shutdown=Event(),org_deployment="fixture")
        self.service=SimpleNamespace(swarm=self.swarm)
        self.info=dict(unit="rpc.service",jobs=True,host="offline",username="worker",label="Test",
                       private="synthetic",host_key="placeholder")
        self.config=(fixture.SLOT,1,self.info)
        self.revision=1
        self.enterContext(patch.object(servers,"time",SimpleNamespace(time=lambda:self.now)))
        self.enterContext(patch.object(servers.vault,"_database",side_effect=lambda *a,**k:
            nullcontext((SimpleNamespace(execute=self.sql),None))))
        self.enterContext(patch.object(servers,"_configs",return_value=[self.config]))
        self.enterContext(patch.object(ssh,"address",return_value="offline"))
        self.engine=MagicMock()
        self.enterContext(patch.object(ssh,"_library",return_value=self.engine))
        self.connection=MagicMock()
        self.engine.connect.return_value.__aenter__.return_value=self.connection
        self.connection.create_process.side_effect=self.open_process
        self.log=[]
        self.metrics=dict(fixture.HEALTH)
        self.status="active"
        self.image=fixture.IMAGE
        self.output="[10,4]"
        self.connected=self.written=None
        self.runners=Mock()

    def sql(self,query,args):
        if "SELECT 1 FROM studio_resources" in query:
            return SimpleNamespace(fetchone=lambda:(1,) if args==(fixture.SLOT,self.revision) else None)
        if "UPDATE studio_resources" not in query:
            raise AssertionError(query)

    def open_process(self,command,*,stderr):
        if self.connected:
            self.connected()
        channel=MagicMock()
        process=MagicMock()
        channel.__aenter__.return_value=process
        process.exit_status=0
        process.wait_closed=AsyncMock()

        def write(raw):
            payload=json.loads(raw)
            self.log.append((command,payload))
            if "program" in payload:
                if self.written:
                    self.written()
                result=dict(output=self.output)
            else:
                result=dict(metrics=self.metrics,status=self.status,image=self.image)
            process.stdout.read=AsyncMock(side_effect=[json.dumps(result).encode(),b""])

        process.stdin.write.side_effect=write
        return channel

    def submit(self,*,managers=False):
        with store.database(self.path,write=True) as db:
            self.actor=fixture.prepare(db,self.now)
            if managers:
                self.manager=fixture.Applicant(db,self.now,actor="protocol")
                self.outside=fixture.Applicant(db,self.now,actor="marketing")
            self.assertFalse(store.settings(db)["enabled"])
            self.assertTrue(servers._sample(db,fixture.SLOT,1,self.info,self.now,
                                            (self.metrics,self.status,self.image)))
            fixture.authorize(db,self.now)
            self.actor.submit(db,self.now)

    def claim(self):
        servers.tick(self.service,self.runners)
        self.runners.submit.assert_called_once()
        run,service,*args=self.runners.submit.call_args.args
        self.assertIs(run,servers._execute)
        self.assertIs(service,self.service)
        self.assertEqual(args[:3],list(self.config))
        self.assertIs(args[-1]["peer"],True)
        self.runners.reset_mock()
        return args

    def pause(self):
        with store.database(self.path,write=True) as db:
            org_shared_work.change(db,self.now,store.settings(db)["goal"],False)

    def receipt(self):
        with store.database(self.path) as db:
            return jobs.inspect(db,self.now,1,deployment="fixture")

    def test_stopped_only_authorized_task_reaches_the_fixed_runner(self):
        self.submit()
        with patch.object(org_compute,"exchange") as sponsored:
            args=self.claim()
            servers._execute(self.service,*args)
            servers._execute(self.service,*args)
            servers.tick(self.service,self.runners)
            sponsored.assert_not_called()
        self.runners.submit.assert_not_called()
        monitor=dict(unit=self.info["unit"],jobs=True)
        self.assertEqual(self.log,[(ssh.COMMAND,p) for p in
            (monitor,dict(monitor,program=fixture.PROGRAM,image=self.image),monitor)])
        self.assertEqual(self.engine.connect.call_count,3)
        self.assertFalse(self.engine.connect.call_args.kwargs["agent_forwarding"])
        receipt=self.receipt()
        self.assertEqual((receipt["state"],receipt["output"]),("completed",self.output))
        self.assertEqual(receipt["program_sha256"],sha256(self.log[1][1]["program"].encode()).hexdigest())
        self.assertEqual(receipt["image"],self.log[1][1]["image"])
        self.assertEqual([receipt["proof"][k] for k in ("cores","memory_mib","cpu_seconds")],[1,512,90])

    def test_monitor_is_read_only_and_stopped_unshared_has_no_job(self):
        with patch.object(org_compute,"exchange") as sponsored:
            servers.tick(self.service,self.runners)
            self.runners.submit.assert_not_called()
            self.submit()
            self.assertEqual(servers.refresh(self.service)["refreshed"],1)
            self.assertTrue(self.claim())
            sponsored.assert_not_called()
        self.assertFalse(any("program" in payload for _,payload in self.log))

    def test_pause_before_open_cancels_without_job_connection(self):
        self.submit()
        args=self.claim()
        self.pause()
        servers._execute(self.service,*args)
        self.assertEqual(self.engine.connect.call_count,1)
        self.assertEqual(self.receipt()["state"],"cancelled")

    def test_pause_during_login_refuses_input(self):
        self.submit()
        args=self.claim()
        self.connected=self.pause
        servers._execute(self.service,*args)
        self.assertEqual(self.connection.create_process.call_count,2)
        self.assertEqual(len(self.log),1)
        self.assertEqual(self.receipt()["state"],"cancelled")
        with store.database(self.path) as db:
            self.assertFalse(org_shared_work.access(db)["enabled"])

    def test_supervisor_revokes_during_login(self):
        self.submit()
        args=self.claim()
        def revoke():
            with store.database(self.path,write=True) as db:
                jobs.revoke(db,"coordinator",self.now,1,"stop-1","No more tests needed.")
        self.connected=revoke
        servers._execute(self.service,*args)
        self.assertEqual(len(self.log),1)
        receipt=self.receipt()
        self.assertEqual((receipt["state"],receipt["grant_state"]),("cancelled","revoked"))

    def test_new_server_revision_during_login_refuses_input(self):
        self.submit()
        args=self.claim()
        self.connected=lambda:setattr(self,"revision",2)
        servers._execute(self.service,*args)
        self.assertEqual(self.revision,2)
        self.assertEqual(len(self.log),1)
        self.assertEqual(self.receipt()["state"],"cancelled")

    def test_shutdown_during_login_refuses_input(self):
        self.submit()
        args=self.claim()
        self.connected=self.swarm.org_shutdown.set
        servers._execute(self.service,*args)
        self.assertTrue(self.swarm.org_shutdown.is_set())
        self.assertEqual(len(self.log),1)

    def test_swapped_program_at_final_write_refuses_input(self):
        self.submit()
        args=self.claim()
        transport=ssh.call
        with patch.object(ssh,"call",side_effect=lambda config,task,**kw:
                transport(config,dict(task,program="print(9)"),**kw)):
            servers._execute(self.service,*args)
        self.assertEqual(self.connection.create_process.call_count,2)
        self.assertEqual(len(self.log),1)
        self.assertEqual(self.receipt()["state"],"cancelled")

    def test_alerts_remove_the_offer_without_requesting_any_more_jobs(self):
        self.submit()
        for field,value,expected in (("load100",450,"Sustained CPU load"),
                                     ("ram_available_mib",700,"Low available memory")):
            self.metrics=dict(fixture.HEALTH,**{field:value})
            servers.tick(self.service,self.runners)
            self.runners.submit.assert_not_called()
            with store.database(self.path) as db:
                host,=org_fleet.inventory(db,self.now)
                self.assertIn(expected,host["issue"])
                self.assertFalse(host["available"])
            self.now+=10
        self.metrics=fixture.HEALTH
        self.assertTrue(self.claim())

    def test_healthy_at_claim_but_busy_during_login_refuses_input(self):
        self.submit()
        args=self.claim()
        def busy():
            with store.database(self.path,write=True) as db:
                org_fleet.sample(db,fixture.SLOT,1,"Test",self.now,
                    dict(self.metrics,ram_available_mib=512),jobs=True,service="active")
        self.connected=busy
        servers._execute(self.service,*args)
        self.assertEqual(len(self.log),1)
        with store.database(self.path) as db:
            self.assertIn("Low available memory",org_fleet.inventory(db,self.now)[0]["issue"])

    def test_refused_start_withdraws_offer_without_an_extra_probe(self):
        self.submit()
        args=self.claim()
        self.output="unavailable"
        servers._execute(self.service,*args)
        self.assertEqual(self.engine.connect.call_count,2)
        self.assertEqual(self.receipt()["state"],"failed")
        with store.database(self.path) as db:
            self.assertFalse(org_fleet.inventory(db,self.now)[0]["available"])

    def test_lost_receipt_never_retries(self):
        self.submit()
        args=self.claim()
        self.written=Mock(side_effect=OSError("Lost response"))
        servers._execute(self.service,*args)
        self.assertEqual(self.receipt()["state"],"unknown")
        self.now+=151
        servers._execute(self.service,*args)
        servers.tick(self.service,self.runners)
        self.runners.submit.assert_not_called()
        self.written.assert_called_once()
        self.assertEqual(sum("program" in payload for _,payload in self.log),1)

    def test_response_survives_permission_change_after_send(self):
        self.submit()
        args=self.claim()
        self.written=self.pause
        servers._execute(self.service,*args)
        self.assertEqual(self.receipt()["output"],self.output)
        with store.database(self.path) as db:
            self.assertFalse(org_shared_work.access(db)["enabled"])

    def test_late_response_after_expiry_is_not_a_new_execution(self):
        self.submit()
        args=self.claim()
        def expire():
            self.now+=151
            with store.database(self.path,write=True) as db:
                jobs.expire(db,self.now)
        self.written=expire
        servers._execute(self.service,*args)
        self.assertEqual(self.now,fixture.NOW+151)
        self.assertEqual(self.receipt()["state"],"unknown")
        servers.tick(self.service,self.runners)
        self.runners.submit.assert_not_called()
        self.assertEqual(sum("program" in payload for _,payload in self.log),1)

    def test_expired_claim_cancelled_after_worker_interruption(self):
        self.submit()
        args=self.claim()
        self.now+=46
        servers.tick(self.service,self.runners)
        self.runners.submit.assert_not_called()
        self.assertEqual(self.receipt()["state"],"cancelled")
        servers._execute(self.service,*args)
        self.assertEqual(len(self.log),2)

    def test_obsolete_worker_cannot_claim(self):
        self.submit()
        self.swarm.org_deployment="old"
        servers.tick(self.service,self.runners)
        self.runners.submit.assert_not_called()
        self.assertEqual(self.receipt()["state"],"queued")
        self.swarm.org_deployment="fixture"
        self.assertTrue(self.claim())

    def test_retired_sponsored_queue_never_dispatches_over_signed_peer(self):
        self.submit()
        self.swarm.model_provider="api"
        self.swarm.org_api_model="fixture"
        self.swarm.org_api_request=Mock()
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1,budget=32")
            # Current native shared schema retains public historic compute
            # receipts for owner inspection. Seed only the retained queue
            # record: no obsolete hosted startup or model/job admission.
            old=db.execute("""INSERT INTO org_compute
                (actor,turn,epoch,policy,created,device,purpose,program,fingerprint,state)
                SELECT 'operations',1,epoch,0,%s,'cpu',%s,%s,%s,'queued' FROM org_control
                RETURNING id""",(self.now,"Check a numeric example","print(42)",
                sha256(b"cpu:print(42)").hexdigest())).fetchone()[0]
            historical=db.execute("SELECT * FROM org_compute WHERE id=%s",(old,)).fetchone()
        servers.tick(self.service,self.runners)
        self.runners.submit.assert_called_once()
        args=self.runners.submit.call_args.args[2:]
        self.assertEqual(args[-1]["program"],fixture.PROGRAM)
        self.assertTrue(args[-1].get("peer"))
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_compute WHERE state='running'").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT * FROM org_compute WHERE id=%s",(old,)).fetchone(),historical)
        servers._execute(self.service,*args)
        self.assertEqual(len(self.log),2)
        self.swarm.org_api_request.assert_not_called()

    def manager_alert(self):
        with store.database(self.path,write=True) as db:
            manager=self.manager.call(db,self.now,action="overview")
            self.assertEqual(self.outside.call(db,self.now,action="overview")["grants"],[])
            self.assertEqual(manager,jobs.overview(db,"protocol",self.now))
            self.assertNotIn("synthetic",json.dumps(manager))
            self.assertNotIn(fixture.PROGRAM,json.dumps(manager))
            self.assertNotIn("alert",self.actor.call(db,self.now,action="status")["grants"][0])
            grant,=manager["grants"]
            return grant.get("alert")

    def test_signed_supervisor_pressure_notice_survives_reopen_without_a_wake(self):
        self.submit(managers=True)
        with store.database(self.path) as db:
            prior=db.execute("SELECT id,next_at FROM org_minds ORDER BY id").fetchall()
        self.metrics.update(load100=500,ram_available_mib=500,disk_free_mib=100)
        servers.refresh(self.service)
        self.now+=24
        self.assertIsNone(self.manager_alert())
        self.now+=1
        servers.refresh(self.service)
        self.path=self.swarm.db_path=reopen_workspace(self,self.path)
        expected=dict(issue="Low available memory, Sustained CPU load",since=fixture.NOW,checked=self.now)
        self.assertEqual(self.manager_alert(),expected)
        self.assertEqual(self.manager_alert(),expected)
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT id,next_at FROM org_minds ORDER BY id").fetchall(),prior)
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE kind='infrastructure'").fetchone())
        self.assertEqual(self.engine.connect.call_count,2)
        self.now+=90
        self.assertIsNone(self.manager_alert())
        self.metrics=fixture.HEALTH
        servers.refresh(self.service)
        self.assertIsNone(self.manager_alert())

    def test_pressure_hidden_after_revoke_and_when_sponsorship_resumes(self):
        self.submit(managers=True)
        self.metrics.update(load100=500)
        servers.refresh(self.service)
        self.now+=25
        self.assertEqual(self.manager_alert()["issue"],"Sustained CPU load")
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
        self.assertIsNone(self.manager_alert())
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=0")
            jobs.revoke(db,"coordinator",self.now,1,"alert-stop","End this test.")
            self.assertFalse(any(g.get("alert") for g in jobs.overview(db,"protocol",self.now)["grants"]))

    def test_unrelated_health_and_partial_metrics_do_not_create_pressure_notices(self):
        self.submit(managers=True)
        self.metrics.update(disk_free_mib=400)
        self.status="failed"
        servers.refresh(self.service)
        self.now+=25
        self.assertIsNone(self.manager_alert())
        self.status="active"
        self.metrics.update(ram_available_mib=600)
        servers.refresh(self.service)
        self.now+=25
        self.assertEqual(self.manager_alert()["issue"],"Low available memory")
        del self.metrics["ram_available_mib"]
        servers.refresh(self.service)
        self.assertIsNone(self.manager_alert())
