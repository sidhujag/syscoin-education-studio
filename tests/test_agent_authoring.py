"""Private model authorship with a real sandbox and a simulated llama.cpp transport."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_decisions, agent_inference as ai, agent_models, agent_tools
from studio.agent import Agent
from tests.test_agent_tools import module
from tests.provider_fixtures import reply


LOCAL = "llama:tool-writer"
GOAL = "Double this one-digit developer count. Return a single digit."
# This module reads one decimal byte rather than a fixed example.
DOUBLE = module("""(i32.store8 (i32.const 32768)
    (i32.sub (i32.mul (i32.load8_u (i32.const 0)) (i32.const 2)) (i32.const 48)))
    (i32.const 1)""")
CASES = [dict(input=1, output=2), dict(input=3, output=6)]


def program(**kw):
    return dict(dict(name="seats", purpose=GOAL, output_type="integer",
                     source=DOUBLE, tests=CASES), **kw)


class PrivateImplementation(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "member"
        self.agent = Agent.create(self.path, "Researcher")
        self.http = self.enterContext(patch.object(agent_models, "HTTPConnection")).return_value
        with self.agent.store(write=True) as db:
            ai.grant(db, self.agent.actor, route=LOCAL, private=True, calls=24)

    def propose(self, action="author", *, body=None, during=None, **fields):
        message = dict(action=action, text=program() if body is None else body, next="keep")
        message.update(fields)
        def response():
            if during:
                during()
            result = dict(role="assistant", content=json.dumps(message))
            return reply(dict(model=LOCAL.split(":")[1], choices=[dict(finish_reason="stop", message=result)],
                              usage=dict(prompt_tokens=142, completion_tokens=97)))
        self.http.getresponse.side_effect = response

    def first(self, **changes):
        self.propose(**changes)
        goal = self.agent.goal(GOAL, args=4)
        choice = self.agent.run(goal=goal, route=LOCAL, decide=True)
        return goal, choice

    def test_actual_isolated_tool_across_restart_and_local_summary(self):
        goal, start = self.first(next="bm25:passages/low")
        self.assertEqual(start["state"], "ready", start)
        self.assertEqual((start["action"], start["passed"], start["tested"]), ("author", 2, 2))
        self.assertNotEqual(start["usage_ref"], start["receipt"]["usage_ref"])
        restored = Agent(self.path)
        self.assertEqual(agent_decisions.decide(restored, goal), start)
        done = restored.run(goal=goal, steps=2, decide=True)
        self.assertEqual((done["state"], done["text"]), ("completed", "8"))
        self.assertEqual(done["receipt"]["route"], "bm25:passages")
        self.assertEqual(self.http.request.call_count, 1)
        self.assertFalse(restored.inspect()["connected"])
        version, = restored.inspect()["tools"]
        self.assertEqual((version["state"], version["version"]), ("private", 1))
        self.assertFalse(version["shared"])
        self.assertEqual(version["capabilities"], [])
        self.assertEqual(version["contract"], dict(input="integer", output="integer"))
        self.assertEqual(len(restored.inspect()["memories"]), 1)
        self.assertNotIn("i32.store8", json.dumps(restored.inspect()["checkpoints"]))

    def test_authored_and_revised_reader_preserves_exact_scope_across_restart(self):
        from studio import agent_synthesis, source_ref
        examples = [dict(input="Failed crate[alpha] source.rs", output="alpha"),
                    dict(input="Error crate[beta] source.rs", output="beta")]
        manifest = agent_synthesis.proposal("crate", examples, purpose="Read crate")
        revision = [dict(input="Found crate[gamma] source.rs", output="gamma"),
                    dict(input="Found crate[delta] source.rs", output="delta")]
        source = "note[crate[wrong]] crate[omega]"
        for version, action, cases in ((1, "author", examples), (2, "revise:1", revision)):
            with self.subTest(version=version):
                self.propose(action=action, body=program(name="crate", purpose="Read crate",
                    source=manifest["source"], output_type="string", tests=cases))
                goal = self.agent.goal("Read crate", tool="auto", **source_ref.record(source), exact=True)
                decision = self.agent.run(goal=goal, route=LOCAL, decide=True)
                self.assertEqual((decision["state"], decision["tool"]["version"]), ("ready", version))
                self.assertEqual(decision["tool"]["reader"]["field"], "crate")
                self.assertEqual(source_ref.read(source, decision["input_ref"]), "crate[omega]")
                restored = Agent(self.path)
                result = restored.run(goal=goal, steps=2)
                self.assertEqual((result["state"], result["text"], result["receipt"]["delivery"]),
                                 ("completed", "omega", "exact"))
        self.assertEqual(self.http.request.call_count, 2)

    def test_new_reader_clarifies_ambiguous_original_input_before_execution(self):
        from studio import agent_synthesis, source_ref
        examples = [dict(input="Failed crate[alpha] source.rs", output="alpha"),
                    dict(input="Error crate[beta] source.rs", output="beta")]
        manifest = agent_synthesis.proposal("crate", examples, purpose="Read crate")
        self.propose(body=program(name="crate", purpose="Read crate", source=manifest["source"],
            output_type="string", tests=examples))
        goal = self.agent.goal("Read crate", tool="auto",
            **source_ref.record("crate[first] crate[second]"), exact=True)
        decision = self.agent.run(goal=goal, route=LOCAL, decide=True)
        self.assertEqual((decision["state"], decision["action"]), ("help", "clarify"))
        self.assertNotIn("tool", decision)
        with self.agent.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_tool_runs WHERE phase='run'").fetchone())
        self.assertEqual(self.http.request.call_count, 1)

    def test_revision_cannot_erase_a_verified_reader_contract_with_simple_examples(self):
        from studio import source_ref
        train = [dict(input="Failed crate[alpha] source.rs", output="alpha"),
                 dict(input="Error crate[beta] source.rs", output="beta")]
        original = self.agent.synthesize("crate", train, objective="Read crate")
        self.assertTrue(original["ok"])
        # This hand-written extractor passes the ordinary examples and the
        # generated probe, but reads the first bracket without a field label.
        source = module("""
            (local $a i32) (local $b i32)
            (loop $open
              (if (i32.ge_u (local.get $a) (local.get 0)) (then (return (i32.const 0))))
              (if (i32.ne (i32.load8_u (local.get $a)) (i32.const 91))
                (then (local.set $a (i32.add (local.get $a) (i32.const 1))) (br $open))))
            (local.set $a (i32.add (local.get $a) (i32.const 1)))
            (local.set $b (local.get $a))
            (loop $close
              (if (i32.ge_u (local.get $b) (local.get 0)) (then (return (i32.const 0))))
              (if (i32.ne (i32.load8_u (local.get $b)) (i32.const 93))
                (then (local.set $b (i32.add (local.get $b) (i32.const 1))) (br $close))))
            (memory.copy (i32.const 32768) (local.get $a) (i32.sub (local.get $b) (local.get $a)))
            (i32.sub (local.get $b) (local.get $a))""")
        fresh = [dict(input="Found crate[gamma] source.rs", output="gamma"),
                 dict(input="Found crate[delta] source.rs", output="delta")]
        self.propose(action="revise:1", body=program(name="crate", purpose="Read crate",
            source=source, output_type="string", tests=fresh))
        record = "note[crate[wrong]] crate[omega]"
        goal = self.agent.goal("Read crate", tool="auto", **source_ref.record(record), exact=True)
        decision = self.agent.run(goal=goal, route=LOCAL, decide=True)
        self.assertEqual((decision["state"], decision["failed_version"]), ("help", 2))
        self.assertEqual((decision["passed"], decision["tested"]), (5, 5))
        self.assertIn("reader", decision["text"])
        restored = Agent(self.path)
        with restored.store() as db:
            card, = agent_tools.discover(db, restored.actor)
            self.assertEqual((card["id"], card["version"], card["reader"]["field"]),
                             (original["id"], 1, "crate"))
            self.assertFalse(db.execute("SELECT 1 FROM agent_tool_runs WHERE phase='run'").fetchone())
        check = restored.goal("Read crate", tool=original["id"], **source_ref.record(record), exact=True)
        self.assertEqual(restored.run(goal=check, steps=3)["text"], "omega")
        # A new name can legitimately implement different, unscoped behavior.
        another = restored.author(dict(name="first-bracket", purpose="Read first bracket", source=source,
            contract=dict(input="string", output="string"), tests=fresh), objective="Read first bracket")
        self.assertTrue(another["ok"])
        self.assertEqual(self.http.request.call_count, 1)

    def test_tested_reader_requiring_manual_review_does_not_queue_execution(self):
        from studio import agent_synthesis, source_ref
        manifest = agent_synthesis.proposal("crate", [
            dict(input="Failed crate[alpha] source.rs", output="alpha"),
            dict(input="Error crate[beta] source.rs", output="beta")], purpose="Read crate")
        # The runner still passes its cases, but the altered program cannot
        # make the exact compiler-bound reading claim of the generated probe.
        self.propose(body=program(name="crate", purpose="Read crate", source=manifest["source"] + " ",
            output_type="string", tests=manifest["tests"]))
        goal = self.agent.goal("Read crate", tool="auto", **source_ref.record("crate[omega]"), exact=True)
        decision = self.agent.run(goal=goal, route=LOCAL, decide=True)
        self.assertEqual(decision["state"], "help")
        self.assertIn("review", decision["text"].lower())
        self.assertEqual(Agent(self.path).run(goal=goal, decide=True)["state"], "help")
        with self.agent.store() as db:
            card, = agent_tools.discover(db, self.agent.actor)
            self.assertTrue(card["manual_only"])
            self.assertFalse(db.execute("SELECT 1 FROM agent_tool_runs WHERE phase='run'").fetchone())
        self.assertEqual(self.http.request.call_count, 1)

    def test_list_results_preserve_every_label_in_the_local_answer(self):
        from tests.test_agent_tools import copy_tool
        labels = ["Dock A. Confirm arrival.", 'Gate B. Ask for "badge".']
        self.propose(body=program(name="labels", purpose="Keep these delivery instructions in order.",
            output_type="strings", source=copy_tool()["source"],
            tests=[dict(input=x, output=x) for x in (["left"], ["top", "bottom"])]))
        goal = self.agent.goal("What are the complete delivery instructions?", args=labels)
        choice = self.agent.run(goal=goal, route=LOCAL, decide=True)
        self.assertEqual(choice["action"], "author")
        done = Agent(self.path).run(goal=goal, steps=2)
        self.assertEqual(done["state"], "completed")
        self.assertEqual(done["receipt"]["route"], "local:extractive")
        self.assertEqual(json.loads(done["text"]), labels)
        self.assertEqual(Agent(self.path).run(goal=goal)["text"], done["text"])

    def test_model_knows_which_step_can_see_the_input_or_result(self):
        goal, start = self.first()
        self.assertEqual(start["state"], "ready")
        plan = json.loads(self.http.request.call_args.kwargs["body"])["messages"]
        self.assertIn("hidden from you", plan[0]["content"])
        self.assertTrue(json.loads(plan[1]["content"])["input_supplied_locally"])
        self.http.getresponse.side_effect = lambda: reply(dict(model=LOCAL.split(":")[1],
            choices=[dict(finish_reason="stop", message=dict(role="assistant", content="8"))],
            usage=dict(prompt_tokens=19, completion_tokens=1)))
        done = Agent(self.path).run(goal=goal, steps=2, route=LOCAL)
        self.assertEqual((done["state"], done["text"]), ("completed", "8"))
        answer = json.loads(self.http.request.call_args.kwargs["body"])["messages"]
        self.assertIn("tool result", answer[0]["content"])
        self.assertEqual(answer[1]["content"], GOAL + "\n8")
        self.assertEqual(self.http.request.call_count, 2)

    def test_failed_update_checks_previous_cases_and_preserves_prior_pointer(self):
        _, first = self.first()
        self.assertEqual(first["state"], "ready", first)
        # The revision passes its author's two new tests, but fails on the original examples.
        same = module("(i32.store8 (i32.const 32768) (i32.load8_u (i32.const 0))) (i32.const 1)")
        tests = [dict(input=i, output=i) for i in (2, 4)]
        goal, second = self.first(action="revise:1", body=program(source=same, tests=tests),
                                  next="bm25:passages/low")
        self.assertEqual((second["state"], second["failed_version"]), ("help", 2), second)
        self.assertEqual((second["passed"], second["tested"]), (2, 4))
        self.assertNotIn("next", second)
        self.assertEqual(Agent(self.path).run(goal=goal, decide=True), second)
        self.assertEqual(len(self.agent.inspect()["memories"]), 1)
        with self.agent.store() as db:
            card, = agent_tools.discover(db, self.agent.actor)
        self.assertEqual(card["digest"], first["tool"]["digest"])

    def test_successful_revision_rollback_holds_already_planned_invocation(self):
        self.first()
        goal, upgraded = self.first(action="revise:1", body=program(source=DOUBLE + " "))
        self.assertEqual(upgraded["tool"]["version"], 2)
        self.agent.rollback_tool(upgraded["tool"]["id"], 2, reason="Restore the first version.")
        self.assertEqual(Agent(self.path).run(goal=goal, decide=True)["state"], "help")
        self.assertEqual(self.http.request.call_count, 2)

    def test_only_an_explicit_revision_can_change_an_active_name(self):
        self.first()
        goal, second = self.first()
        self.assertEqual(second["state"], "help", second)
        self.assertIn("revise", second["reason"])
        self.assertEqual(len(self.agent.inspect()["tools"]), 1)
        self.assertEqual(self.agent.run(goal=goal, decide=True)["state"], "help")
        self.assertEqual(self.http.request.call_count, 2)

    def test_private_argument_not_in_request(self):
        goal = self.agent.goal("Count UTF-8 bytes", tool="auto", args="separate-local-fixture")
        count = module("(i32.store8 (i32.const 32768) (i32.add (local.get 0) (i32.const 48))) (i32.const 1)")
        self.propose(body=program(source=count, tests=[dict(input="é", output=2), dict(input="a", output=1)]))
        result = self.agent.run(goal=goal, route=LOCAL, decide=True)
        self.assertEqual(result["state"], "ready", result)
        self.assertNotIn("separate-local-fixture", str(self.http.request.call_args))
        self.assertNotIn("i32.store8", str(self.http.request.call_args))

    def test_cli_benchmark_scores_only_actual_executions(self):
        from scripts.local_choices import typed_trial
        self.propose()
        result = typed_trial(self.path.with_suffix(".test"), LOCAL, 8080, GOAL, 4, 8)
        self.assertTrue(result["correct_tool"], result)
        request = json.loads(self.http.request.call_args.kwargs["body"])
        self.assertIn("author", request["response_format"]["schema"]["properties"]["action"]["enum"])
        self.propose(action="answer", body="8")
        answer = typed_trial(self.path.with_suffix(".answer"), LOCAL, 8080, GOAL, 4, 8)
        self.assertFalse(answer["correct_tool"])
        self.assertEqual(answer["executions"], 0)

    def test_multiline_auto_chooses_local_input_without_a_template(self):
        self.propose(line=2, body=program(source=module(
            "(i32.store8 (i32.const 32768) (i32.load8_u (i32.const 0))) (i32.const 1)"),
            purpose="First ASCII character", output_type="string",
            tests=[dict(input="abc", output="a"), dict(input="xyz", output="x")]))
        goal = self.agent.goal("First character in line two", tool="auto", text="start\nmore")
        result = self.agent.run(goal=goal, route=LOCAL, steps=2, decide=True)
        self.assertEqual(result["decision"]["action"], "author", result)
        self.assertEqual(self.agent.inspect()["checkpoints"][-1]["value"], "m")

    def test_unexpected_or_incomplete_proposals_do_not_create_versions(self):
        for value in (program(capabilities=["other"]), program(tests=CASES[:1]),
                      program(tests=[CASES[0], CASES[0]]), program(output_type="boolean"), "Saved"):
            with self.subTest(value=value):
                _, issue = self.first(body=value)
                self.assertIn(issue["state"], ("failed", "help"), issue)
                self.assertFalse(self.agent.inspect()["tools"])

    def test_unavailable_runtime_never_activates_an_implementation(self):
        with patch("studio.agent_authoring.find_spec", return_value=None):
            _, result = self.first()
        self.assertEqual(result["state"], "failed", result)
        self.assertFalse(self.agent.inspect()["tools"])

    def test_pause_after_generation_stops_personal_activation(self):
        goal, held = self.first(during=self.agent.pause)
        self.assertIn(held["state"], ("interrupted", "held"))
        self.assertFalse(self.agent.inspect()["tools"])
        self.agent.resume()
        check = self.agent.run(goal=goal, route=LOCAL, decide=True)
        self.assertEqual(check["state"], "ready", check)
        self.assertEqual(self.http.request.call_count, 1)

    def test_example_based_choice_cannot_skip_verification(self):
        self.propose()
        goal = self.agent.goal("Read the field", args="z[2]", examples=[
            dict(input="a[a]", output="a"), dict(input="q[b]", output="b")])
        out = self.agent.run(goal=goal, route=LOCAL, decide=True)
        self.assertEqual(out["state"], "failed")
        self.assertFalse(self.agent.inspect()["tools"])
