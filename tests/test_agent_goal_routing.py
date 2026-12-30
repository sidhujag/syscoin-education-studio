"""An independent worker may limit a whole goal or override one model step."""
from tests.provide_fixture import current_question
import io
import json
from contextlib import redirect_stdout
from unittest import TestCase
from unittest.mock import patch

from studio import agent_cli, agent_decisions, agent_inference, agent_models, agent_parallel, model
from studio import source_ref
from studio.agent import Agent
from tests import test_agent_affordability as paid, test_agent_decisions as choices


SENTENCE, PASSAGE = agent_models.LOCAL
QUESTION = "Which build failed?"
LOG = "Build 2 failed. " + "Background detail. " * 520


class Routing(TestCase):
    def setUp(self):
        self.w = paid.Worker()
        self.addCleanup(self.w.doCleanups)
        self.w.setUp()
        self.a = self.w.a
        self.w.grant(paid.CHEAP, 1, budget_micros=10000)
        self.a.prefer(paid.CHEAP)

    def cli(self, *args):
        with redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(agent_cli.main(Agent, ["--db", str(self.a.path), *args]), 0)
        return json.loads(stream.getvalue())

    def failed(self):
        goal = self.a.goal(QUESTION, text=LOG)
        result = self.a.run(goal=goal, route=PASSAGE, effort="medium")
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["next_inference"]["route"], paid.CHEAP)
        self.w.f.remote.request.assert_not_called()
        return goal

    def test_one_step_then_funded_preference_is_visible_before_dispatch(self):
        goal = self.failed()
        queued = self.cli("retry", goal)
        pending, = self.cli("inspect")["goals"]
        self.assertEqual(queued["next_inference"], pending["next_inference"])
        self.assertEqual(pending["next_inference"]["route"], paid.CHEAP)
        self.assertIn("charges", pending["next_inference"]["notice"])
        self.w.f.remote.request.assert_not_called()
        with patch.object(agent_models, "complete", return_value=("Build 2 failed.", (17, 4))) as send:
            self.assertEqual(Agent(self.a.path).run(goal=goal)["receipt"]["route"], paid.CHEAP)
            send.assert_called_once()
        with self.a.store() as db:
            attempts = agent_inference.deliveries(db, self.a.actor, goal)
        self.assertEqual([(x["route"], x["effort"]) for x in attempts],
                         [(PASSAGE, "medium"), (paid.CHEAP, "low")])

    def test_local_retry_persists_without_changing_the_next_goal(self):
        goal = self.failed()
        self.assertEqual(self.cli("retry", goal, "--local-only"),
                         dict(state="ready", goal=goal, local_only=True))
        self.assertTrue(self.cli("inspect")["goals"][0]["local_only"])
        result = self.cli("run", "--decide")
        self.assertEqual((result["receipt"]["route"], result["text"]), (SENTENCE, "Build 2 failed."))
        self.w.f.remote.request.assert_not_called()
        self.w.reply()
        fresh = self.a.goal(paid.OBJECTIVE, text=paid.LOG)
        self.assertEqual(self.a.run(goal=fresh, decide=True)["receipt"]["route"], paid.CHEAP)
        self.w.f.remote.request.assert_called_once()

    def test_local_scheduled_parallel_and_direct_choices(self):
        goal = self.cli("goal", QUESTION, "--local-only", "--text", LOG)["goal"]
        self.assertEqual(self.w.tick(decide=True), "completed")
        self.assertEqual(self.w.delivery(goal)["route"], SENTENCE)
        for _ in range(2):
            self.a.goal(QUESTION, text=LOG, local_only=True)
        plans = agent_parallel.choose(self.a, 2)
        self.assertEqual([p.run() for p in plans], ["completed", "completed"])
        self.assertEqual([self.w.delivery(p.goal)["route"] for p in plans], [SENTENCE, SENTENCE])
        for name in (paid.CHEAP, choices.LLAMA):
            goal = self.a.goal(QUESTION, text=LOG, local_only=True)
            for decide in (True, False):
                held = Agent(self.a.path).run(goal=goal, route=name, decide=decide)
                self.assertEqual(held["state"], "held", held)
            self.assertEqual(self.a.run(goal=goal, route=SENTENCE)["text"], "Build 2 failed.")
        self.w.f.remote.request.assert_not_called()
        self.w.f.llama.request.assert_not_called()

    def test_bound_goal_transfer_and_missing_material(self):
        goal = self.a.goal(QUESTION, local_only=True, operation="audit-1")
        self.assertEqual(goal, self.a.goal(QUESTION, local_only=True, operation="audit-1"))
        self.assertRaises(ValueError, self.a.goal, QUESTION, operation="audit-1")
        self.assertRaises(ValueError, self.a.goal, QUESTION, local_only="true")
        self.assertEqual(self.a.run(goal=goal)["state"], "help")
        self.a.provide(goal, LOG, question_id=current_question(self.a, goal))
        root = self.w.f.root
        self.a.export(root / "transfer")
        restored = Agent.restore(root / "another", root / "transfer")
        self.assertTrue(restored.inspect()["goals"][0]["local_only"])
        self.assertEqual(restored.run(goal=goal)["receipt"]["route"], SENTENCE)
        self.w.f.remote.request.assert_not_called()

    @choices.ENGINE
    def test_tool_summary_preview_and_persistent_limit(self):
        built = self.a.synthesize("Read package", choices.CASES, objective=paid.OBJECTIVE)
        for local in (True, False):
            goal = self.a.goal(paid.OBJECTIVE, tool=built["id"], **source_ref.record("a crate[stdio] @3"), local_only=local)
            plan = self.a.run(goal=goal, route=SENTENCE)
            observed = Agent(self.a.path).run(goal=goal)
            for pending in (plan, observed):
                self.assertEqual(pending["state"], "ready", pending)
                if local:
                    self.assertTrue(pending["local_only"])
                    self.assertNotIn("next_inference", pending)
                else:
                    self.assertEqual(pending["next_inference"]["route"], paid.CHEAP)
            if local:
                finished = Agent(self.a.path).run(goal=goal)
                self.assertEqual((finished["text"], finished["receipt"]["route"]), ("stdio", SENTENCE))
        self.w.f.remote.request.assert_not_called()

    def test_invalid_preference_replays_answer_and_never_changes_model(self):
        # The native preference is a string. JSON-looking labels stay literal.
        for choice in ("openai:somewhere/low", paid.CHEAP + "/high", "null", '{"action": "propose"}'):
            self.w.reply(choice)
            goal = self.a.goal(paid.OBJECTIVE, text=paid.LOG)
            original = self.a.run(goal=goal, decide=True)
            self.assertEqual(original["state"], "completed", original)
            self.assertEqual(original["text"], "stdio")
            self.assertTrue(original["preference_held"])
            self.assertNotIn("next", original)
            self.assertEqual(Agent(self.a.path).run(goal=goal, decide=True), original)
            self.assertEqual(self.w.delivery(goal)["charges"], 1)
            self.assertEqual(original["receipt"]["route"], paid.CHEAP)
        self.assertEqual(self.w.f.remote.request.call_count, 4)
        with self.a.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_preferences").fetchone()[0], 1)

    def invalid_call(self, name, arguments, text="stdio"):
        # Preserve even unoffered operations and extra arguments on the wire.
        result = choices.http.response()
        result["output"][-1]["content"][0]["text"] = text
        result["output"].append(dict(type="function_call", call_id="invalid-call", status="completed",
                                     name=name, arguments=json.dumps(arguments)))
        self.w.f.remote.getresponse.return_value = choices.http.reply(result)

    def test_malformed_preference_types_fail_once_without_changing_model(self):
        for choice in (None, {"action": "propose"}):
            self.invalid_call("prefer_next_model", dict(route_effort=choice))
            goal = self.a.goal(paid.OBJECTIVE, text=paid.LOG)
            result = self.a.run(goal=goal, decide=True)
            self.assertEqual(result["state"], "failed", choice)
            self.assertNotIn("next", result)
            self.assertEqual(Agent(self.a.path).run(goal=goal, decide=True)["state"], "failed")
            self.assertEqual(self.w.delivery(goal)["charges"], 1)
        self.assertEqual(self.w.f.remote.request.call_count, 2)
        with self.a.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_preferences").fetchone()[0], 1)

    def test_invalid_actions_and_private_data_still_fail(self):
        for name, arguments, text in (
                ("work_tool", dict(choice="ask:member", text="stdio", next="unknown"), ""),
                ("work_tool", dict(choice="propose", text="stdio", next="unknown"), ""),
                ("prefer_next_model", dict(route_effort="unknown"), " "),
                ("prefer_next_model", dict(route_effort="unknown", line=1), "stdio"),
                ("prefer_next_model", dict(route_effort="unknown", preference_held=True), "stdio"),
                ("prefer_next_model", dict(route_effort=paid.KEY), "stdio")):
            self.invalid_call(name, arguments, text)
            goal = self.a.goal(paid.OBJECTIVE, text=paid.LOG)
            answer = self.a.run(goal=goal, decide=True)
            self.assertEqual(answer["state"], "failed", name)
            self.assertNotIn(paid.KEY, str(answer))
        self.invalid_call("prefer_next_model", dict(route_effort="unknown"))
        goal = self.a.goal(paid.OBJECTIVE, text=paid.LOG)
        self.assertEqual(agent_decisions.decide(self.a, goal, allow_preference=False)["state"], "failed")
        self.assertEqual(self.w.f.remote.request.call_count, 7)

    def test_structured_failure_cannot_be_requeued_as_an_ordinary_paid_run(self):
        goal = self.a.goal(paid.OBJECTIVE, text=paid.LOG)
        with patch.object(agent_models, "complete", side_effect=model.StepError("Failed", usage=(17, 4))):
            self.assertEqual(self.a.run(goal=goal, decide=True)["state"], "failed")
        self.assertRaises(ValueError, self.a.retry, goal, local_only=True)
        self.assertEqual(self.a.inspect()["goals"][0]["state"], "failed")
        self.assertNotIn("next_inference", self.a.retry(goal))
        self.assertEqual(self.a.run(goal=goal)["state"], "held")
        self.w.f.remote.request.assert_not_called()
