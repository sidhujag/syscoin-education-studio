"""Explicit local replan after a settled args-only authoring failure."""
from tests.provide_fixture import current_question
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference, agent_local, agent_models, agent_wasm
from studio.agent import Agent
from tests import test_agent_authoring as fixtures
from tests.test_agent_tools import module


class TypedReplan:
    setUp = fixtures.DeferredAuthoring.setUp
    propose = fixtures.DeferredAuthoring.propose
    proof = fixtures.DeferredAuthoring.proof

    def failed(self, *, revise=False, text="", reserved=False):
        a = self.agent
        name = "seats" if revise else "known doubling"
        good = a.author(dict(name=name, purpose=fixtures.GOAL,
            contract=dict(input="integer", output="integer"), source=fixtures.DOUBLE,
            tests=fixtures.CASES), objective=fixtures.GOAL)
        self.assertTrue(good["ok"])
        if revise:
            # Matches these fresh examples but violates the established suite.
            identity = module("(i32.store8 (i32.const 32768) (i32.load8_u (i32.const 0))) (i32.const 1)")
            bad = fixtures.program(source=identity, tests=[dict(input=i, output=i) for i in (2, 4)])
        else:
            bad = fixtures.program(name="bad doubling", source=module("(i32.store8 (i32.const 32768) (i32.const 48)) (i32.const 1)"))
        self.propose(action="revise:1" if revise else "author", body=bad)
        goal = a.goal(fixtures.GOAL, args=4, text=text,
                      **(dict(operation="reserved", require_route=True) if reserved else {}))
        failed = self.cold().run(goal=goal, route=fixtures.LOCAL, decide=True)
        self.assertEqual((failed["state"], failed["action"], failed["failed_version"]),
                         ("help", "revise" if revise else "author", 2 if revise else 1))
        saved = self.proof(goal)
        self.assertEqual(saved[0], ("help", "answer", 1))
        self.assertEqual(saved[1]["state"], "completed")
        self.assertEqual(self.cold().run(goal=goal, decide=True), failed)
        self.assertEqual(self.proof(goal), saved)
        self.http.request.assert_called_once()
        return goal, good, failed, saved

    def finish(self, goal, good, old):
        a = self.cold()
        a.replan(goal, tool=good["id"])
        with a.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,phase,arguments FROM goals WHERE id=?",(goal,)).fetchone()),
                             ("ready", "plan", "4"))
        with patch.object(agent_wasm, "run", wraps=agent_wasm.run) as guest, \
                patch.object(agent_models, "complete", wraps=agent_models.complete) as model:
            result = self.cold().run(goal=goal, route="local:extractive", steps=3)
            self.assertEqual((result["state"], result["text"]), ("completed", "8"))
            guest.assert_called_once()
            self.assertTrue(all(c.args[0] in agent_models.LOCAL for c in model.call_args_list))
        self.http.request.assert_called_once()
        after = self.proof(goal)
        self.assertEqual(after[1], old[1])
        self.assertEqual(after[2][0], old[2][0])
        self.assertEqual(after[3:5], old[3:5])
        self.assertEqual(after[5][:len(old[5])], old[5])
        self.assertEqual(after[6][:len(old[6])], old[6])
        self.assertEqual(len(after[5]), len(old[5])+1)
        with patch.object(agent_wasm, "run", side_effect=AssertionError("No repeat.")), \
                patch.object(agent_models, "complete", side_effect=AssertionError("No repeat.")):
            self.assertEqual(self.cold().run(goal=goal, decide=True), result)
        self.assertEqual(self.proof(goal), after)

    def test_failed_author_can_explicitly_replan_the_original_typed_value(self):
        goal, good, _, saved = self.failed()
        self.assertEqual(self.cold().run()["state"], "idle")
        self.finish(goal, good, saved)

    def test_invalid_selector_keeps_the_failed_typed_value_available_for_replan(self):
        goal, good, _, saved = self.failed()
        for selector in (["missing"], {"name": "missing"}, 1, None, b"missing"):
            with self.subTest(selector=selector), self.assertRaises(ValueError):
                self.cold().replan(goal, tool=selector)
            self.assertEqual(self.proof(goal), saved)
        self.http.request.assert_called_once()
        self.finish(goal, good, saved)

    def test_failed_revision_can_replan_the_still_active_parent(self):
        goal, good, _, saved = self.failed(revise=True)
        self.finish(goal, good, saved)

    def test_only_local_current_tool_and_unchanged_argument_are_eligible(self):
        goal, good, failed, saved = self.failed()
        # A new argument, general decision, observation, a contact or failed
        # draft itself are not approval to replace this exact failed method.
        bad_id = next(t[0] for t in saved[3] if t[0] != good["id"])
        for options in (dict(tool="auto"), dict(tool=bad_id), dict(tool=good["id"], args=7),
                        dict(tool=good["id"], observed=failed["usage_ref"]), dict(tool=good["id"], contacts={})):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.cold().replan(goal, **options)
            self.assertEqual(self.proof(goal), saved)
        self.cold().rollback_tool(good["id"], good["version"], reason="No active version.")
        retired = self.proof(goal)
        with self.assertRaises(ValueError):
            self.cold().replan(goal, tool=good["id"])
        self.assertEqual(self.proof(goal), retired)
        self.http.request.assert_called_once()

    def test_reserved_failed_assignment_remains_ineligible(self):
        goal, good, _, saved = self.failed(reserved=True)
        with self.assertRaises(ValueError):
            self.cold().replan(goal, tool=good["id"])
        self.assertEqual(self.proof(goal), saved)
        self.http.request.assert_called_once()

    def test_typed_clarification_is_not_a_failed_authoring_receipt(self):
        a = self.agent
        good = a.author(dict(name="seats", purpose=fixtures.GOAL,
            contract=dict(input="integer", output="integer"), source=fixtures.DOUBLE,
            tests=fixtures.CASES), objective=fixtures.GOAL)
        self.assertTrue(good["ok"])
        self.propose(action="clarify", body="Choose more evidence.")
        goal = a.goal(fixtures.GOAL, args=4)
        self.assertEqual(self.cold().run(goal=goal, route=fixtures.LOCAL, decide=True)["state"], "help")
        saved = self.proof(goal)
        self.assertEqual(saved[0], ("help", "answer", 1))
        with self.assertRaises(ValueError):
            self.cold().replan(goal, tool=good["id"])
        self.assertEqual(self.proof(goal), saved)

    def test_current_uncheckpointed_completion_must_recover_before_replan(self):
        goal, good, _, _ = self.failed()
        self.cold().provide(goal, "A local alternative answer.", question_id=current_question(self.cold(), goal))
        # The named ordinary answer starts on the next checkpoint, not the
        # already settled author's decision. Power loss leaves the old help
        # row but a new completed receipt. It must recover, not be replaced.
        with patch.object(agent_local.Personal, "_save", side_effect=RuntimeError("Lost checkpoint")):
            with self.assertRaisesRegex(RuntimeError, "Lost checkpoint"):
                self.cold().run(goal=goal)
        saved = self.proof(goal)
        self.assertEqual(saved[0], ("ready", "answer", 1))
        with self.agent.store() as db:
            row = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
            current = agent_inference.receipt(db, self.agent.actor, agent_local._step(self.agent.identity,row).key)
        self.assertEqual(current["state"], "completed")
        with self.assertRaises(ValueError):
            self.cold().replan(goal, tool=good["id"])
        self.assertEqual(self.proof(goal), saved)
        with patch.object(agent_models, "complete", side_effect=AssertionError("No repeat.")):
            self.assertEqual(self.cold().run(goal=goal)["receipt"]["usage_ref"], current["usage_ref"])
        self.http.request.assert_called_once()

    def test_legacy_help_projection_cannot_hide_current_completed_receipt(self):
        goal, good, failed, _ = self.failed()
        self.cold().provide(goal, "A local alternative answer.", question_id=current_question(self.cold(), goal))
        # Simulate an earlier driver's stale help projection after a real next
        # model receipt commits. Do not fabricate or edit either receipt.
        with patch.object(agent_local.Personal,"_save",side_effect=agent_local._Wait("help",failed["text"])):
            self.assertEqual(self.cold().run(goal=goal)["state"], "help")
        saved = self.proof(goal)
        self.assertEqual(saved[0], ("help", "answer", 1))
        with self.agent.store() as db:
            row = db.execute("SELECT * FROM goals WHERE id=?",(goal,)).fetchone()
            key = agent_local._step(self.agent.identity,row).key
            current = agent_inference.receipt(db,self.agent.actor,key)
            self.assertEqual(current["state"],"completed")
        with self.assertRaisesRegex(ValueError,"Reconcile"):
            self.cold().replan(goal,tool=good["id"])
        self.assertEqual(self.proof(goal),saved)
        self.http.request.assert_called_once()

    def test_current_unknown_and_live_lease_cannot_be_replaced(self):
        goal, good, _, _ = self.failed()
        self.cold().provide(goal, "A local alternative answer.", question_id=current_question(self.cold(), goal))
        class ProcessLoss(BaseException):
            pass
        def interrupted(*args, **kw):
            # The actual model reservation owns a live lease when the process
            # stops. Another operator attempt must leave that exact request alone.
            with self.assertRaises(ValueError):
                self.cold().replan(goal, tool=good["id"])
            raise ProcessLoss
        with patch.object(agent_models, "complete", side_effect=interrupted):
            with self.assertRaises(ProcessLoss):
                self.cold().run(goal=goal)
        saved = self.proof(goal)
        with self.agent.store() as db:
            row = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
            self.assertEqual((row["state"], row["lease"]), ("ready", ""))
            current = agent_inference.receipt(db, self.agent.actor, agent_local._step(self.agent.identity,row).key)
        self.assertEqual(current["state"], "unknown")
        with self.assertRaises(ValueError):
            self.cold().replan(goal, tool=good["id"])
        self.assertEqual(self.proof(goal), saved)
        with patch.object(agent_models, "complete", side_effect=AssertionError("No repeat.")):
            self.assertEqual(self.cold().run(goal=goal)["state"], "unknown")
        self.http.request.assert_called_once()


class SQLite(TypedReplan, TestCase):
    hosted = False


class Hosted(TypedReplan, TestCase):
    hosted = True
