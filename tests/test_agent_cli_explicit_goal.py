"""An explicitly empty CLI target is not a request to advance other local work."""
from contextlib import nullcontext, redirect_stderr, redirect_stdout
import io
import json
import os
import subprocess
import sys
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_cli, agent_cloud
from studio.agent import Agent
from tests.test_agent_cli_person import PersonChecks

class ExplicitGoal:
    setUp = PersonChecks.setUp
    location = PersonChecks.location

    def command(self, *args, code=0):
        out, err = io.StringIO(), io.StringIO()
        backend = ["--db", str(self.location("worker"))] if self.fleet is None else ["--cloud", "worker"]
        deployment = nullcontext() if self.fleet is None else patch.object(
            agent_cloud, "deployment", side_effect=lambda: nullcontext(self.fleet))
        with deployment, redirect_stdout(out), redirect_stderr(err):
            result = agent_cli.main(Agent, [*backend, *args])
        parsed = json.loads((out if result == 0 else err).getvalue())
        self.assertEqual(result, code, parsed)
        self.assertEqual((err if code == 0 else out).getvalue(), "")
        return parsed

    def test_explicit_empty_goal_does_not_pick_other_queued_work(self):
        worker = Agent.create(self.location("worker"), "Reader")
        first = self.command("goal","Which step failed?","--text","Compile passed. Linking failed.","--local-only")["goal"]
        second = self.command("goal","Which check passed?","--text","Compile passed. Linking failed.","--local-only")["goal"]
        before = worker.inspect()
        for decision in ([], ["--decide"]):
            with self.subTest(decision=bool(decision)):
                result = self.command("run","--goal","","--route","local:extractive",*decision,code=2)
                self.assertEqual(result["state"],"error")
                self.assertEqual(result["reason"],"Choose a goal ID, or omit --goal to use the oldest ready goal.")
                self.assertEqual(worker.inspect(),before)
        invalid = self.command("run","--goal",first,"--steps","0","--route","local:extractive",code=2)
        self.assertEqual(invalid["state"],"error")
        self.assertEqual(worker.inspect(),before)
        # Omitted selector intentionally advances the oldest ready goal.
        result = self.command("run","--route","local:extractive")
        self.assertEqual(result["state"],"completed")
        states={g["id"]:g["state"] for g in worker.inspect()["goals"]}
        self.assertEqual(states,{first:"completed",second:"ready"})
        # An explicit valid goal advances only the requested goal.
        result=self.command("run","--goal",second,"--route","local:extractive")
        self.assertEqual(result["state"],"completed")
        self.assertEqual({g["state"] for g in worker.inspect()["goals"]},{"completed"})

    def test_sdk_default_empty_goal_and_cli_named_target_stay_compatible(self):
        worker=Agent.create(self.location("worker"),"Reader")
        first=worker.goal("Which step failed?",text="Compile passed. Linking failed.",local_only=True)
        second=worker.goal("Which check passed?",text="Compile passed. Linking failed.",local_only=True)
        self.assertEqual(self.command("run","--goal",second,"--route","local:extractive")["state"],"completed")
        states={g["id"]:g["state"] for g in worker.inspect()["goals"]}
        self.assertEqual(states,{first:"ready",second:"completed"})
        self.assertEqual(worker.run(goal="",route="local:extractive")["state"],"completed")

class SQLiteExplicitGoal(ExplicitGoal,TestCase):
    postgres=False

    def test_native_cli_empty_argument_and_help(self):
        worker=Agent.create(self.location("worker"),"Reader")
        worker.goal("Which step failed?",text="Compile passed. Linking failed.",local_only=True)
        before=worker.inspect()
        command=[sys.executable,"-m","studio.agent","--db",str(worker.path),"run"]
        for flag in (["--goal",""],["--goal="]):
            result=subprocess.run([*command,*flag,"--route","local:extractive"],
                                  capture_output=True,text=True,check=False)
            self.assertEqual(result.returncode,2,result.stdout)
            self.assertEqual(result.stdout,"")
            self.assertEqual(json.loads(result.stderr)["state"],"error")
            self.assertEqual(worker.inspect(),before)
        help_result=subprocess.run([*command,"--help"],capture_output=True,text=True,check=True)
        self.assertIn("omit to use the oldest ready goal",help_result.stdout)

@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable loopback PostgreSQL")
class PostgresExplicitGoal(ExplicitGoal,TestCase):
    postgres=True
