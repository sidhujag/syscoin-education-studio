"""Headless policy using the real CLI, isolated agent stores and offline adapters."""
from tests.provide_fixture import current_question
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from unittest import TestCase
from unittest.mock import patch

from studio import agent_decisions, agent_inference as ai, agent_local, source_ref
from studio.agent import Agent, main
from studio.agent_cloud import Fleet
from tests import test_agent_decisions as fixture, provider_fixtures as http


MODEL, PAID, Q = fixture.LLAMA, fixture.OPENAI, fixture.OBJECTIVE
LOG, CASES = fixture.LOG, fixture.CASES


class Headless(TestCase):
    def setUp(self):
        self.h = fixture.Decisions()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.a = self.h.a
        self.fleet = Fleet(None, None)
        self.slots = {"builder": self.a.path}
        self.enterContext(patch.object(self.fleet, "slot", side_effect=self.slots.__getitem__))

    def agent(self):
        return Agent(self.a.path)

    def run_cli(self, *args, status=0):
        with redirect_stdout(StringIO()) as out:
            code = main(["--db", str(self.a.path), "run", "--decide", *args])
        self.assertEqual(code, status, out.getvalue())
        return json.loads(out.getvalue())

    def revoke(self, route=MODEL):
        with self.a.store(write=True) as db:
            ai.revoke(db, self.a.actor, route)

    def reconcile(self, key, *, text="", cost=0):
        with self.agent().store(write=True) as db:
            return ai.reconcile(db, self.a.actor, key, now=agent_local.now(),
                                evidence="invoice-" + key[:16], spent_micros=cost, text=text)

    def paid(self):
        self.enterContext(patch.dict(os.environ, {"FIXTURE_MODEL": "mock-decision-credential-4567"}))
        self.h.grant(route=PAID, key_env="FIXTURE_MODEL", budget_micros=100000,
                     input_rate=10, output_rate=5, efforts=["low"])

    def test_opt_in_never_scans_for_a_billable_upgrade(self):
        self.revoke()
        self.a.goal(Q, text=LOG)
        self.assertEqual(self.run_cli()["receipt"]["route"], "local:extractive")
        self.paid()
        self.h.grant()
        self.a.prefer("bm25:passages")
        self.a.goal(Q, text=LOG)
        self.assertEqual(self.run_cli()["receipt"]["route"], "bm25:passages")
        self.h.remote.request.assert_not_called()
        self.h.llama.request.assert_not_called()

    def test_decision_changes_only_this_objective_and_is_replayable(self):
        self.h.reply("answer", "stdio", next="bm25:passages/medium")
        goal = self.a.goal(Q, text=LOG)
        first = self.run_cli("--route", MODEL)
        self.assertEqual(first["action"], "answer")
        self.assertEqual(self.run_cli("--goal", goal), first)
        self.a.goal(Q, text=LOG)
        receipt = self.run_cli()["receipt"]
        self.assertEqual((receipt["route"], receipt["effort"]), ("bm25:passages", "medium"))
        self.a.goal("Another question", text=LOG)
        self.assertEqual(self.run_cli()["receipt"]["route"], "local:extractive")
        self.h.llama.request.assert_called_once()

    def test_loopback_cannot_activate_hosted_preference(self):
        self.paid()
        self.h.reply("answer", "stdio", next=PAID+"/low")
        goal = self.a.goal(Q, text=LOG)
        result = self.run_cli("--route", MODEL)
        self.assertEqual((result["state"], result["text"]), ("completed", "stdio"))
        self.assertTrue(result["preference_held"])
        self.assertEqual(self.run_cli("--goal", goal), result)
        self.h.llama.request.assert_called_once()
        self.assertNotIn(PAID, str(self.h.llama.request.call_args))
        self.h.remote.request.assert_not_called()
        self.a.goal(Q, text=LOG)
        self.assertEqual(self.run_cli()["receipt"]["route"], "local:extractive")

    def test_selected_hosted_route_uses_the_ordinary_budget(self):
        self.paid()
        self.h.remote.getresponse.return_value = http.reply(http.response(output=[dict(type="message",role="assistant",status="completed",phase="final_answer",content=[dict(type="output_text",text="stdio")]),
                dict(type="function_call",status="completed",call_id="fixture-preference",name="prefer_next_model",arguments=json.dumps(dict(route_effort="bm25:passages/low")))]))
        goal = self.a.goal(Q, text=LOG)
        result = self.run_cli("--route", PAID)
        self.assertEqual(result["receipt"]["tokens"], http.USAGE)
        self.assertEqual(self.run_cli("--goal", goal), result)
        self.assertEqual(self.a.inspect()["costs"][Q]["attempts"], 1)
        self.h.remote.request.assert_called_once()
        self.assertNotIn("mock-decision-credential", str(result))

    def test_fleet_keeps_role_and_permission_boundaries_on_restart(self):
        self.a.prefer(MODEL)
        g = self.a.goal(Q, text=LOG)
        self.revoke()
        b = Agent.create(self.h.root / "analyst", "Analyst")
        b.goal(Q, text=LOG)
        self.slots["analyst"] = b.path
        self.assertEqual(self.fleet.tick(["builder", "builder", "analyst"], decide=True),
                         {"builder": "held", "analyst": "completed"})
        self.assertEqual(self.agent().inspect()["goals"][0]["state"], "held")
        self.assertEqual(self.fleet.tick(["builder"]), {"builder": "idle"})
        self.h.llama.request.assert_not_called()
        self.h.grant()
        self.h.reply("answer", "stdio")
        self.assertEqual(self.run_cli("--goal", g)["text"], "stdio")
        self.h.llama.request.assert_called_once()

    def test_fleet_recovers_lost_decision_without_resending(self):
        self.a.prefer(MODEL)
        g = self.a.goal(Q, text=LOG)
        self.h.reply("answer", "stdio")
        with patch.object(agent_decisions, "_save", side_effect=OSError("power loss")):
            self.assertEqual(self.fleet.tick(["builder"], decide=True), {"builder": "check slot"})
        self.assertEqual(self.fleet.tick(["builder"]), {"builder": "idle"})
        self.assertEqual(self.agent().run(goal=g)["state"], "held")
        self.assertEqual(self.fleet.tick(["builder"], decide=True), {"builder": "completed"})
        self.assertEqual(self.fleet.tick(["builder"], decide=True), {"builder": "idle"})
        self.h.llama.request.assert_called_once()
        self.assertEqual(self.agent().inspect()["goals"][0]["result"], "stdio")

    def test_no_dispatch_receipt_prevents_automatic_route_change_after_crash(self):
        self.paid()
        self.a.prefer(PAID)
        g = self.a.goal(Q, text=LOG)
        with patch.object(ai, "infer", side_effect=OSError("stopped before dispatch")):
            self.assertRaises(OSError, self.a.run, decide=True, route=MODEL)
        self.assertEqual(self.fleet.tick(["builder"], decide=True), {"builder": "held"})
        self.h.remote.request.assert_not_called()
        self.h.reply("answer", "stdio")
        self.assertEqual(self.run_cli("--goal", g, "--route", MODEL)["text"], "stdio")
        self.h.llama.request.assert_called_once()

    def test_local_override_cannot_revert_to_paid_before_reservation(self):
        self.paid()
        self.a.prefer(PAID)
        dispatch = ai.infer

        def pause(*args, **kwargs):
            self.agent().pause()
            return dispatch(*args, **kwargs)

        for route, decide in (("local:extractive", True), ("local:extractive", False), ("bm25:passages", True)):
            goal = self.a.goal(Q, text=LOG)
            if route == "local:extractive":
                with patch.object(ai, "infer", side_effect=OSError("power lost")):
                    self.assertRaises(OSError, self.a.run, goal=goal, route=route, decide=decide)
                self.agent().resume(recover=True)
            else:
                with patch.object(ai, "infer", side_effect=pause):
                    self.assertEqual(self.a.run(goal=goal, route=route, decide=True)["state"], "interrupted")
                self.agent().resume()
            self.assertEqual(self.fleet.tick(["builder"], decide=True), {"builder": "held"})
            self.assertEqual(self.fleet.tick(["builder"], decide=True), {"builder": "idle"})
            self.assertEqual(self.agent().run(goal=goal)["state"], "held")
            self.assertEqual(self.agent().run(goal=goal, decide=True)["state"], "held")
            self.assertEqual(self.run_cli("--goal", goal, "--route", route)["receipt"]["route"], route)
        self.h.remote.request.assert_not_called()

    def test_fleet_recovers_lost_ordinary_checkpoint_without_inserting_decision(self):
        self.a.goal(Q, text=LOG)
        with patch.object(agent_local.Personal, "_save", side_effect=OSError("power loss")):
            self.assertRaises(OSError, self.a.run)
        self.a.prefer(MODEL)
        self.assertEqual(self.fleet.tick(["builder"], decide=True), {"builder": "completed"})
        self.h.llama.request.assert_not_called()
        self.assertEqual(self.agent().inspect()["costs"][Q]["attempts"], 1)

    def test_manual_decision_cannot_duplicate_an_uncertain_ordinary_request(self):
        self.h.llama.getresponse.side_effect = TimeoutError()
        g = self.a.goal(Q, text=LOG)
        first = self.a.run(goal=g, route=MODEL)
        self.assertEqual(first["state"], "unknown")
        self.h.reply("answer", "stdio")
        for result in (self.run_cli("--goal", g, "--route", MODEL, status=1),
                       agent_decisions.decide(self.agent(), g, route=MODEL)):
            self.assertEqual((result["state"], result["request_id"]), ("unknown", first["request_id"]))
        self.h.llama.request.assert_called_once()

    def test_unknown_id_in_inspect_survives_restart_and_revocation(self):
        self.paid()
        self.h.remote.getresponse.side_effect = TimeoutError()
        g = self.a.goal(Q, text=LOG)
        result = self.run_cli("--route", PAID, status=1)
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(self.agent().run(goal=g, route=PAID)["state"], "unknown")
        self.assertEqual(self.run_cli("--goal", g, status=1)["state"], "unknown")
        self.revoke(PAID)
        current = self.agent().inspect()["goals"][0]
        key = current["request_id"]
        self.assertEqual((current["state"],key), ("unknown",result["request_id"]))
        with self.a.store() as db:
            receipt=ai.receipt(db, self.a.actor, key)
            self.assertEqual(receipt["state"], "unknown")
            self.assertEqual(agent_local.decision_usage(receipt),result["receipt"])
        # Revoking the future route does not turn its already-dispatched,
        # unresolved original decision into a new routing hold.
        self.assertEqual(self.run_cli("--goal", g, status=1),result)
        self.assertEqual(self.agent().inspect()["goals"][0]["request_id"],key)
        self.h.remote.request.assert_called_once()

    def test_unconfirmed_decision_survives_preference_change_and_regular_recovery(self):
        self.paid()
        self.h.remote.getresponse.side_effect = TimeoutError()
        goal = self.a.goal(Q, text=LOG)
        pending = self.run_cli("--route", PAID, status=1)
        self.agent().prefer("bm25:passages")
        for decide in (True, False):
            result = self.agent().run(goal=goal, decide=decide)
            self.assertEqual((result["state"], result["request_id"]), ("unknown", pending["request_id"]))
        self.assertEqual(self.fleet.tick(["builder"], decide=True), {"builder": "idle"})
        self.reconcile(pending["request_id"], cost=17)
        self.assertEqual(self.agent().run(goal=goal)["receipt"]["route"], "bm25:passages")
        self.h.remote.request.assert_called_once()

    def test_inspect_replaces_an_old_help_request_only_for_the_recovered_answer(self):
        def snapshot():
            with redirect_stdout(StringIO()) as out:
                self.assertEqual(main(["--db", str(self.a.path), "inspect"]), 0)
            return {g["id"]: g for g in json.loads(out.getvalue())["goals"]}

        old, goal = self.a.goal(Q), self.a.goal(Q)
        for key in (old, goal):
            self.assertEqual(self.a.run(goal=key, route="local:extractive")["state"], "help")
        before = snapshot()
        self.paid()
        self.a.prefer(PAID)
        self.h.remote.getresponse.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.a.run(goal=goal)
        pending = snapshot()[goal]
        self.assertEqual(pending["state"], "unknown")
        self.reconcile(pending["request_id"], cost=40, text="Private recovered answer.")
        current = snapshot()
        self.assertEqual(current[old], before[old])
        self.assertEqual(current[goal]["state"], "held")
        self.assertNotIn("question_id", current[goal])
        self.assertNotIn("Private recovered answer.", str(current[goal]))
        self.assertEqual(self.agent().run(goal=goal)["text"], "Private recovered answer.")
        self.h.remote.request.assert_called_once()

    def test_inspected_charge_belongs_to_ordinary_attempt_after_failed_decision(self):
        self.paid()
        g = self.a.goal(Q, text=LOG)
        incomplete = http.response(status="incomplete", incomplete_details={"reason": "max_output_tokens"})
        self.h.remote.getresponse.side_effect = [http.reply(incomplete), TimeoutError()]
        first = self.run_cli("--route", PAID, status=1)
        self.assertEqual(first["state"], "failed")
        latest = self.agent().run(goal=g, route=PAID)
        self.assertEqual(latest["state"], "unknown")
        inspected = self.agent().inspect()["goals"][0]["request_id"]
        self.assertEqual(inspected, latest["request_id"])
        self.reconcile(inspected, cost=29)
        settled, = self.agent().inspect()["goals"]
        self.assertEqual((settled["request_id"], settled["state"]), (inspected, "held"))
        self.assertIn("Run this goal", settled["reason"])
        with self.a.store() as db:
            self.assertIsNone(ai.receipt(db, self.a.actor, first["request_id"])["cost_micros"])
            self.assertEqual(ai.receipt(db, self.a.actor, latest["request_id"])["cost_micros"], 29)
        self.assertEqual(self.h.remote.request.call_count, 2)

    def test_unpriced_attempts_survive_a_completed_goal_and_transfer(self):
        self.paid()
        goal = self.a.goal(Q, text=LOG)
        packet = http.response(status="incomplete", incomplete_details={"reason": "max_output_tokens"})
        self.h.remote.getresponse.side_effect = [http.reply(packet), TimeoutError()]
        first = self.run_cli("--route", PAID, status=1)
        second = self.agent().run(goal=goal, route=PAID)
        self.assertEqual([(r["request_id"], r["state"]) for r in self.agent().inspect()["unreconciled"]],
                         [(first["request_id"], "failed"), (second["request_id"], "unknown")])
        self.reconcile(second["request_id"], cost=29, text="Private answer")
        self.assertEqual(self.run_cli("--goal", goal)["state"], "completed")
        self.revoke(PAID)
        self.agent().export(self.h.root / "receipt-log")
        clone = Agent.restore(self.h.root / "restored", self.h.root / "receipt-log")
        view = clone.inspect()
        self.assertNotIn("request_id", view["goals"][0])
        pending, = view["unreconciled"]
        self.assertEqual(set(pending), {"request_id", "usage_ref", "state", "started", "cost_micros"})
        self.assertEqual((pending["request_id"], pending["state"], pending["cost_micros"]),
                         (first["request_id"], "failed", None))
        self.assertEqual(view["costs"][Q]["reported_micros"], 29)
        with clone.store(write=True) as db:
            ai.reconcile(db, clone.actor, pending["request_id"], now=agent_local.now(),
                         spent_micros=13, evidence="earlier-invoice")
        self.assertEqual(clone.inspect()["unreconciled"], [])
        self.assertEqual(clone.inspect()["costs"][Q]["reported_micros"], 42)
        self.assertEqual(self.h.remote.request.call_count, 2)

    def test_completed_price_pending_is_visible_but_not_a_blocked_goal(self):
        self.paid()
        self.h.remote.getresponse.return_value = http.reply(http.response(output=[dict(type="message",role="assistant",status="completed",phase="final_answer",content=[dict(type="output_text",text="This reply stays out of billing.")])]))
        self.a.goal(Q, text=LOG)
        result = self.run_cli("--route", PAID)
        self.assertEqual(result["state"], "completed")
        pending, = self.agent().inspect()["unreconciled"]
        self.assertEqual((pending["usage_ref"], pending["state"], pending["cost_micros"]),
                         (result["receipt"]["usage_ref"], "completed", None))
        self.assertNotIn("reply stays", str(pending))
        self.assertNotIn("mock-decision-credential", str(pending))
        self.reconcile(pending["request_id"], cost=17)
        self.assertEqual(self.agent().inspect()["unreconciled"], [])
        self.assertEqual(self.agent().inspect()["costs"][Q]["reported_micros"], 17)
        self.h.remote.request.assert_called_once()

    def test_held_before_dispatch_and_free_local_success_need_no_reconciliation(self):
        goal = self.a.goal(Q, text=LOG)
        self.assertEqual(self.run_cli("--route", PAID, status=1)["state"], "held")
        self.assertEqual(self.agent().inspect()["unreconciled"], [])
        self.assertEqual(self.agent().run(goal=goal)["state"], "completed")
        self.assertEqual(self.agent().inspect()["unreconciled"], [])
        self.h.remote.request.assert_not_called()

    def test_inspect_follows_ordinary_attempt_after_settled_decision(self):
        self.h.llama.getresponse.side_effect = TimeoutError()
        g = self.a.goal(Q, text=LOG)
        first = self.run_cli("--route", MODEL, status=1)
        self.assertEqual(first["state"], "unknown")
        self.reconcile(first["request_id"])
        self.assertEqual(self.run_cli("--goal", g, status=1)["state"], "failed")
        latest = self.agent().run(goal=g, route=MODEL)
        inspected = self.agent().inspect()["goals"][0]["request_id"]
        self.assertNotEqual(first["request_id"], inspected)
        self.assertEqual(latest["request_id"], inspected)
        self.reconcile(inspected, text="stdio")
        self.assertEqual(self.run_cli("--goal", g)["text"], "stdio")
        self.assertEqual(self.h.llama.request.call_count, 2)

    def test_competing_worker_and_pause_recover_same_decision(self):
        self.a.prefer(MODEL)
        goal = self.a.goal(Q, text=LOG)
        def pause():
            self.assertEqual(self.agent().run(goal=goal, decide=True)["state"], "busy")
            self.assertEqual(self.fleet.tick(["builder"], decide=True), {"builder": "idle"})
            self.agent().pause()
        self.h.reply("answer", "stdio", during=pause)
        self.assertEqual(self.run_cli(status=1)["state"], "interrupted")
        self.assertEqual(self.agent().run(decide=True)["state"], "paused")
        self.agent().resume()
        self.assertEqual(self.run_cli()["state"], "completed")
        self.h.llama.request.assert_called_once()

    def test_pending_question_needs_input_and_never_queues_a_message(self):
        self.h.reply("clarify", "Which log?")
        goal = self.a.goal(Q)
        held = self.run_cli("--route", MODEL, status=1)
        self.assertEqual(self.run_cli("--goal", goal, status=1), held)
        self.agent().provide(goal, LOG, question_id=current_question(self.agent(), goal))
        self.assertIn("stdio", self.run_cli()["text"])
        self.h.reply("ask:coordinator")
        self.a.goal(Q, text=LOG)
        self.assertEqual(self.run_cli("--route", MODEL, status=1)["state"], "failed")
        self.assertFalse(self.a.outbox())
        self.assertEqual(self.h.llama.request.call_count, 2)

    def test_restored_goal_and_restricted_input_never_reach_a_generator(self):
        self.a.goal(Q, text=LOG)
        self.a.export(self.h.root / "archive")
        restored = Agent.restore(self.h.root / "clone", self.h.root / "archive")
        with restored.store(write=True) as db:
            ai.grant(db, restored.actor, route=MODEL, private=True)
        self.assertEqual(restored.run(decide=True, route=MODEL)["state"], "held")
        for options in (dict(memories=[self.a.remember("Confidential")]), dict(context="minimal")):
            g = self.a.goal(Q, text=LOG, **options)
            self.assertEqual(self.a.run(goal=g, decide=True, route=MODEL)["state"], "held")
            self.assertEqual(self.a.run(goal=g)["state"], "completed")
        self.h.grant(private=False)
        self.assertEqual(self.run_cli("--route", MODEL, status=1)["state"], "held")
        self.h.llama.request.assert_not_called()

    @fixture.ENGINE
    def test_unspent_local_selection_survives_learning_and_tool_checkpoints(self):
        self.paid()
        self.a.prefer(PAID)
        goal = self.a.goal(Q, text=LOG, selection=source_ref.records(LOG, by_format=True), examples=CASES)
        local = "bm25:passages"
        with patch.object(ai, "infer", side_effect=OSError("before planning")):
            self.assertRaises(OSError, self.a.run, goal=goal, steps=2, route=local)
        self.agent().resume(recover=True)
        self.assertEqual(self.fleet.tick(["builder"], decide=True), {"builder": "held"})
        self.assertEqual(self.agent().run(goal=goal, route=local)["next"], "tool")

        infer = ai.infer

        def pause(*args, **kwargs):
            self.agent().pause()
            return infer(*args, **kwargs)

        with patch.object(ai, "infer", side_effect=pause):
            result = self.agent().run(goal=goal, steps=2, route=local)
        self.assertEqual(result["state"], "interrupted")
        self.agent().resume()
        self.assertEqual(self.fleet.tick(["builder"]), {"builder": "held"})
        self.assertEqual(self.fleet.tick(["builder"], decide=True), {"builder": "idle"})
        self.assertEqual(self.agent().run(goal=goal, route=local)["text"], "stdio")
        self.assertEqual([r["phase"] for r in self.agent().inspect()["checkpoints"]],
                         ["input", "learn", "plan", "tool", "summarize"])
        self.h.remote.request.assert_not_called()

    @fixture.ENGINE
    def test_one_step_selections_do_not_pin_a_later_summary(self):
        goal = self.a.goal(Q, text=LOG, selection=source_ref.records(LOG, by_format=True), examples=CASES)
        for expected in ("model", "tool", "model"):
            result = self.agent().run(goal=goal, steps=1, route="bm25:passages")
            self.assertEqual(result["next"], expected)
            self.assertEqual(self.agent().inspect()["goals"][0]["state"], "ready")
        self.assertEqual(self.agent().run()["receipt"]["route"], "local:extractive")

    @fixture.ENGINE
    def test_tool_steps_reopen_with_new_preference_not_repeated_override(self):
        self.h.reply("practice", next="bm25:passages/low", line=2)
        goal = self.a.goal(Q, text=LOG, examples=CASES)
        args = ("--goal", goal, "--route", MODEL)
        first = self.run_cli(*args)
        self.assertEqual(first["method"], "author")
        self.assertEqual(self.run_cli(*args)["next"], "model")
        final = self.run_cli(*args)
        self.assertEqual((final["text"], final["receipt"]["route"]), ("stdio", "bm25:passages"))
        self.h.llama.request.assert_called_once()

    @fixture.ENGINE
    def test_examples_choose_verified_parser_even_when_model_suggests_an_old_one(self):
        wrong = [dict(input=c["input"].replace("crate", "source"), output=c["output"]) for c in CASES]
        prior = self.a.synthesize("parser", wrong, purpose=Q, objective=Q)
        self.h.reply("use:1")
        self.a.goal(Q, text="Build failed on crate[stdio] source[helper]", examples=CASES)
        result = self.run_cli("--route", MODEL, "--steps", "3")
        self.assertEqual(result["text"], "stdio")
        checked = result["decision"]
        self.assertEqual((checked["preferred"], checked["method"]), (prior["id"], "author"))
        self.assertGreaterEqual(checked["passed"], len(CASES))
        self.assertNotIn("crate[zip]", str(self.h.llama.request.call_args))
        self.a.goal(Q, text="Build failed on crate[stdio] source[helper]", examples=CASES)
        self.h.reply("practice")
        again = self.run_cli("--route", MODEL, "--steps", "3")
        self.assertEqual((again["decision"]["method"], again["text"]), ("reuse", "stdio"))

    @fixture.ENGINE
    def test_fresh_examples_clarification_accepts_missing_log(self):
        self.h.reply("clarify", "Which log?")
        goal = self.a.goal(Q, examples=CASES)
        self.assertEqual(self.run_cli("--route", MODEL, status=1)["state"], "help")
        self.agent().provide(goal, LOG, selection=source_ref.records(LOG, by_format=True), question_id=current_question(self.agent(), goal))
        self.assertEqual(self.run_cli("--steps", "4")["text"], "stdio")
        self.h.llama.request.assert_called_once()

    def uncertain_summary(self):
        self.h.reply("practice", line=2, next=MODEL + "/low")
        goal = self.a.goal(Q, text=LOG, examples=CASES)
        tool = self.run_cli("--route", MODEL, "--steps", "2")["decision"]["tool"]
        self.h.llama.getresponse.side_effect = TimeoutError()
        pending = self.run_cli("--goal", goal, status=1)
        self.assertEqual(pending["state"], "unknown")
        self.assertEqual(self.run_cli("--goal", goal, status=1)["request_id"], pending["request_id"])
        return goal, pending["request_id"], tool

    @fixture.ENGINE
    def test_reconciled_summary_resumes_with_no_new_call(self):
        goal, key, _ = self.uncertain_summary()
        self.reconcile(key, text="stdio")
        self.revoke()
        self.assertEqual(self.run_cli("--goal", goal)["text"], "stdio")
        self.assertEqual(self.h.llama.request.call_count, 2)

    @fixture.ENGINE
    def test_reconciled_summary_rechecks_method_before_committing(self):
        goal, key, tool = self.uncertain_summary()
        self.agent().rollback_tool(tool["id"], tool["version"], reason="Check parser.")
        pending = self.run_cli("--goal", goal, status=1)
        self.assertEqual((pending["state"], pending["request_id"]), ("unknown", key))
        self.reconcile(key, text="stdio")
        self.assertEqual(self.run_cli("--goal", goal, status=1)["state"], "help")
        self.assertEqual(self.agent().inspect()["goals"][0]["result"], "")
        self.assertEqual(self.h.llama.request.call_count, 2)

    @fixture.ENGINE
    def test_regular_recovery_after_decision_defers_rollback_until_settlement(self):
        goal, key, tool = self.uncertain_summary()
        self.agent().rollback_tool(tool["id"], tool["version"], reason="Review method.")
        for decide in (False, True, False):
            held = self.agent().run(goal=goal, decide=decide)
            self.assertEqual((held["state"], held["request_id"]), ("unknown", key))
            with self.assertRaisesRegex(ValueError, "Reconcile"):
                self.agent().replan(goal, tool="corrected")
        pending, = self.agent().inspect()["unreconciled"]
        self.assertEqual((pending["request_id"], pending["cost_micros"]), (key, 0))
        self.reconcile(key, text="Obsolete answer")
        self.assertEqual(self.agent().run(goal=goal)["state"], "help")
        self.assertEqual(self.agent().inspect()["unreconciled"], [])
        self.agent().synthesize("corrected", CASES, objective=Q)
        self.agent().replan(goal, tool="corrected")
        self.agent().prefer("local:extractive", objective=Q)
        self.assertEqual(self.agent().run(goal=goal, steps=3)["text"], "stdio")
        self.assertEqual(self.h.llama.request.call_count, 2)

    @fixture.ENGINE
    def test_replan_checks_receipt_in_legacy_help_state(self):
        goal, key, tool = self.uncertain_summary()
        self.agent().rollback_tool(tool["id"], tool["version"], reason="Review method.")
        # Simulate an earlier worker surfacing the invalid method before
        # checking its open summary. Keep the original real request intact.
        with patch.object(agent_local.Personal, "infer", side_effect=agent_local._Wait("help", "Replan.")):
            self.assertEqual(self.agent().run(goal=goal)["state"], "help")
        displayed, = self.agent().inspect()["goals"]
        self.assertEqual((displayed["state"], displayed["request_id"]), ("unknown", key))
        self.assertIn("Reconcile", displayed["reason"])
        restored = self.agent().run(goal=goal, decide=True)
        self.assertEqual((restored["state"], restored["request_id"]), ("unknown", key))
        self.assertNotEqual(restored["reason"], "Replan.")
        with self.assertRaisesRegex(ValueError, "Reconcile"):
            self.agent().replan(goal, tool="corrected")
        self.assertEqual(self.agent().run(goal=goal)["state"], "unknown")
        self.assertEqual(self.agent().inspect()["goals"][0]["request_id"], key)
        self.assertEqual(self.h.llama.request.call_count, 2)

    @fixture.ENGINE
    def test_unknown_plan_persists_after_candidate_disappears(self):
        method = self.a.synthesize("parser", CASES, objective=Q)
        goal = self.a.goal(Q, text=LOG, selection=source_ref.records(LOG, by_format=True), tool="parser")
        self.h.llama.getresponse.side_effect = TimeoutError()
        first = self.a.run(goal=goal, route=MODEL)
        self.agent().rollback_tool(method["id"], method["version"], reason="Retire candidate.")
        latest = self.agent().run(goal=goal)
        self.assertEqual((latest["state"], latest["request_id"]), ("unknown", first["request_id"]))
        with self.assertRaisesRegex(ValueError, "Reconcile"):
            self.agent().replan(goal, tool="corrected")
        self.h.llama.request.assert_called_once()

    @fixture.ENGINE
    def test_settled_failure_is_retryable_only_on_request(self):
        goal, key, _ = self.uncertain_summary()
        self.reconcile(key)
        self.assertEqual(self.run_cli("--goal", goal, status=1)["state"], "failed")
        self.assertEqual(self.run_cli()["state"], "idle")
        self.agent().retry(goal)
        self.assertEqual(self.agent().run(goal=goal, route="local:extractive")["text"], "stdio")
        self.assertEqual(self.h.llama.request.call_count, 2)

    def changed_help(self, *, learn):
        self.h.reply("clarify", "Which log?")
        goal = self.a.goal(Q, examples=CASES) if learn else self.a.goal(Q, tool="not-installed")
        first = self.run_cli("--route", MODEL, status=1)
        self.assertEqual(first, self.run_cli("--goal", goal, status=1))
        self.agent().provide(goal, LOG, question_id=current_question(self.agent(), goal))
        if learn:
            method = self.run_cli("--goal", goal)["method"]
            self.agent().rollback_tool(method["id"], method["version"], reason="Review method.")
        current = self.run_cli("--goal", goal, status=1)
        self.assertEqual(current["state"], "help")
        self.assertNotEqual(current["reason"], first["text"])
        self.assertEqual(self.run_cli("--goal", goal, status=1)["reason"], current["reason"])
        self.h.llama.request.assert_called_once()

    @fixture.ENGINE
    def test_later_rollback_help_supersedes_clarification(self):
        self.changed_help(learn=True)

    def test_new_help_on_same_step_supersedes_clarification(self):
        self.changed_help(learn=False)

    @fixture.ENGINE
    def test_revoked_summary_route_cannot_be_bypassed_by_decision_override(self):
        self.h.reply("practice", next="bm25:passages/low", line=2)
        self.a.goal(Q, text=LOG, examples=CASES)
        self.assertEqual(self.run_cli("--route", MODEL)["state"], "ready")
        self.revoke("bm25:passages")
        self.assertEqual(self.run_cli("--route", MODEL, "--steps", "2", status=1)["state"], "held")
        self.assertEqual(self.agent().inspect()["goals"][0]["phase"], "summarize")
        self.h.llama.request.assert_called_once()

    def test_overwide_numbered_log_holds_before_inference(self):
        self.a.goal(Q, text=("Runner 007 tested a sample. Cache valid.\n" * 1350), examples=CASES)
        result = self.run_cli("--route", MODEL, status=1)
        self.assertEqual(result["state"], "held")
        self.assertIn("Shorten", result["reason"])
        self.h.llama.request.assert_not_called()

    def test_options_require_a_boolean_and_positive_bound_before_sending(self):
        self.a.goal(Q, text=LOG)
        for bad in ("false", 1, None):
            self.assertRaises(ValueError, self.a.run, route=MODEL, decide=bad)
            self.assertRaises(ValueError, self.fleet.tick, ["builder"], decide=bad)
        self.assertRaises(ValueError, self.a.run, route=MODEL, decide=True, steps=0)
        self.h.llama.request.assert_not_called()
