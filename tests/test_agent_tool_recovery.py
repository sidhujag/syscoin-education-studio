"""Local tools stay bound from the planning call through the committed answer."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from importlib.util import find_spec
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio.agent import Agent, main
from studio import agent_inference, agent_local, agent_models, agent_wasm, source_ref
from studio.model import StepError
from tests.test_agent_runtime import QUESTION, EXAMPLES
from tests.test_agent_tools import copy_tool, module

LOG = "Build start\nBuild failed on source[helper] crate[stdio]\nDone"
# This reader passes all prior demonstrations, but a row with two
# matching fields needs a choice before the rollback can interrupt it.
BROADER = [dict(input="a field[zip] @first", output="zip"),
           dict(input="b source[second]!next", output="second")]


@skipUnless(find_spec("wasmtime"), "Install the tools extra")
class Recovery(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.a = Agent.create(self.home / "state", "Builder")
        self.tool = self.a.synthesize("reader", EXAMPLES, objective=QUESTION)
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("no network")))

    def revised(self):
        new = self.a.synthesize("reader", BROADER, objective=QUESTION)
        self.assertTrue(new["ok"], new)
        self.assertEqual(new["version"], 2)
        return self.a.goal(QUESTION, text=LOG, selection=source_ref.locate(LOG, "source[helper]"), tool="reader")

    def revert(self):
        self.a.rollback_tool(self.tool["id"], 2, reason="Uses a different field.")

    def replan(self, goal):
        self.a.replan(goal, tool="reader", selection=source_ref.records(LOG, by_format=True))
        self.assertEqual(Agent(self.a.path).run(goal=goal, steps=3)["text"], "stdio")

    def command(self, *args, code=0):
        with redirect_stdout(StringIO()) as output:
            status = main(["--db", str(self.a.path), *args, "--objective", QUESTION])
        self.assertEqual(status, code, output.getvalue())
        return json.loads(output.getvalue())

    def synthesize(self, *args, code=0):
        path = self.home / "examples.json"
        path.write_text(json.dumps(EXAMPLES))
        return self.command("synthesize", "crate", "--examples", str(path), *args, code=code)

    def echo(self):
        return dict(copy_tool(), tests=[dict(input=s, output=s) for s in ("blue", "red")])

    def author(self, proposal, *args, code=0):
        path = self.home / "proposal.json"
        path.write_text(json.dumps(proposal))
        return self.command("author", "--proposal", str(path), *args, code=code)

    def test_author_replay_tracks_the_active_version_after_rollback(self):
        echo = self.echo()
        initial = dict(echo, source=module("(memory.copy (i32.const 32768) (i32.const 0) (local.get 0)) "
                                           "(select (i32.const 4) (local.get 0) "
                                           "(i32.gt_u (local.get 0) (i32.const 4)))"),
                       tests=[dict(input=s, output=s[:4]) for s in ("green", "yellow")])
        first = self.author(echo)
        second = self.author(initial)
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Unexpected revalidation")):
            self.assertTrue(self.author(echo, code=1)["historical"])
            self.assertEqual(self.a.rollback_tool(second["id"], 2, reason="Restore full text."), 1)
            old = self.author(initial, code=1)
            self.assertEqual((old["ok"], old["historical"], old["usage_ref"]), (False, True, second["usage_ref"]))
            self.assertEqual(self.author(echo), first)
        goal = self.a.goal(QUESTION, tool="echo", args="green")
        self.assertEqual(Agent(self.a.path).run(goal=goal, steps=3)["text"], "green")
        self.assertEqual(self.a.rollback_tool(first["id"], 1, reason="Disable."), 0)
        self.assertFalse(self.author(echo, code=1)["ok"])

    def test_author_retry_after_restore_runs_only_once(self):
        proposal = self.echo()
        with patch.object(agent_wasm, "engine_path", return_value=None):
            failed = self.author(proposal, code=1)
            self.assertEqual(self.author(proposal, code=1), failed)
        self.a.export(self.home / "archive")
        self.a = Agent.restore(self.home / "restored", self.home / "archive")

        def retry(_):
            return Agent(self.a.path).author(proposal, objective=QUESTION)

        with patch.object(agent_wasm, "run", wraps=agent_wasm.run) as run, ThreadPoolExecutor(2) as pool:
            first, second = pool.map(retry, range(2))
            self.assertEqual(first, second)
            self.assertEqual(first["version"], 2)
            self.assertNotEqual(first["usage_ref"], failed["usage_ref"])
            self.assertEqual(self.author(proposal), first)
            self.assertEqual(run.call_count, 1)

    def test_author_explicit_id_keeps_failure_and_requires_a_new_id_after_rollback(self):
        proposal = self.echo()
        with patch.object(agent_wasm, "engine_path", return_value=None):
            failed = self.author(proposal, "--request-id", "missing", code=1)
        self.assertEqual(self.author(proposal, "--request-id", "missing", code=1), failed)
        success = self.author(proposal, "--request-id", "available")
        self.assertEqual(self.a.rollback_tool(success["id"], 2, reason="Hold for review."), 0)
        self.assertTrue(self.author(proposal, "--request-id", "available", code=1)["historical"])
        self.assertEqual(self.author(proposal, "--request-id", "retest")["version"], 3)

    def test_author_recovery_cannot_override_rollback_or_retry_bad_output(self):
        proposal = self.echo()
        first = self.author(proposal, "--request-id", "active")
        with patch.object(agent_wasm, "engine_path", return_value=None):
            self.author(proposal, code=1)
        self.a.rollback_tool(first["id"], 1, reason="Disable while offline.")
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Unexpected reactivation")):
            self.assertTrue(self.author(proposal, code=1)["historical"])
        invalid = dict(proposal, tests=[dict(input="red", output="blue")])
        failed = self.author(invalid, code=1)
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Retry of a real failure")):
            self.assertEqual(self.author(invalid, code=1), failed)

    def test_command_retries_unavailable_engine_once_and_respects_rollback(self):
        with patch.object(agent_wasm, "engine_path", return_value=None):
            failed = self.synthesize(code=1)
            self.assertEqual(failed, self.synthesize(code=1))
        current = self.synthesize()
        self.assertEqual(current["version"], 2)
        self.assertNotEqual(current["usage_ref"], failed["usage_ref"])
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Duplicate validation")):
            self.assertEqual(self.synthesize(), current)
            self.assertEqual(self.a.rollback_tool(current["id"], 2, reason="Retire this tool."), 0)
            retired = self.synthesize(code=1)
            self.assertTrue(retired["historical"])
            self.assertFalse(retired["ok"])
            self.assertEqual(retired["usage_ref"], current["usage_ref"])
        self.assertFalse(any(r["personal"] for r in self.a.inspect()["tools"] if r["name"] == "crate"))
        replacement = self.synthesize("--request-id", "retest-1")
        self.assertEqual(replacement["version"], 3)
        self.assertEqual(self.synthesize("--request-id", "retest-1"), replacement)

    def test_explicit_command_id_replays_its_failed_receipt_after_recovery(self):
        with patch.object(agent_wasm, "engine_path", return_value=None):
            first = self.synthesize("--request-id", "first", code=1)
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Changed attempt")):
            self.assertEqual(self.synthesize("--request-id", "first", code=1), first)
        self.assertTrue(self.synthesize("--request-id", "second")["ok"])

    def test_replaying_an_older_command_cannot_replace_a_newer_method(self):
        prior = self.synthesize()
        newer = self.synthesize("--request-id", "new")
        self.assertEqual(self.synthesize(code=1)["usage_ref"], prior["usage_ref"])
        self.assertEqual(self.a.rollback_tool(newer["id"], 2, reason="Prefer v1."), 1)
        self.assertEqual(self.synthesize(), prior)
        self.assertFalse(self.synthesize("--request-id", "new", code=1)["ok"])

    def test_recovery_after_missing_engine_cannot_override_a_later_revision(self):
        with patch.object(agent_wasm, "engine_path", return_value=None):
            self.synthesize(code=1)
        current = self.synthesize("--request-id", "new")
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Unwanted retest")):
            self.assertTrue(self.synthesize(code=1)["historical"])
            self.assertEqual(self.synthesize("--request-id", "new"), current)

    def test_variable_field_label_requires_one_candidate_or_a_selection(self):
        self.assertTrue(self.a.synthesize("reader", BROADER, objective=QUESTION)["ok"])
        for line in (LOG, LOG.replace("source[helper] crate[stdio]", "crate[stdio] source[helper]")):
            goal = self.a.goal(QUESTION, text=line, tool="reader", exact=True,
                               selection=source_ref.records(line, by_format=True))
            with self.subTest(line=line), patch.object(agent_wasm, "run", side_effect=AssertionError):
                self.assertEqual(self.a.run(goal=goal, steps=3)["state"], "help")
                self.assertEqual(Agent(self.a.path).run(goal=goal, steps=3)["state"], "help")
            self.a.replan(goal, tool="reader", selection=source_ref.locate(line, "source[helper]"))
            self.assertEqual(Agent(self.a.path).run(goal=goal, steps=3)["text"], "helper")

    def test_reversed_before_send_summary_after_restore(self):
        goal = self.revised()
        self.a.run(goal=goal, steps=2)
        self.revert()
        self.a.export(self.home / "saved")
        self.a = Agent.restore(self.home / "other", self.home / "saved")
        with patch.object(agent_models, "complete") as sent:
            self.assertEqual(self.a.run(goal=goal)["state"], "help")
            sent.assert_not_called()
        self.replan(goal)

    def test_reversed_before_summary_commit(self):
        goal = self.revised()
        self.a.run(goal=goal, steps=2)
        initial = agent_models.complete

        def during(*args, **kw):
            self.revert()
            return initial(*args, **kw)

        with patch.object(agent_models, "complete", side_effect=during):
            self.assertEqual(self.a.run(goal=goal)["state"], "help")
        self.assertFalse(self.a.inspect()["goals"][0]["result"])
        self.replan(goal)

    def interrupted(self, steps):
        goal = self.revised()
        if steps:
            self.a.run(goal=goal, steps=steps)
        with patch.object(agent_local.Personal, "_save", side_effect=OSError("exit")):
            with self.assertRaises(OSError):
                self.a.run(goal=goal)
        self.revert()
        with patch.object(agent_models, "complete") as sent:
            self.assertEqual(Agent(self.a.path).run(goal=goal)["state"], "help")
            sent.assert_not_called()
        self.replan(goal)

    def test_interrupted_plan(self):
        self.interrupted(0)

    def test_interrupted_summary(self):
        self.interrupted(2)

    def test_failed_plans_cannot_silently_replace_a_learned_version(self):
        p = Agent.create(self.home / "fresh", "Coder")
        key = p.goal(QUESTION, text=LOG, selection=source_ref.records(LOG, by_format=True), examples=EXAMPLES)
        tool = p.run(goal=key)["method"]
        for _ in range(2):
            with patch.object(agent_models, "complete", side_effect=StepError("declined", usage=(1, 1))):
                self.assertEqual(p.run(goal=key)["state"], "failed")
            p.retry(key)
        second = p.goal(QUESTION, text=LOG, selection=source_ref.records(LOG, by_format=True), examples=BROADER)
        self.assertEqual(p.run(goal=second)["method"]["version"], 2)
        p = Agent(p.path)
        with patch.object(agent_models, "complete") as sent:
            self.assertEqual(p.run(goal=key, steps=3)["state"], "help")
            sent.assert_not_called()
        p.replan(key, tool=tool["name"], selection=source_ref.locate(LOG, "source[helper]"))
        self.assertEqual(p.run(goal=key, steps=3)["text"], "helper")

    def test_no_evidence_or_empty_result_waits_for_real_input(self):
        key = self.a.goal(QUESTION, tool="reader")
        self.assertEqual(self.a.run(goal=key, steps=3)["state"], "help")
        self.a.provide(key, LOG, selection=source_ref.records(LOG, by_format=True))
        self.assertEqual(self.a.run(goal=key, steps=3)["text"], "stdio")
        key = self.a.goal(QUESTION, tool="reader", text=LOG, **source_ref.record("Build failed on crate[]"))
        self.assertEqual(self.a.run(goal=key, steps=3)["state"], "help")
        self.a.replan(key, tool="reader", **source_ref.record("Build failed on crate[fixed]"))
        self.assertEqual(self.a.run(goal=key, steps=3)["text"], "fixed")

    def test_planner_selects_verbatim_input_once_then_returns_to_saved_model(self):
        with self.a.store(write=True) as db:
            agent_inference.grant(db, self.a.actor, route="llama:worker", private=True)
        self.a.prefer("bm25:passages", objective=QUESTION)
        goal = self.a.goal(QUESTION, text=LOG, selection=source_ref.records(LOG, by_format=True), tool="reader")
        initial = agent_models.complete

        def complete(route, prompt, **kw):
            if route == "llama:worker":
                self.assertIn("verbatim", kw["instructions"])
                return "stdio", (18, 3)
            return initial(route, prompt, **kw)

        with patch.object(agent_models, "complete", side_effect=complete) as calls:
            result = self.a.run(goal=goal, steps=3, route="llama:worker")
        self.assertEqual([call.args[0] for call in calls.call_args_list], ["llama:worker", "bm25:passages"])
        self.assertEqual(result["text"], "stdio")
        self.assertEqual(self.a.inspect()["checkpoints"][1]["value"]["plan"], LOG.splitlines()[1])
