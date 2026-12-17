"""Run the scheduler with cold hosted objects and temporary SQLite only."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud_daemon, cloud_engineering, cloud_source, org_builder, org_coding, org_runtime, org_store
from tests.hosted_fixture import hosted, authorize

REPO = "example/demo"
A, B = "a"*40, "b"*40
SOURCES = Path(__file__).resolve().parents[1] / "sources"


class PinRestart(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"CLOUD_REPOSITORIES":REPO+"@"+A},clear=True))
        for target in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen","studio.cloud_source.checkout"):
            guard=self.enterContext(patch(target,side_effect=AssertionError(target)))
            self.addCleanup(guard.assert_not_called)
        self.path=Path(self.enterContext(TemporaryDirectory()))/"studio.sqlite"
        now=int(time.time())
        org_store.init(self.path,now)
        self.swarm=hosted(self.path,SOURCES)
        self.sent=[]
        self.request=authorize(self.swarm,now,self.provider)
        repo,=cloud_source.configure(self.swarm)
        self.registration=repo["registration"]
        with org_store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
            data=dict(action="code_issue",repo=REPO,base=A,approved=True,submit_pr=False,
                      registration=self.registration,description="Check the old pin.",request_id="synthetic",
                      model=self.swarm.org_api_model,confirm_source=True,confirm_sandbox=True)
            org_coding.act(db,org_store.settings(db),data,"api",now,hosted_model=self.swarm.org_api_model)
            org_store.event(db,now,"owner","message","Independent question","Review the welcome text.",
                            peer="marketing",notify=True)

    def provider(self,name,model,context,schema,instructions,*,before_send,**kwargs):
        self.assertEqual(name,"organization_turn")
        before_send()
        self.sent.append(context["you"]["id"])
        return dict(title="Checked example",report="The welcome text is clear.",signal="progress",
                    focus="Check the guide.",outlook="",memory="",revisit_minutes=60,messages=[],read="",reference="",
                    deliverable=dict(kind="",title="",body="",code="",fixture="",revision_of=0),
                    project=dict(action="",id=0,title="",body="",status="",lead_id=""),
                    team_lesson="",management=dict(action="",member_id="",rank="",role="",region="",reason="")),(23,14)

    def restart(self):
        swarm=hosted(self.path,SOURCES)
        swarm.org_api_request=self.request
        swarm.org_api_model=self.swarm.org_api_model
        swarm.org_shutdown=Event()
        swarm.org_cloud_engineering=True
        start=time.monotonic()
        count=0

        def heartbeat():
            nonlocal count
            count+=1
            with org_store.database(self.path) as db:
                if db.execute("SELECT 1 FROM org_turns WHERE member_id='marketing' AND status='completed'").fetchone():
                    swarm.org_shutdown.set()
            if time.monotonic()-start>5:
                swarm.org_shutdown.set()

        service=SimpleNamespace(swarm=swarm,config=SimpleNamespace(workers=1),heartbeat=heartbeat)
        cloud_daemon._schedule(service,.02,.01)
        self.assertGreater(count,0)

    def test_repin_then_restart_preserves_historical_assignment_and_dispatches_unrelated_dm(self):
        os.environ["CLOUD_REPOSITORIES"]=REPO+"@"+B
        self.restart()
        self.restart()
        self.assertEqual(self.sent,["marketing"])
        with org_store.database(self.path) as db:
            self.assertTrue(db.execute("SELECT 1 FROM org_turns WHERE status='completed' AND member_id='marketing'").fetchone())
            old,=cloud_engineering._rows(db)
            self.assertEqual((old["status"],old["base"],old["registration"],old["calls"]),
                             ("stale",A,self.registration,0))
            repos=cloud_engineering._repositories(db)
            self.assertEqual(repos[0]["base"],B)
            item=cloud_engineering._job(db,old,repos,detail=True)
            self.assertTrue(item["historical"])
            self.assertFalse(item["current"] or item["reviewable"] or item["reassignable"])
            self.assertNotIn("description",item)
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE title='Engineering job #1 needs review'").fetchone()[0],1)
        # Restoring the original pin makes it inspectable. Never restart it automatically.
        os.environ["CLOUD_REPOSITORIES"]=REPO+"@"+A
        self.restart()
        with org_store.database(self.path) as db:
            old,=cloud_engineering._rows(db)
            item=cloud_engineering._job(db,old,cloud_engineering._repositories(db),detail=True)
            self.assertEqual((item["status"],item["base"],item["description"]),("stale",A,"Check the old pin."))
            self.assertTrue(item["reassignable"])
            self.assertFalse(item["current"] or item["reviewable"])

    def test_repin_releases_only_the_unspent_reservation(self):
        now = int(time.time())
        with org_store.database(self.path,write=True) as db:
            actor = db.execute("SELECT engineer_id FROM org_coding").fetchone()[0]
            key, _, _ = org_runtime._reserve(db, org_store.settings(db), actor, now,
                                            slot=0, model=self.swarm.org_api_model)
            db.execute("UPDATE org_coding SET status='working',turn_id=?,deadline=?,lease='old'",(key,now+300))
        os.environ["CLOUD_REPOSITORIES"] = REPO+"@"+B
        cloud_source.configure(self.swarm)
        with org_store.database(self.path) as db:
            self.assertEqual(tuple(db.execute("SELECT status,charged,finished_at IS NOT NULL FROM org_turns "
                                              "WHERE id=?", (key,)).fetchone()), ("interrupted",0,1))
        org_runtime.process_one(self.swarm,clock=lambda:now+1)
        self.assertEqual(self.sent, ["marketing"])

    def test_mid_attempt_keeps_billable_turn_and_prevents_stale_commit(self):
        from studio import cloud_background
        now=int(time.time())
        with org_store.database(self.path,write=True) as db:
            key=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,charged,sent_at)
                SELECT engineer_id,epoch,?,?,'test-hosted','working',1,? FROM org_coding""",(now,now+300,now)).lastrowid
            db.execute("UPDATE org_coding SET status='working',turn_id=?,deadline=?,lease='old'",(key,now+300))
            cloud_background.enable(db,1)
            db.execute("""INSERT INTO org_response_steps(turn,job,attempt,ordinal,digest,spec,route_revision,
                deadline,due,status,remote) VALUES(?,1,1,1,'digest','{}',1,?,?,'poll','resp_old')""",(key,now+300,now))
        os.environ["CLOUD_REPOSITORIES"]=REPO+"@"+B
        cloud_source.configure(self.swarm)
        old=org_builder.Assignment(self.swarm,time.time,1,"old")
        with self.assertRaises(org_runtime.Interrupted):
            old.guard()
        # A late paid answer remains accountable, but cannot be used after revocation.
        with org_store.database(self.path,write=True) as db:
            step,=db.execute("SELECT * FROM org_response_steps")
            self.assertEqual(step["remote"],"resp_old")
            self.assertFalse(cloud_background._live(db,step,now))
            cloud_background._close(db,step,now,answer={"summary":"obsolete"},usage=(13,7))
            self.assertEqual(tuple(db.execute("SELECT status,input_tokens,output_tokens,charged FROM org_turns").fetchone()),
                             ("interrupted",13,7,1))
            self.assertIsNone(db.execute("SELECT result FROM org_response_steps").fetchone()[0])
            self.assertEqual(tuple(db.execute("SELECT status,patch,head FROM org_coding").fetchone()),("stale","",""))

    def boot(self,swarm,wait=None):
        swarm.org_shutdown=Event()
        service=SimpleNamespace(swarm=swarm,config=SimpleNamespace(workers=1),heartbeat=Mock())
        with patch.object(cloud_daemon,"_wait",side_effect=wait or (lambda stop,*a:stop.set())), \
                patch.object(org_runtime,"_ready",return_value=False),patch.object(org_runtime,"process_one") as turn:
            cloud_daemon._schedule(service,5,30)
        service.heartbeat.assert_called_once()
        turn.assert_not_called()

    def pin(self):
        with org_store.database(self.path) as db:
            return (db.execute("SELECT base FROM org_repositories").fetchone()[0],
                    db.execute("SELECT status FROM org_coding").fetchone()[0],
                    db.execute("SELECT count(*) FROM org_events WHERE title LIKE 'Engineering job #% needs review'").fetchone()[0])

    def deployment(self,name):
        from studio import org_capacity
        with org_store.database(self.path,write=True) as db:
            org_capacity.start(db,1,int(time.time()),deployment=name,ceiling=1)

    def test_wrong_worker_cannot_replace_or_remove_active_approval(self):
        self.deployment("current")
        self.swarm.org_deployment="older"
        for source in (REPO+"@"+B,""):
            os.environ["CLOUD_REPOSITORIES"]=source
            self.boot(self.swarm)
            self.assertIsNone(cloud_source.configure(self.swarm))
            self.assertEqual(self.pin(),(A,"queued",0))

    def test_worker_heartbeats_before_start_then_syncs_on_next_cycle_once(self):
        from studio import organization
        self.deployment("older")
        self.swarm.org_deployment="next"
        os.environ["CLOUD_REPOSITORIES"]=REPO+"@"+B
        seen=[]
        def advance(stop,*args):
            seen.append(self.pin()[0])
            if len(seen)==1:
                for action in ("stop","start"):
                    with org_store.database(self.path) as db:
                        version=org_store.settings(db)["version"]
                    organization.act(self.swarm,dict(action=action,request_id=action,version=version,budget=96))
            elif len(seen)==3:
                stop.set()
        with patch.object(cloud_source,"configure",wraps=cloud_source.configure) as sync:
            self.boot(self.swarm,advance)
        self.assertEqual(seen,[A,B,B])
        self.assertEqual(sync.call_count,2)

    def test_writer_rechecks_authorization_after_reading_the_epoch(self):
        self.swarm.org_deployment="older"
        self.deployment("older")
        os.environ["CLOUD_REPOSITORIES"]=REPO+"@"+B
        original=cloud_source.configure
        def change(*args,**kwargs):
            self.deployment("current")
            return original(*args,**kwargs)
        with patch.object(cloud_source,"configure",side_effect=change) as sync:
            self.boot(self.swarm)
        sync.assert_called_once()
        self.assertEqual(self.pin(),(A,"queued",0))

    def test_empty_first_boot_can_register_without_starting_paid_work(self):
        path=self.path.with_name("new.sqlite")
        org_store.init(path)
        self.boot(SimpleNamespace(db_path=path,org_deployment="first"))
        with org_store.database(path) as db:
            self.assertFalse(org_store.settings(db)["enabled"])
            self.assertEqual(db.execute("SELECT base FROM org_repositories").fetchone()[0],A)
