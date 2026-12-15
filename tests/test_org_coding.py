"""Integrated assignments with real disposable Git, deterministic provider, local review and PR receipts."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import codex_runner, organization, org_store as store, org_coding as jobs
from studio import org_runtime, org_engineering as eng, org_ci, org_pull
from studio.swarm import Swarm

REPO = "example/rounding"
ISSUE = "The double function adds one instead of multiplying."
TEST = """import unittest
from example import double

class Regression(unittest.TestCase):
    def test_value(self):
        self.assertEqual(double(3), 6)
"""
NAME = "tests/test_double.py"


class Assignments(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.source = self.root/"source"
        self.source.mkdir()
        self.git("init","--quiet","--template=")
        self.git("remote","add","origin","https://github.com/"+REPO+".git")
        (self.source/"example.py").write_text("def double(n): return n+1\n")
        self.git("add","example.py")
        self.git("commit","-qm","Original")
        self.path = self.root/"studio.sqlite"
        self.clock = 1800000000
        self.restart()
        self.send("start",budget=60)
        self.registration = jobs.register(self.path,self.source,REPO,allow_pr=True)
        self.request = dict(action="code_issue",repo=REPO,description=ISSUE,approved=True,
                            submit_pr=False,base=self.registration["base"],
                            registration=self.board()["repositories"][0]["registration"])
        self.calls, self.runs = [],[]
        self.before = self.during = lambda:None
        self.broken = False
        self.enterContext(patch.object(codex_runner,"request",side_effect=self.model))
        self.enterContext(patch.object(org_ci,"_launch",side_effect=self.isolated))
        self.submit = self.enterContext(patch.object(org_pull,"submit",side_effect=self.fake_pr))

    def git(self,*args):
        return eng._git(self.source,"-c","user.name=Owner","-c","user.email=fixture@example.invalid",*args)

    def restart(self):
        self.swarm = Swarm(self.path, "sources")
        self.swarm.model_provider = "codex"
        store.init(self.path,self.clock)

    def board(self):
        return organization.read(self.swarm,"studio",now=self.clock)["cases"]

    def card(self):
        return self.board()["cases"][0]

    def send(self,action,request_id=None,**kw):
        self.clock+=1
        with store.database(self.path) as db:
            version = store.settings(db)["version"]
        return organization.act(self.swarm,dict(action=action,request_id=request_id or "id"+str(self.clock),
                                version=version,**kw),now=self.clock)

    def tick(self):
        self.clock+=6
        self.assertTrue(org_runtime.process_one(self.swarm,clock=lambda:self.clock))

    def model(self,name,model,context,schema,instructions,**options):
        self.assertEqual(name,"engineering_issue")
        self.assertEqual(model,"gpt-6.3-astra")
        self.assertTrue(any(r["path"]=="example.py" for r in context["files"]))
        self.before()
        options["before_send"]()
        self.calls.append(context)
        self.during()
        result = dict(changes=[dict(path="example.py",before="n+1",content="n*2"),
                     dict(path=NAME,before="",content=TEST)],tests=[NAME],
                     title="Correct double",summary="Double the input and add a regression.",drafts=[],
                     read=[],search=[])
        return result,(17,11)

    def isolated(self,folder,job,tests,extra,guard):
        guard()
        self.assertEqual(tests,[NAME])
        self.runs.append(job)
        self.assertEqual((folder/"src"/NAME).read_text(),TEST)
        self.assertIn("n+1" if job=="reproduction" else "n*2",(folder/"src/example.py").read_text())
        fail = self.broken and job=="full"
        return int(job=="reproduction" or fail),b"temporary failing test" if fail else b"verified",b"id"

    def fake_pr(self,work,**kw):
        kw["guard"]()
        self.assertEqual(eng._head(work),kw["head"])
        self.assertEqual(kw["repo"],REPO)
        return dict(number=17,url="https://github.com/"+REPO+"/pull/17",head=kw["head"])

    def identity(self):
        item = self.card()
        return dict(case_id=item["id"],revision=item["revision"],job_id=item["coding"]["id"])

    def review(self,decision,note=""):
        item = self.card()["coding"]
        return self.send("review_code",**self.identity(),decision=decision,note=note,head=item["head"],approved=True)

    def assert_outcome(self,status):
        self.restart()
        case = self.card()
        self.assertEqual(case["next_action"],case["coding"]["detail"])
        with store.database(self.path) as db:
            rows = db.execute("""SELECT title,body FROM org_events WHERE peer_id=?
                              AND unread AND kind='case'""",(case["lead_id"],)).fetchall()
        self.assertEqual(len(rows),1)
        self.assertTrue(rows[0]["title"].endswith(status))
        self.assertIn(case["coding"]["head"],rows[0]["body"])

    def test_issue_only_local_work_and_owner_approval_while_stopped(self):
        receipt = self.send(**self.request,request_id="abc")
        self.assertEqual(receipt,self.send(**self.request,request_id="abc"))
        (self.source/"example.py").write_text("untouched")
        self.tick()
        self.restart()
        case = self.card()
        coding = case["coding"]
        self.assertEqual(coding["description"],ISSUE)
        self.assertEqual(coding["status"],"ready",coding)
        self.assertEqual(coding["calls"],1)
        self.assertEqual(self.runs,list(eng._LOCAL))
        self.assertEqual(case["engineering"]["patch_review"],"pending")
        self.assertTrue((Path(coding["artifacts"])/"full.log").is_file())
        self.assertEqual((self.source/"example.py").read_text(),"untouched")
        self.send("stop")
        self.review("accept")
        self.assert_outcome("accepted")
        self.assertEqual(self.card()["status"],"answered")
        self.assertEqual(self.card()["coding"]["status"],"accepted")
        self.assertEqual(self.card()["engineering"]["patch_review"],"approved")
        self.assertFalse(self.card()["threads"])
        self.submit.assert_not_called()

    def test_owner_revision_keeps_issue_and_review_note(self):
        self.send(**self.request)
        self.tick()
        self.review("revise","Cover the upper boundary too.")
        self.assert_outcome("revision_requested")
        self.assertEqual(self.card()["engineering"]["patch_review"],"changes_requested")
        item = self.card()
        self.send(**{**self.request,"description":""},case_id=item["id"],revision=item["revision"],
                  previous_job_id=item["coding"]["id"])
        self.tick()
        text = self.calls[-1]["issue"]["description"]
        previous = self.calls[-1]["issue"]["previous"]
        self.assertEqual(previous["head"],item["coding"]["head"])
        self.assertEqual(previous["patch"],item["coding"]["patch"])
        self.assertEqual(previous["review_note"],"Cover the upper boundary too.")
        self.assertIn(ISSUE,text)
        self.assertIn("Cover the upper boundary",text)
        self.assertEqual(self.card()["engineering"]["patch_review"],"pending")

    def test_revision_needing_clarification_preserves_reviewed_materials(self):
        self.send(**self.request)
        self.tick()
        self.review("revise","Update the wording.")
        old = self.card()["coding"]
        self.send(**{**self.request,"description":""},case_id=1,revision=old["revision"],
                  previous_job_id=old["id"])
        def missing(*args,**kw):
            kw["before_send"]()
            return dict(changes=[],tests=[],summary="Please provide the new wording.",title="",
                        drafts=[],read=[],search=[]),(5,3)
        with patch.object(codex_runner,"request",side_effect=missing):
            self.tick()
        self.restart()
        job = self.card()["coding"]
        self.assertEqual(job["status"],"failed")
        self.assertEqual(job["previous"]["patch"],old["patch"])
        self.assertIn("provide the new wording",job["summary"])
        with store.database(self.path) as db:
            self.assertNotIn("previous",jobs.view(db,1))
            self.assertNotIn("provide the new wording",str(jobs.view(db,1)))

    def test_rescheduling_preserves_checks_and_reassignment_invalidates(self):
        self.send(**self.request)
        self.tick()
        self.send("case_update",operation="plan",case_id=1,revision=1,due_at=self.clock+300)
        self.assertTrue(self.card()["engineering"]["current"])
        self.assertTrue(self.card()["coding"]["current"])
        self.send("case_update",operation="plan",case_id=1,revision=2,lead_id="rpc")
        self.assertFalse(self.card()["coding"]["current"])
        self.assertFalse(self.card()["engineering"]["current"])
        with self.assertRaises(store.Conflict):
            self.review("accept")

    def test_concurrent_owner_tabs_only_queue_one_intent(self):
        def client(index):
            try:
                return self.send(**self.request,request_id=str(index))
            except store.Conflict:
                return None
        with ThreadPoolExecutor(4) as workers:
            results = list(workers.map(client,range(4)))
        self.assertEqual(sum(map(bool,results)),1)
        self.assertEqual(len(self.board()["cases"]),1)

    def test_unknown_delivery_cannot_be_laundered_by_cancel(self):
        self.submit.side_effect = TimeoutError
        self.send(**{**self.request,"submit_pr":True})
        self.tick()
        self.assertEqual(self.card()["coding"]["status"],"uncertain")
        self.send("retry_pr",**self.identity(),head=self.card()["coding"]["head"],approved=True)
        self.send("cancel_coding",**self.identity())
        self.assertEqual(self.card()["coding"]["status"],"uncertain")
        with self.assertRaises(store.Conflict):
            self.send(**self.request,case_id=1,revision=1,previous_job_id=1)
        self.submit.side_effect = self.fake_pr
        self.send("retry_pr",**self.identity(),head=self.card()["coding"]["head"],approved=True)
        self.tick()
        self.assertEqual(self.card()["coding"]["status"],"opened")
        self.assertEqual(self.card()["engineering"]["draft_pr"],"open")
        body = self.submit.call_args.kwargs["body"]
        self.assertTrue(body.startswith("## Local verification"))
        self.assertIn(self.card()["coding"]["head"],body)
        self.assertIn("## Engineering proposal before testing",body)
        self.assertEqual(len(self.calls),1)
        self.send("case_update",operation="wait",note="Wait for review",case_id=1,revision=1)
        with self.assertRaises(store.Conflict):
            self.send(**self.request,case_id=1,revision=2,previous_job_id=1)

    def test_repair_then_stop_on_red_suite(self):
        self.broken = True
        self.send(**{**self.request,"submit_pr":True})
        self.tick()
        self.assertEqual(self.card()["coding"]["status"],"failed")
        self.assertEqual(self.card()["engineering"]["full"],"failed")
        self.assertEqual(len(self.calls),2)
        self.assertIn("temporary failing test",self.calls[1]["feedback"])
        self.submit.assert_not_called()

    def test_late_cancellation_keeps_usage_and_suppresses_all_writes(self):
        self.send(**self.request)
        self.during = lambda:self.send("cancel_coding",**self.identity())
        self.tick()
        self.assertEqual(self.card()["coding"]["status"],"cancelled")
        self.assertEqual(self.runs,[])
        with store.database(self.path) as db:
            self.assertEqual(org_runtime.allowance(db,self.clock)["input_tokens"],17)
        self.assertIsNone(self.card()["engineering"])

    def test_moved_source_stops_dispatch(self):
        self.send(**self.request)
        self.before = lambda:self.git("commit","-qm","changed","--allow-empty")
        self.tick()
        self.assertEqual(self.calls,[])
        self.assertEqual(self.card()["coding"]["status"],"failed")

    def test_enable_submission_keeps_local_receipt_and_needs_owner_approval(self):
        jobs.register(self.path,self.source,REPO)
        reg = self.board()["repositories"][0]["registration"]
        self.send(**{**self.request,"registration":reg})
        self.tick()
        original = self.card()["coding"]
        self.assertEqual(original["status"],"ready")
        jobs.register(self.path,self.source,REPO,allow_pr=True)
        self.restart()
        self.assertEqual(self.board()["repositories"][0]["registration"],reg)
        self.assertTrue(self.card()["coding"]["current"])
        with self.assertRaises(store.Conflict):
            self.send("retry_pr",**self.identity(),head=original["head"],approved=False)
        with self.assertRaises(store.Conflict):
            self.send("retry_pr",**self.identity(),head="a"*40,approved=True)
        self.submit.assert_not_called()
        self.send("retry_pr",**self.identity(),head=original["head"],approved=True)
        self.tick()
        self.assertEqual(self.card()["coding"]["status"],"opened")
        self.assertEqual(self.submit.call_args.kwargs["head"],original["head"])
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.runs,list(eng._LOCAL))

    def test_enabling_cannot_restore_revoked_or_retargeted_registration(self):
        jobs.register(self.path,self.source,REPO)
        reg = self.board()["repositories"][0]["registration"]
        self.send(**{**self.request,"registration":reg})
        self.tick()
        jobs.register(self.path,self.source,REPO,target="other",allow_pr=True)
        self.assertFalse(self.card()["coding"]["current"])
        jobs.register(self.path,self.source,REPO)
        jobs.register(self.path,self.source,REPO,allow_pr=True)
        self.assertNotEqual(self.board()["repositories"][0]["registration"],reg)
        self.assertFalse(self.card()["coding"]["current"])
        self.submit.assert_not_called()

    def test_declining_or_unpinning_permission_queues_nothing(self):
        for bad in (dict(approved=False),dict(registration="old",submit_pr=True),dict(base="a"*40)):
            with self.assertRaises(ValueError):
                self.send(**{**self.request,**bad})
        self.assertEqual(self.board()["cases"],[])
