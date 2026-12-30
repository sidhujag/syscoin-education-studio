"""Whitespace-only local evidence is still missing evidence after reopening a goal."""
from tests.provide_fixture import current_question
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from importlib.util import find_spec
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from tests.agent_fixture import operator_directory
from studio import agent_cli, agent_cloud, agent_models, source_ref
from studio.agent import Agent


OBJECTIVE = "Which package failed?"
EXAMPLES = [dict(input="a pkg[zip] @1",output="zip"),dict(input="b pkg[test]!2",output="test")]
EVIDENCE = "Failed package pkg[core]."
SELECTION = source_ref.locate(EVIDENCE,EVIDENCE)


class Evidence:
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.fleet=None
        if self.hosted:
            self.fleet=agent_cloud.Fleet(operator_directory(self),os.urandom(32))
        self.agent=Agent.create(self.location("source"),"Synthetic Reader")
        self.http=self.enterContext(patch.object(agent_models,"HTTPConnection",side_effect=AssertionError("Offline only")))
        self.addCleanup(self.http.assert_not_called)
        self.tool=self.agent.synthesize("package",EXAMPLES,objective=OBJECTIVE,purpose=OBJECTIVE)
        self.assertTrue(self.tool["ok"])

    def location(self,name):
        return self.root/name if self.fleet is None else self.fleet.slot(name)

    def cold(self): return Agent(self.agent.path)

    def command(self,slot,*args,code=0):
        out,err=StringIO(),StringIO()
        deployment=nullcontext() if self.fleet is None else patch.object(agent_cloud,"deployment",return_value=nullcontext(self.fleet))
        backend=["--db",str(self.location(slot))] if self.fleet is None else ["--cloud",slot]
        with deployment,redirect_stdout(out),redirect_stderr(err):
            status=agent_cli.main(Agent,[*backend,*args])
        result=json.loads((err if status==2 else out).getvalue())
        self.assertEqual(status,code,result)
        return result

    def held(self,blank,*,learn=False,**fields):
        choices=dict(examples=EXAMPLES) if learn else dict(tool=self.tool["id"])
        goal=self.agent.goal(OBJECTIVE,text=blank,local_only=True,**choices,**fields)
        self.assertEqual(self.cold().run(goal=goal,steps=4)["state"],"help")
        return goal

    def result(self,agent,goal):
        result=agent.run(goal=goal,steps=4)
        self.assertEqual((result["state"],result["text"],result["receipt"]["cost_micros"]),("completed","core",0))
        with patch.object(agent_models,"complete",side_effect=AssertionError("No repeat local model")):
            self.assertEqual(Agent(agent.path).run(goal=goal),result)
        return result

    def goal_projection(self,agent,goal):
        snapshot=agent.inspect()
        return next(row for row in snapshot["goals"] if row["id"]==goal),[row for row in snapshot["checkpoints"] if row["goal"]==goal]

    def test_blank_both_named_and_learned_source_accept_current_evidence(self):
        for learn in (False,True):
            for blank in ("", "   ", "\t\r\n", "\u00a0", "\u2003\n"):
                with self.subTest(learn=learn,blank=repr(blank)):
                    goal=self.held(blank,learn=learn)
                    if blank=="\u2003\n" and learn:
                        archive=self.root/"blank-learning.json"
                        self.agent.export(archive)
                        agent=Agent.restore(self.location("restored"),archive)
                    else:
                        agent=self.cold()
                    before=self.goal_projection(agent,goal)
                    # A wrong source reference or another blank input must
                    # not mutate the existing help projection or checkpoints.
                    with self.assertRaises(ValueError):
                        agent.provide(goal,EVIDENCE,selection=source_ref.locate("A different record.","A different record."), question_id=current_question(agent, goal))
                    with self.assertRaises(ValueError): agent.provide(goal,"\r\n",selection=None, question_id=current_question(agent, goal))
                    self.assertEqual(self.goal_projection(agent,goal),before)
                    agent.provide(goal,EVIDENCE,selection=SELECTION, question_id=current_question(agent, goal))
                    self.result(agent,goal)
                    with self.assertRaises(ValueError): agent.provide(goal,"Replace a finished goal", question_id=current_question(agent, goal))

    def test_a_blank_crlf_input_file_can_recover_via_cli(self):
        file=self.root/"blank report.txt"
        file.write_bytes(b"\t\r\n")
        goal=self.command("source","goal",OBJECTIVE,"--tool",self.tool["id"],"--local-only","--input",str(file))["goal"]
        result=self.command("source","run","--goal",goal,code=1)
        self.assertEqual(result["state"],"help")
        self.command("source","provide",goal,EVIDENCE,"--question-id",result["question_id"],"--selection",json.dumps(SELECTION))
        self.result(self.cold(),goal)

    def test_nonblank_source_explicit_input_and_selected_note_remain_unreplaceable(self):
        note=self.agent.remember("Synthetic unrelated observation.")
        cases=(("An incomplete package record.",{}),("\n",dict(args="")),("\n",dict(memories=[note])))
        for brief,fields in cases:
            with self.subTest(brief=brief,fields=fields):
                goal=self.held(brief,**fields)
                before=self.goal_projection(self.cold(),goal)
                with self.assertRaises(ValueError): self.cold().provide(goal,EVIDENCE,selection=SELECTION, question_id=current_question(self.cold(), goal))
                self.assertEqual(self.goal_projection(self.cold(),goal),before)


@skipUnless(find_spec("wasmtime"), "Install the standalone tools extra")
class LocalBlankEvidence(Evidence,TestCase): hosted=False


@skipUnless(find_spec("wasmtime"), "Install the standalone tools extra")
class HostedBlankEvidence(Evidence,TestCase): hosted=True
