"""Offline personal worker routing, independent delivery checks and charge histories."""
from tests.provide_fixture import current_question
import json
import os
from unittest import TestCase
from unittest.mock import patch

from studio import agent_decisions, agent_inference as ai, agent_local, agent_models, model, client_expenses
from studio import source_ref
from studio.agent import Agent
from studio.agent_cloud import Fleet
from tests import test_agent_decisions as decisions, test_agent_inference as cpu
from tests.native_work_fixture import openai_reply


CHEAP, DEEP = decisions.OPENAI, "openai:deep"
OBJECTIVE, LOG = decisions.OBJECTIVE, decisions.LOG
KEY = "synthetic-choice-test-key"
CHECK = dict(expected="stdio", reviewer="verifier", check_id="check-1")


class Worker(TestCase):
    def setUp(self):
        self.f = decisions.Decisions()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.a = self.f.a
        self.enterContext(patch.dict(os.environ, {"DECISION_MODEL": KEY}))
        self.fleet = Fleet(None, None)
        self.enterContext(patch.object(self.fleet, "slot", return_value=self.a.path))

    def grant(self, route, rate, **kwargs):
        terms = dict(key_env="DECISION_MODEL", payer="build-team", budget_micros=20,
                     input_rate=rate, output_rate=rate, efforts=["low"])
        self.f.grant(route=route, **dict(terms, **kwargs))

    def reply(self, choice="keep", text="stdio"):
        value=dict(action="answer", text=text, next=choice)
        self.f.remote.getresponse.side_effect = lambda: decisions.http.reply(openai_reply(self.f.remote,value))

    def tick(self, *, decide=False, steps=1):
        return self.fleet.tick(["builder"], decide=decide, steps=steps)["builder"]

    def delivery(self, goal):
        with self.a.store() as db:
            item, = ai.deliveries(db, self.a.actor, goal)
            return item

    def evidence(self, objective=OBJECTIVE):
        with self.a.store() as db:
            return ai.measurements(db, self.a.actor, client_expenses.objective_id(objective))

    def paired_offer(self, ceiling):
        self.grant(CHEAP, 1, budget_micros=ceiling)
        self.grant(DEEP, 50, budget_micros=ceiling)
        first = self.a.goal(OBJECTIVE, text=LOG)
        self.reply(DEEP + "/low")
        self.assertEqual(self.a.run(goal=first, route=CHEAP, decide=True)["next"]["route"], DEEP)
        packet = json.loads(self.f.remote.request.call_args.kwargs["body"])
        for secret in ("build-team", KEY, "DECISION_MODEL", "budget_micros"):
            self.assertNotIn(secret, str(packet))
        # Only the actor's own current approved route allowance belongs in
        # its private reasoning guide. Other route/payer totals stay hidden.
        activity=next(x for x in packet["instructions"].splitlines() if x.startswith("Current own local activity: "))
        status,_=json.JSONDecoder().raw_decode(activity.removeprefix("Current own local activity: "))
        self.assertEqual(status["allowance"],{CHEAP:dict(remaining_calls=1000,remaining_micros=ceiling,state="ready")})
        self.assertNotIn("remaining_micros",str(dict(packet,instructions=packet["instructions"].replace(activity,""))))
        flags = json.loads(packet["input"])["affordable_now"]
        self.assertEqual(flags, {CHEAP: 1, DEEP: int(ceiling >= 10000)})
        self.reply()
        return Agent(self.a.path).goal(OBJECTIVE, text=LOG)

    def test_replan_before_paid_decision_and_resume_after_lost_checkpoint(self):
        goal = self.paired_offer(20)
        with patch.object(agent_decisions, "_save", side_effect=OSError("interrupted commit")):
            self.assertEqual(self.tick(decide=True), "check slot")
        self.assertFalse(self.delivery(goal)["delivered"])
        self.assertEqual(self.tick(decide=True), "completed")
        self.assertEqual(self.delivery(goal)["route"], CHEAP)
        self.assertEqual(self.f.remote.request.call_count, 2)
        self.assertEqual(self.tick(decide=True), "idle")
        self.assertEqual(self.a.inspect()["costs"][OBJECTIVE]["attempts"], 2)

    def failed_decision(self, **options):
        goal = self.a.goal(OBJECTIVE, **options)
        failure = model.StepError("confirmed failure", usage=(17, 4))
        with patch.object(agent_models, "complete", side_effect=failure) as send:
            first = self.a.run(goal=goal, route=decisions.LLAMA, decide=True)
            self.assertEqual(first["state"], "failed")
            self.assertEqual(Agent(self.a.path).run(goal=goal, decide=True)["state"], "failed")
            send.assert_called_once()
        self.assertEqual(self.tick(decide=True), "idle")
        Agent(self.a.path).retry(goal)
        self.assertRaises(ValueError, self.a.retry, goal)
        self.assertEqual(self.tick(), "idle")
        self.assertEqual(self.a.run(goal=goal)["state"], "held")
        self.f.llama.request.assert_not_called()
        self.f.remote.request.assert_not_called()
        return goal, first["request_id"]

    def test_failed_decision_retry_after_reopen_preserves_route_and_attempts(self):
        self.grant(CHEAP, 1)
        self.a.prefer(CHEAP)
        goal, original = self.failed_decision(text=LOG)
        reopened = Agent(self.a.path)
        self.assertNotEqual(reopened.inspect()["goals"][0]["request_id"], original)
        self.f.reply("answer", "stdio")
        reply = reopened.run(goal=goal, decide=True)
        self.assertEqual((reply["state"], reply["action"]), ("completed", "answer"))
        self.assertEqual(Agent(self.a.path).run(goal=goal, decide=True), reply)
        self.assertRaises(ValueError, self.a.retry, goal)
        self.f.llama.request.assert_called_once()
        self.f.remote.request.assert_not_called()
        self.assertEqual(self.a.inspect()["costs"][OBJECTIVE]["attempts"], 2)
        with self.a.store() as db:
            attempts = ai.deliveries(db, self.a.actor, goal)
        self.assertEqual([(r["task"], r["delivered"], r["charges"]) for r in attempts],
                         [("decision", False, 1), ("decision", True, 1)])
        self.assertNotEqual(attempts[0]["usage_refs"], attempts[1]["usage_refs"])

    def test_revoked_local_decision_retry_cannot_silently_launch_paid_ordinary(self):
        self.grant(CHEAP, 1)
        self.a.prefer(CHEAP)
        goal, _ = self.failed_decision(text=LOG)
        with self.a.store(write=True) as db:
            ai.revoke(db, self.a.actor, decisions.LLAMA)
        self.assertEqual(self.tick(decide=True), "held")
        self.assertEqual(Agent(self.a.path).run(goal=goal)["state"], "held")
        self.f.remote.request.assert_not_called()
        self.assertEqual(self.a.inspect()["costs"][OBJECTIVE]["attempts"], 1)

    def test_paid_decision_retry_keeps_two_separate_price_receipts(self):
        self.grant(CHEAP, 1, budget_micros=10000)
        goal = self.a.goal(OBJECTIVE, text=LOG)
        failure = model.StepError("confirmed failure", usage=(17, 4))
        with patch.object(agent_models, "complete", side_effect=failure) as send:
            first = self.a.run(goal=goal, route=CHEAP, decide=True)
            self.assertEqual(first["state"], "failed")
            send.assert_called_once()
        Agent(self.a.path).retry(goal)
        second = self.a.inspect()["goals"][0]["request_id"]
        self.reply()
        self.assertEqual(self.tick(decide=True), "completed")
        for _ in range(2):
            with self.a.store(write=True) as db:
                for key, cost in ((first["request_id"], 7), (second, 11)):
                    ai.reconcile(db, self.a.actor, key, now=agent_local.now(), evidence="bill-" + key,
                                 spent_micros=cost)
            self.assertEqual(Agent(self.a.path).run(goal=goal, decide=True)["state"], "completed")
        self.f.remote.request.assert_called_once()
        cost = self.a.inspect()["costs"][OBJECTIVE]
        self.assertEqual((cost["attempts"], cost["reported_micros"]), (2, 18))
        with self.a.store() as db:
            self.assertEqual([x["known_micros"] for x in ai.deliveries(db, self.a.actor, goal)], [7, 11])

    def test_unknown_on_retried_decision_requires_its_own_reconciliation(self):
        goal, original = self.failed_decision(tool="auto", text="Build failed.")
        self.f.llama.getresponse.side_effect = TimeoutError("unknown")
        pending = self.a.run(goal=goal, decide=True)
        self.assertEqual(pending["state"], "unknown")
        request = pending["request_id"]
        self.assertNotEqual(request, original)
        reopened = Agent(self.a.path)
        self.assertEqual(reopened.inspect()["goals"][0]["request_id"], request)
        self.assertRaises(ValueError, reopened.retry, goal)
        self.assertRaisesRegex(ValueError, "Reconcile", reopened.replan, goal, tool="auto")
        for decide in (False, True):
            replay = reopened.run(goal=goal, decide=decide)
            self.assertEqual((replay["state"], replay["request_id"]), ("unknown", request))
        self.f.llama.request.assert_called_once()
        with reopened.store(write=True) as db:
            ai.reconcile(db, reopened.actor, request, evidence="local-run-2", spent_micros=0,
                         now=agent_local.now())
        self.assertEqual(reopened.run(goal=goal, decide=True)["state"], "failed")
        reopened.retry(goal)
        self.assertNotIn(reopened.inspect()["goals"][0]["request_id"], (original, request))
        self.f.reply("answer", "stdio")
        self.assertEqual(self.tick(decide=True), "completed")
        self.assertEqual(self.f.llama.request.call_count, 2)
        self.assertEqual(self.a.inspect()["costs"][OBJECTIVE]["attempts"], 3)

    def test_retried_decision_lost_checkpoint_recovers_without_resending(self):
        goal, _ = self.failed_decision(text=LOG)
        self.f.reply("answer", "stdio")
        with patch.object(agent_decisions, "_save", side_effect=OSError("interrupted commit")):
            self.assertEqual(self.tick(decide=True), "check slot")
        self.assertEqual(self.tick(), "idle")
        self.assertEqual(Agent(self.a.path).run(goal=goal)["state"], "held")
        self.assertEqual(self.tick(decide=True), "completed")
        self.assertEqual(self.tick(decide=True), "idle")
        self.f.llama.request.assert_called_once()
        self.assertEqual(self.a.inspect()["costs"][OBJECTIVE]["attempts"], 2)

    def test_withdrawn_route_and_settled_decision_allow_only_explicit_offline_answer(self):
        self.grant(CHEAP, 1)
        self.a.prefer(CHEAP)
        goal, _ = self.failed_decision(text=LOG)
        self.f.reply("answer", "Uncommitted.", during=self.a.pause)
        self.assertEqual(self.a.run(goal=goal, decide=True)["state"], "interrupted")
        a = Agent(self.a.path)
        a.resume()
        local = agent_models.LOCAL[0]
        self.assertEqual(a.run(goal=goal, route=local)["state"], "held")
        with a.store(write=True) as db:
            ai.revoke(db, a.actor, decisions.LLAMA)
        self.assertEqual(a.run(goal=goal, decide=True, route=CHEAP)["state"], "held")
        self.assertEqual(a.run(goal=goal, route=CHEAP)["state"], "held")
        self.assertEqual(a.run(goal=goal)["state"], "held")
        self.assertEqual(a.run(route=local)["state"], "idle")
        with patch.object(agent_local.Personal, "_save", side_effect=OSError("lost checkpoint")):
            with self.assertRaises(OSError):
                a.run(goal=goal, route=local)
        done = Agent(a.path).run(goal=goal)
        self.assertEqual((done["state"], done["receipt"]["route"]), ("completed", local))
        self.assertIn("stdio", done["text"])
        with a.store() as db:
            self.assertEqual([item["delivered"] for item in ai.deliveries(db, a.actor, goal)],
                             [False, False, True])
        self.f.llama.request.assert_called_once()
        self.f.remote.request.assert_not_called()

    def test_offline_resolution_waits_for_the_price_of_the_unused_decision(self):
        self.grant(CHEAP, 1)
        goal = self.a.goal(OBJECTIVE, text=LOG)
        def respond():
            self.a.pause()
            return decisions.http.reply(openai_reply(self.f.remote,
                dict(action="answer", text="Uncommitted.", next="keep")))
        self.f.remote.getresponse.side_effect = respond
        interrupted = self.a.run(goal=goal, decide=True, route=CHEAP)
        self.assertEqual(interrupted["state"], "interrupted")
        with self.a.store(write=True) as db:
            ai.revoke(db, self.a.actor, CHEAP)
        self.a.resume()
        local = agent_models.LOCAL[0]
        self.assertEqual(self.a.run(goal=goal, route=local)["state"], "held")
        with self.a.store(write=True) as db:
            ai.reconcile(db, self.a.actor, interrupted["request_id"], now=agent_local.now(),
                         evidence="settled-decision", spent_micros=1)
        self.assertEqual(Agent(self.a.path).run(goal=goal, route=local)["state"], "completed")
        self.assertEqual(self.a.inspect()["costs"][OBJECTIVE]["reported_micros"], 1)
        self.f.remote.request.assert_called_once()

    @decisions.ENGINE
    def test_retried_decision_can_still_practice_and_apply(self):
        goal, _ = self.failed_decision(text=LOG, examples=decisions.CASES, exact=True)
        self.f.reply("practice", line=2)
        result = Agent(self.a.path).run(goal=goal, steps=3, decide=True)
        self.assertEqual((result["state"], result["text"]), ("completed", "stdio"))
        self.f.llama.request.assert_called_once()
        self.assertEqual([r["phase"] for r in self.a.inspect()["checkpoints"]],
                         ["failed", "learn", "decision", "tool", "summarize"])

    def test_funded_preference_is_respected(self):
        goal = self.paired_offer(10000)
        self.assertEqual(self.tick(decide=True), "completed")
        self.assertEqual(self.delivery(goal)["route"], DEEP)
        self.assertEqual(self.f.remote.request.call_count, 2)

    def test_ordinary_replan_checks_payer_private_capability_and_effort(self):
        self.grant(DEEP, 50)
        self.grant("openai:other", 1, payer="another-team")
        self.grant("openai:public", 1, private=False)
        self.grant("openai:wrong", 1, efforts=["high"])
        self.a.prefer(DEEP, effort="low")
        goal = self.a.goal(OBJECTIVE, text=LOG)
        with patch.object(agent_models, "complete", return_value=("stdio", (12, 2))) as send:
            self.assertEqual(self.tick(), "held")
            self.grant(CHEAP, 2)
            self.assertEqual(self.a.run(goal=goal, route=DEEP)["state"], "held")
            send.assert_not_called()
            result = Agent(self.a.path).run(goal=goal)
            self.assertEqual(result["receipt"]["route"], CHEAP)
            self.assertIn("Replanned", result["receipt"]["factors"])
            self.assertEqual(self.a.run(goal=goal)["text"], "stdio")
            send.assert_called_once()

    def test_automatic_choice_cannot_increase_original_ceiling_or_call_cap(self):
        self.grant(DEEP, 50, budget_micros=1)
        self.grant(CHEAP, 2, budget_micros=10000)
        self.a.prefer(DEEP)
        goal = self.a.goal(OBJECTIVE, text=LOG)
        with patch.object(agent_models, "complete", return_value=("stdio", (12, 2))) as send:
            self.assertEqual(self.tick(), "held")
            send.assert_not_called()
            self.assertEqual(self.a.run(goal=goal, route=CHEAP)["state"], "completed")
            self.grant(DEEP, 50, calls=1)
            self.a.goal(OBJECTIVE, text=LOG)
            self.assertEqual(self.tick(decide=True), "held")
            send.assert_called_once()

    def test_unresolved_paid_attempt_blocks_other_paid_routes(self):
        self.grant(CHEAP, 1)
        self.grant(DEEP, 50)
        self.a.prefer(DEEP)
        original = self.a.goal(OBJECTIVE, text=LOG)
        self.f.remote.getresponse.side_effect = TimeoutError("lost confirmation")
        self.assertEqual(self.tick(decide=True), "unknown")
        self.assertEqual(self.delivery(original)["route"], CHEAP)
        self.a.goal(OBJECTIVE, text=LOG)
        self.assertEqual(self.tick(decide=True), "held")
        self.assertEqual(self.a.run(goal=original, decide=True)["state"], "unknown")
        self.assertEqual(self.a.run(goal=original, route=cpu.FIRST)["state"], "unknown")
        self.f.remote.request.assert_called_once()

    def test_private_preference_cannot_promote_cpu_to_a_network_model(self):
        self.grant(CHEAP, 1, payer="self")
        self.a.prefer(cpu.FIRST, policy="economy")
        goal = self.a.goal(OBJECTIVE, text=LOG)
        self.assertEqual(self.tick(decide=True), "completed")
        self.assertIn(self.delivery(goal)["route"], agent_models.LOCAL)
        self.f.remote.request.assert_not_called()
        self.f.llama.request.assert_not_called()

    def test_empty_or_last_local_allowance_keeps_only_actionable_metadata(self):
        self.f.reply("answer", "stdio")
        self.a.prefer(decisions.LLAMA)
        self.a.goal(OBJECTIVE, text=LOG)
        self.assertEqual(self.tick(decide=True), "completed")
        first = json.loads(self.f.llama.request.call_args.kwargs["body"])
        self.assertNotIn("affordable_now", str(first))
        self.f.grant(route=decisions.LLAMA, calls=2)
        self.a.goal(OBJECTIVE, text=LOG)
        self.assertEqual(self.tick(decide=True), "completed")
        last = json.loads(self.f.llama.request.call_args.kwargs["body"])
        packet = json.loads(last["messages"][-1]["content"])
        self.assertEqual(packet["last_call_now"], [decisions.LLAMA])
        self.assertEqual(packet["affordable_now"][decisions.LLAMA], 1)
        self.a.goal(OBJECTIVE, text=LOG)
        self.assertEqual(self.tick(decide=True), "held")
        self.assertEqual(self.f.llama.request.call_count, 2)

    def test_withdrawal_before_reservation_reselects_measured_route(self):
        for route, answer in ((CHEAP, "wrong"), (DEEP, "stdio")):
            self.grant(route, 1, budget_micros=10000)
            goal = self.a.goal(OBJECTIVE, text=LOG, evaluation=CHECK)
            self.reply(text=answer)
            self.assertEqual(self.a.run(goal=goal, route=route, decide=True)["state"], "completed")
        self.a.prefer(CHEAP, policy="measured")
        self.reply()
        goal = self.a.goal(OBJECTIVE, text=LOG)
        infer = ai.infer

        def retire(*args, **kwargs):
            self.assertEqual(kwargs["route"], DEEP)
            self.assertTrue(self.a.withdraw_evaluation(CHECK["check_id"]))
            return infer(*args, **kwargs)

        with patch.object(ai, "infer", side_effect=retire):
            self.assertEqual(self.tick(decide=True), "completed")
        self.assertEqual(self.delivery(goal)["route"], CHEAP)
        self.assertEqual(self.f.remote.request.call_count, 3)
        self.assertTrue(all(r["checked"] == 0 for r in self.evidence()))

    def test_changed_brief_cannot_inherit_a_prior_check(self):
        goal = self.a.goal(OBJECTIVE, evaluation=CHECK)
        self.assertEqual(self.tick(), "help")
        self.a.provide(goal, "stdio", question_id=current_question(self.a, goal))
        self.assertEqual(self.tick(), "completed")
        self.assertEqual(self.a.run(goal=goal)["text"], CHECK["expected"])
        self.assertFalse(self.delivery(goal)["checked"])

    @decisions.ENGINE
    def test_planner_does_not_borrow_measured_answer_on_decide(self):
        question, _, brief = cpu.PROMPT.partition("\n")
        self.a.synthesize("crate", decisions.CASES, objective=question)
        for route in agent_models.LOCAL:
            goal = self.a.goal(question, text=brief, evaluation=dict(CHECK, expected=cpu.FULL))
            self.a.run(goal=goal, route=route)
        self.a.prefer(cpu.FIRST, policy="measured")
        goal = self.a.goal(question, tool="crate", **source_ref.record(LOG), exact=True)
        self.assertEqual(self.tick(steps=3, decide=True), "completed")
        self.assertEqual(self.delivery(goal)["route"], cpu.FIRST)

    def test_fleet_observes_only_paired_delivery_at_chosen_effort_and_task(self):
        question, _, brief = cpu.PROMPT.partition("\n")
        for route in agent_models.LOCAL:
            self.a.prefer(route)
            goal = self.a.goal(question, text=brief)
            check = dict(CHECK, expected=cpu.FULL)
            self.assertEqual(self.a.evaluate(goal, **check), CHECK["check_id"])
            self.assertEqual(self.tick(), "completed")
            self.assertEqual(self.a.evaluate(goal, **check), CHECK["check_id"])
            self.assertEqual(self.delivery(goal)["passed"], route == cpu.SECOND)
        self.a.prefer(cpu.FIRST, policy="measured")
        self.a.export(self.f.root / "saved")
        restored = Agent.restore(self.f.root / "clone", self.f.root / "saved")
        with restored.store() as db:
            def choice(**kw):
                return ai.choose(db, restored.actor, objective=client_expenses.objective_id(question), **kw)["route"]
            self.assertEqual(choice(), cpu.SECOND)
            self.assertEqual(choice(effort="medium"), cpu.FIRST)
            self.assertEqual(choice(task="plan"), cpu.FIRST)
        self.assertTrue(self.a.withdraw_evaluation(CHECK["check_id"]))
        self.assertFalse(self.delivery(goal)["checked"])
        self.assertEqual(Agent(self.a.path).run(goal=self.a.goal(question, text=brief))["receipt"]["route"], cpu.FIRST)
        self.assertRaises(ValueError, self.a.evaluate, goal, **check)

    def test_medium_win_does_not_choose_low_effort(self):
        question = "Which builds failed?"
        brief = ("Builds 3 and 4 failed. Retry after cleaning.\n"
                 "Builds 5 and 6 failed. Retry with a new config.")
        check = dict(CHECK, expected="Builds 3 and 4 failed.\nBuilds 5 and 6 failed.")
        for route in agent_models.LOCAL:
            goal = self.a.goal(question, text=brief, evaluation=check)
            self.a.run(goal=goal, route=route, effort="medium")
            self.assertEqual(self.delivery(goal)["passed"], route == cpu.FIRST)
        self.a.prefer(cpu.SECOND, policy="measured", effort="low")
        actual = self.a.run(goal=self.a.goal(question, text=brief))["receipt"]
        self.assertEqual((actual["route"], actual["effort"]), (cpu.SECOND, "low"))
        self.a.prefer(cpu.SECOND, policy="measured", effort="medium")
        answer = self.a.run(goal=self.a.goal(question, text=brief))
        self.assertEqual((answer["receipt"]["route"], answer["text"]), (cpu.FIRST, check["expected"]))

    def test_independent_check_is_immutable_and_hidden(self):
        self.grant(CHEAP, 1)
        goal = self.a.goal(OBJECTIVE, text=LOG)
        for reviewer in (self.a.actor, self.a.identity):
            self.assertRaises(ValueError, self.a.evaluate, goal, **dict(CHECK, reviewer=reviewer))
        check = dict(CHECK, expected="blind reference 237")
        self.a.evaluate(goal, **check)
        self.assertRaises(ValueError, self.a.evaluate, goal, **CHECK)
        self.assertRaises(ValueError, self.a.goal, OBJECTIVE, text="Other task", evaluation=check)
        self.reply()
        self.a.prefer(CHEAP)
        self.assertEqual(self.tick(decide=True), "completed")
        self.assertFalse(self.delivery(goal)["passed"])
        for private in check.values():
            self.assertNotIn(private, str(self.f.remote.request.call_args))
        unreviewed = self.a.goal(OBJECTIVE, text=LOG)
        self.a.run(goal=unreviewed, route=cpu.FIRST)
        self.assertRaises(ValueError, self.a.evaluate, unreviewed, **CHECK)

    @decisions.ENGINE
    def test_exact_tool_result_earns_one_delivery_and_rollback_retires_it(self):
        tool = self.a.synthesize("crate", decisions.CASES, objective=OBJECTIVE)
        goal = self.a.goal(OBJECTIVE, tool="crate", **source_ref.record(LOG), exact=True, evaluation=CHECK)
        self.assertRaises(ValueError, self.a.goal, OBJECTIVE, tool="crate", **source_ref.record(LOG), evaluation=CHECK)
        self.assertEqual(self.tick(steps=3), "completed")
        row = self.delivery(goal)
        self.assertEqual((row["passed"], row["charges"], row["missing_prices"]), (True, 2, 1))
        self.assertEqual(self.evidence()[0]["passed"], 1)
        self.a.rollback_tool(tool["id"], tool["version"], reason="Retire.")
        self.assertEqual(self.evidence()[0]["checked"], 0)
        self.assertEqual(self.delivery(goal)["charges"], 2)

    @decisions.ENGINE
    def test_rollback_retires_a_failed_tool_check_and_keeps_its_charges(self):
        from tests.test_agent_tools import copy_tool, module
        objective = "Repeat the input."
        method = dict(copy_tool(), tests=[dict(input=v, output=v) for v in ("red", "blue")],
                      source=module("(if (i32.eq (local.get 0) (i32.const 5)) (then unreachable)) "
                                    "(memory.copy (i32.const 32768) (i32.const 0) (local.get 0)) (local.get 0)"))
        tool = self.a.author(method, objective=objective)
        self.assertTrue(tool["ok"])
        goal = self.a.goal(objective, tool=method["name"], **source_ref.record("green"), exact=True,
                           evaluation=dict(CHECK, expected="green"))
        self.assertEqual(self.tick(steps=2), "failed")
        failed = self.delivery(goal)
        self.assertEqual((failed["personal_check"], failed["eligible"], failed["charges"]), ("failed", True, 2))
        with self.a.store(write=True) as db:
            client_expenses.settle(db, agent_local.now(), failed["usage_refs"][-1], 7)
        self.a.rollback_tool(tool["id"], tool["version"], reason="Traps on a valid input.")
        retired = self.delivery(goal)
        self.assertEqual((retired["personal_check"], retired["eligible"]), ("inactive", False))
        self.assertEqual((retired["usage_refs"], retired["known_micros"]), (failed["usage_refs"], 7))
        self.assertEqual(self.evidence(objective)[0]["checked"], 0)

    @decisions.ENGINE
    def test_preparation_costs_follow_the_next_model_step_only_once(self):
        goal = self.a.goal(OBJECTIVE, **source_ref.record(LOG), examples=decisions.CASES, exact=True, evaluation=CHECK)
        self.assertEqual(self.tick(), "ready")
        practice = self.delivery(goal)
        self.assertEqual((practice["task"], practice["charges"], practice["checked"]), ("learn", 1, False))
        self.assertEqual(self.tick(steps=3), "completed")
        result = self.delivery(goal)
        self.assertEqual((result["task"], result["charges"], result["passed"]), ("plan", 3, True))
        self.assertEqual(result["usage_refs"].count(practice["usage_refs"][0]), 1)
        self.assertEqual(result["charges"], self.a.inspect()["costs"][OBJECTIVE]["charges"])

    @decisions.ENGINE
    def test_failed_continuation_retains_every_charge_and_has_no_delivery(self):
        self.a.synthesize("crate", decisions.CASES, objective=OBJECTIVE)
        self.grant(CHEAP, 1, budget_micros=10000)
        self.a.prefer(CHEAP)
        goal = self.a.goal(OBJECTIVE, tool="crate", **source_ref.record(LOG), evaluation=CHECK)
        replies = [("Read package", (7, 2)), model.StepError("failed", usage=(5, 2))]
        with patch.object(agent_models, "complete", side_effect=replies) as send:
            self.assertEqual(self.tick(steps=2), "ready")
            self.assertFalse(self.delivery(goal)["delivered"])
            self.assertEqual(self.tick(), "failed")
            self.assertEqual(send.call_count, 2)
        report = self.delivery(goal)
        self.assertEqual(report["missing_prices"], 3)
        with self.a.store(write=True) as db:
            for n, ref in enumerate(report["usage_refs"], start=1):
                if ref.startswith("wasm:"):
                    client_expenses.settle(db, agent_local.now(), ref, n * 100)
                else:
                    request, = db.execute("SELECT request_id FROM agent_model_runs WHERE usage_ref=?", (ref,)).fetchone()
                    ai.reconcile(db, self.a.actor, request, now=agent_local.now(), evidence="bill-" + str(n),
                                 spent_micros=n * 100)
        closed = self.delivery(goal)
        self.assertEqual((closed["charges"], closed["known_micros"], closed["missing_prices"]), (3, 600, 0))
        self.assertEqual((closed["delivered"], closed["passed"]), (False, False))
        item, = self.evidence()
        self.assertEqual((item["attempts"], item["completed"], item["known_micros"]), (1, 0, 600))
        with self.a.store() as db:
            raw, = ai.request_measurements(db, self.a.actor, client_expenses.objective_id(OBJECTIVE))
        self.assertEqual((raw["attempts"], raw["completed"], raw["failed"], raw["known_micros"]), (2, 1, 1, 400))
