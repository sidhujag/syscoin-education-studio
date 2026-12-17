"""Hosted recovery through the normal worker, including a private single-commit build."""
from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_ci, cloud_engineering, cloud_snapshot, cloud_source
from studio import org_engineering as git, org_improve, org_store as store
from tests import test_pg_dispatch as dispatch
from tests.test_cloud_builder import TEST, REGRESSION
from tests.test_cloud_ci import SimulatedSandbox
from tests.test_cloud_provider import reply, response


class Maintenance(TestCase):
    def setUp(self):
        self.f=f=dispatch.SharedDispatch()
        self.addCleanup(f.doCleanups)
        f.transport=self.transport
        f.setUp()
        self.path=Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root=self.path/"repo"
        self.root.mkdir()
        self.pack=self.path/"deployment.pack"
        self.enterContext(patch.object(cloud_snapshot,"PACK",self.pack))
        self.git("init","-q","--template=")
        (self.root/"example.py").write_text("def double(n): return n+1\n")
        for item in cloud_ci.STUDIO_SCOPE:
            test=self.root/item
            test.parent.mkdir(exist_ok=True)
            test.write_text("import unittest\nclass Control(unittest.TestCase):\n    def test_fixture(self): pass\n")
        self.git("add",".")
        self.git("commit","-qm","fixture")
        self.base=git._head(self.root)
        self.enterContext(patch.dict(os.environ,VERCEL_ENV="production",VERCEL_PROJECT_ID="fake",
            VERCEL_DEPLOYMENT_ID="dpl_test", CLOUD_REPOSITORIES="",VERCEL_GIT_COMMIT_SHA=self.base))
        cloud_snapshot.build(self.root,self.base,self.pack)
        f.config=replace(f.config,deployment="dpl_test",model="gpt-6.3-astra")
        f.owner=f.cold()
        f.worker=f.cold()
        f.worker.heartbeat()
        self.ideate=True
        self.offers=[]
        self.requests=[]
        self.sandbox=SimulatedSandbox()
        self.enterContext(patch.object(cloud_ci,"_sdk",return_value=self.sandbox))
        for op in ("studio.cloud_source._prepare",):
            guard=self.enterContext(patch(op,side_effect=AssertionError("No remote checkout or submission")))
            self.addCleanup(guard.assert_not_called)
        maintenance=f.owner.settings()["maintenance"]
        self.assertTrue(maintenance["ready"])
        self.approval=dict(enabled=True,revision=maintenance["revision"],approved=True,base=self.base,
              registration=maintenance["registration"],model=f.config.model,key_revision=1)

    def git(self,*args):
        return git._git(self.root,"-c","user.name=Fixture","-c","user.email=test@example.invalid",*args)

    def transport(self,*args,**kwargs):
        conn=dispatch.SharedDispatch.transport(self.f,*args,**kwargs)
        default=conn.request.side_effect
        def send(method,path,*,body,headers):
            packet=json.loads(body)
            context=json.loads(dispatch.turn_input(packet))
            spec=packet["text"]["format"]
            if spec["name"]=="engineering_issue":
                self.requests.append(context)
                proposal=dict(changes=[dict(path="example.py",before="n+1",content="n*2"),
                    dict(path=TEST,before="",content=REGRESSION)],tests=[TEST],title="Fix double",
                    summary="Double the input.",drafts=[],read=[],search=[])
                conn.getresponse.return_value=reply(response(proposal))
                return
            default(method,path,body=body,headers=headers)
            doc=json.loads(conn.getresponse.return_value.getvalue())
            part=doc["output"][-1]["content"][0]
            result=json.loads(part["text"])
            fields=spec["schema"]["properties"]
            if "management" not in fields:
                result.pop("management")
                result.pop("team_lesson")
            if "improve_studio" in fields:
                self.offers.append(context["studio_improvement"])
                ident=self.offers[-1]["opportunities"][0]["id"]
                result["improve_studio"]=(dict(issue=ident,design="Correct the scaling operation on the sample.",
                    criteria="For input two the next output must be four.") if self.ideate
                    else dict(issue="",design="",criteria=""))
            if "assessments" in fields:
                result["assessments"]=[]
            part["text"]=json.dumps(result)
            conn.getresponse.return_value=reply(doc)
        conn.request.side_effect=send
        return conn

    def rows(self,sql):
        return self.f.rows(self.f.cold(),sql)

    def start(self):
        self.assertTrue(self.f.action("maintenance",**self.approval)["enabled"])
        self.f.start(100)
        self.assertTrue(self.f.tick(self.f.cold()))
        self.assertEqual(self.offers,[])

    def signal(self,kind="delivery_failed",count=3):
        with store.database(self.f.cold().swarm.db_path,write=True) as db:
            for _ in range(count):
                org_improve.voice_outcome(db,self.f.now+2,kind)

    def test_zero_owner_messages_repeated_incident_through_review_after_restarts(self):
        self.start()
        self.signal(count=2)
        with store.database(self.f.cold().swarm.db_path,write=True) as db:
            self.assertFalse(org_improve.due(db,self.f.now+5))
        self.signal(count=1)
        self.assertTrue(self.f.tick(self.f.cold(),after=22))
        self.assertEqual(self.offers[0]["opportunities"][0]["signal"],"voice:delivery_failed")
        self.assertEqual(self.rows("SELECT status,submit_pr FROM org_coding"),[("queued",0)])
        self.assertEqual(self.rows("SELECT count(*) FROM org_events WHERE member_id='owner' AND kind='message'"),[(0,)])
        self.assertTrue(self.f.tick(self.f.cold(),after=44))
        self.assertEqual(self.rows("SELECT status,calls,sandbox_starts FROM org_coding j "
                                   "JOIN org_cloud_jobs h ON h.job_id=j.id"),[("ready",1,5)])
        self.assertEqual(self.sandbox.commands,["reproduction","build","repeat","focused","full"])
        self.assertEqual(len(self.sandbox.destroyed),5)
        item,=cloud_engineering.read(self.f.cold(),{"job":"1"})["jobs"]
        self.assertIn("six core",item["scope"])
        self.assertTrue(item["reviewable"])
        self.assertIn("n*2",item["patch"])
        self.assertNotIn("delivery_failed",str(self.requests))
        self.assertNotIn("Check the scale in the diagram",str(self.requests))
        self.assertEqual(git._head(self.root),self.base)
        self.f.stop()
        self.assertFalse(self.f.tick(self.f.cold(),after=100))

    def test_one_owner_request_reaches_engineering_without_a_form(self):
        self.start()
        f=self.f
        f.action("message",version=f.owner.settings()["version"],member_id="coordinator",request_id="owner-intent",
                 body="The sample on the page is rounding incorrectly. Can you improve the result?")
        self.assertTrue(f.tick(f.cold(),after=25))
        self.assertEqual(len(self.offers),1)
        self.assertTrue(self.offers[0]["opportunities"][0]["id"].startswith("input-"))
        self.assertEqual(self.rows("SELECT count(*) FROM org_coding"),[(1,)])
        self.assertTrue(f.tick(f.cold(),after=50))
        self.assertNotIn("rounding incorrectly",str(self.requests))
        self.assertEqual(self.rows("SELECT status FROM org_coding"),[("ready",)])

    def test_private_action_uses_same_grant_as_text_and_no_call_material_enters_the_patch(self):
        from studio import cloud_voice
        self.start()
        f=self.f
        ticket="private-action-offline-test"
        cloud_voice.reserve(f.owner,"coordinator",ticket)
        cloud_voice.mark_live(f.owner,ticket,"ls_test")
        def tool(name,**fields):
            cloud_voice.process(f.owner,ticket,{"tools":[dict(name=name,call_id="id_"+name,arguments=json.dumps(fields))]})
        tool("remember_next",thought="Remember the issue with rounding.",feeling="neutral")
        self.assertTrue(f.tick(f.cold(),after=12))
        self.assertFalse(self.offers)
        tool("studio_work",request="Please change Studio to correct rounding in the sample page.")
        cloud_voice.end(f.owner,ticket)
        self.assertTrue(f.tick(f.cold(),after=25))
        self.assertEqual(len(self.offers),1)
        self.assertTrue(self.offers[0]["opportunities"][0]["id"].startswith("input-call-"))
        self.assertEqual(self.rows("SELECT count(*) FROM org_coding"),[(1,)])
        self.assertTrue(f.tick(f.cold(),after=50))
        self.assertNotIn("rounding",str(self.requests))
        self.assertEqual(self.rows("SELECT status FROM org_coding"),[("ready",)])

    def test_declining_weak_signal_does_not_spend_again_or_create_a_job(self):
        self.start()
        self.ideate=False
        self.signal()
        self.assertTrue(self.f.tick(self.f.cold(),after=23))
        self.assertTrue(self.offers)
        with store.database(self.f.cold().swarm.db_path,write=True) as db:
            self.assertFalse(org_improve.due(db,self.f.now+30))
        self.assertEqual(self.rows("SELECT count(*) FROM org_coding"),[(0,)])

    def test_snapshot_is_a_plain_git_pack_and_rejects_corruption(self):
        self.start()
        repo=cloud_snapshot.available(self.f.config.deployment)
        with self.f.pool.connection() as pg:
            packed,=pg.execute("SELECT objects FROM studio_source").fetchone()
            self.assertEqual(self.pack.read_bytes()[40:],bytes(packed))
            pg.execute("UPDATE studio_source SET objects=substring(objects for 60)")
        with self.assertRaises(git.Refused):
            with cloud_source.checkout(repo,unpack=self.f.cold().swarm.org_deployment_source):
                self.fail("Unexpected checkout")

    def test_first_studio_assignment_points_to_the_owner_permission(self):
        state=cloud_engineering.read(self.f.cold())
        self.assertFalse(state["ready"])
        self.assertIn("Studio improvements",state["reason"])
        self.assertIn("CLOUD_REPOSITORIES",state["reason"])

    def test_key_change_does_not_transfer_maintenance_authorization(self):
        self.start()
        self.f.stop()
        self.f.action("save-key",revision=1,value=None)
        info=self.f.cold().settings()["maintenance"]
        self.assertFalse(info["enabled"])
        self.assertFalse(info["requested"])
        self.assertGreater(info["revision"],1)

    def test_old_deployment_still_has_review_history_and_does_not_hold_new_work(self):
        self.start()
        self.signal()
        self.assertTrue(self.f.tick(self.f.cold(),after=22))
        self.assertTrue(self.f.tick(self.f.cold(),after=44))
        first=cloud_engineering.read(self.f.cold(),{"job":"1"})["jobs"][0]
        self.f.stop()
        os.environ["VERCEL_DEPLOYMENT_ID"]="dpl_later"
        self.f.config=replace(self.f.config,deployment="dpl_later")
        self.f.owner=self.f.cold()
        self.f.worker=self.f.cold()
        self.f.worker.heartbeat()
        new=self.f.owner.settings()["maintenance"]
        self.f.action("maintenance",**dict(self.approval,revision=new["revision"],registration=new["registration"]))
        self.f.start(100)
        later=self.f.cold()
        with store.database(later.swarm.db_path,write=True) as db:
            for _ in range(3):
                org_improve.voice_outcome(db,self.f.now+65,"delivery_failed")
            self.assertIn("voice:delivery_failed",[o["signal"] for o in org_improve.snapshot(db,self.f.now+70)["opportunities"]])
        old=cloud_engineering.read(later,{"job":"1"})["jobs"][0]
        self.assertTrue(old["historical"] and old["dismissible"])
        self.assertFalse(old["reviewable"] or old["reassignable"])
        self.assertEqual((first["patch"],first["head"]),(old["patch"],old["head"]))
        self.assertFalse(old["receipt"]["current"])
        self.assertTrue(self.f.tick(later,after=75))
        self.assertEqual(self.rows("SELECT status FROM org_coding ORDER BY id"),[("ready",),("queued",)])
        self.assertEqual(self.rows("SELECT count(DISTINCT base),count(DISTINCT registration) FROM org_coding"),
                         [(1,2)])
        with patch("studio.organization.time.time",return_value=self.f.now+80):
            action=dict(action="close_improvement",revision=old["revision"],case_id=old["case_id"],
                        head=old["head"],job_id=old["id"],approved=True,version=later.settings()["version"],
                        request_id="archive-old-work")
            self.assertEqual(self.f.action("assignment",**action),self.f.action("assignment",**action))
        old=cloud_engineering.read(later,{"job":"1"})["jobs"][0]
        self.assertTrue(old["closed"])
        self.assertFalse(old["dismissible"])

    def test_deployment_revocation_and_stale_enable_are_distinct(self):
        self.start()
        grant=self.f.owner.settings()["maintenance"]
        self.f.action("maintenance",enabled=False,revision=grant["revision"])
        self.assertFalse(self.f.owner.settings()["maintenance"]["enabled"])
        with self.assertRaises(store.Conflict):
            self.f.action("maintenance",**self.approval)
        self.signal()
        with store.database(self.f.cold().swarm.db_path,write=True) as db:
            self.assertFalse(org_improve.due(db,self.f.now+5))
