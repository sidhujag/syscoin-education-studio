"""A check gets one grade. Its delivery can take several billed attempts."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference as ai, agent_local, agent_models, agent_outcomes, client_expenses, model
from studio.agent import Agent
from tests import test_agent_affordability as paid, test_agent_reply_recovery as peers


OBJECTIVE = client_expenses.objective_id(paid.OBJECTIVE)


class RetryCosts(TestCase):
    def setUp(self):
        self.f = paid.Worker()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.a = self.f.a
        for route in (paid.CHEAP, paid.DEEP):
            self.f.grant(route, 1, budget_micros=10000, efforts=["low", "medium"])

    def goal(self, check=paid.CHECK):
        return self.a.goal(paid.OBJECTIVE, text=paid.LOG, evaluation=check)

    def call(self, goal, *, ms, route=paid.CHEAP, effort="low", fail=False):
        result = model.StepError("Billed failure", usage=(9, 3)) if fail else ("stdio", (9, 3))
        with patch.object(agent_models, "complete", side_effect=[result]), \
             patch.object(ai.time, "monotonic_ns", side_effect=[0, ms * 1000000]):
            response = Agent(self.a.path).run(goal=goal, route=route, effort=effort)
        self.assertEqual(response["state"], "failed" if fail else "completed")

    def settle(self, *amounts):
        with self.a.store(write=True) as db:
            ids = db.execute("SELECT request_id FROM agent_model_runs ORDER BY rowid").fetchall()
            for (request,), amount in zip(ids, amounts, strict=True):
                ai.reconcile(db, self.a.actor, request, evidence="bill-" + request,
                             now=agent_local.now(), spent_micros=amount)

    def score(self, worker, effort="low"):
        with worker.store() as db:
            _, ranked = ai._measurements(db, worker.actor, OBJECTIVE)
            s = ranked[paid.CHEAP, effort, "answer"]
        return tuple(s[k] for k in ("samples", "successes", "charges", "cost", "estimate", "total_ms"))

    def test_one_delivery_uses_all_eligible_time_and_prices_after_reopen(self):
        goal = self.goal()
        self.call(goal, ms=400, fail=True)
        self.a.retry(goal)
        self.call(goal, ms=100)
        self.call(self.goal(), ms=200, route=paid.DEEP)
        self.assertEqual(self.score(self.a), (1, 1, 2, 0, 2, 500))
        self.settle(40, 10, 20)
        self.assertEqual(self.score(self.a), (1, 1, 2, 50, 50, 500))
        self.a.prefer(paid.CHEAP, policy="fast")
        with self.a.store() as db:
            self.assertEqual(ai.choose(db, self.a.actor, objective=OBJECTIVE)["route"], paid.DEEP)
        self.a.prefer(paid.CHEAP, policy="economy")
        with patch.object(agent_models, "complete", return_value=("stdio", (9, 3))):
            result = Agent(self.a.path).run(goal=self.goal(None))
        self.assertEqual(result["receipt"]["route"], paid.DEEP)

    def test_grant_change_discards_response_even_if_billed_after_retry(self):
        def revoked(*args, **kwargs):
            with self.a.store(write=True) as db:
                ai.revoke(db, self.a.actor, paid.CHEAP)
            return "stdio", (9, 3)

        goal = self.goal()
        with patch.object(agent_models, "complete", side_effect=revoked):
            result = self.a.run(goal=goal, route=paid.CHEAP)
        self.assertEqual((result["state"], result["reason"]), ("failed", agent_outcomes.GRANT_CHANGED))
        self.f.grant(paid.CHEAP, 1, budget_micros=10000)
        self.a.retry(goal)
        self.call(goal, ms=10)
        self.settle(40, 10)
        self.assertEqual(self.score(Agent(self.a.path)), (1, 1, 1, 10, 10, 10))
        self.assertEqual(self.f.evidence()[0]["known_micros"], 50)
        archive = self.f.f.root / "archive"
        self.a.export(archive)
        restored = Agent.restore(self.f.f.root / "restored", archive)
        with restored.store() as db:
            receipt = ai.receipt(db, restored.actor, result["request_id"])
            self.assertEqual((receipt["reason"], receipt["cost_micros"]), (agent_outcomes.GRANT_CHANGED, 40))
        failed, = [c for c in restored.inspect()["checkpoints"] if c["phase"] == "failed"]
        self.assertEqual(failed["value"], agent_outcomes.GRANT_CHANGED)
        self.assertEqual(self.score(restored), (1, 1, 1, 10, 10, 10))

    def interrupted_after_refusal(self):
        def refuse(*args, **kwargs):
            with self.a.store(write=True) as db:
                ai.revoke(db, self.a.actor, paid.CHEAP)
            kwargs["before_post"]()

        goal = self.goal()
        with patch.object(agent_models, "complete", side_effect=refuse):
            decision = self.a.run(goal=goal, route=paid.CHEAP, decide=True)
        self.assertEqual(decision["reason"], agent_outcomes.AUTHORIZATION_CHANGED)
        prior, = Agent(self.a.path).inspect()["goals"]
        self.assertEqual((prior["request_id"], prior["reason"]), (decision["request_id"], decision["reason"]))
        self.f.grant(paid.CHEAP, 1, budget_micros=10000)
        self.a.prefer(paid.CHEAP)
        # A separate ordinary run can stop before updating the same goal step.
        def interrupt(*args, **kwargs):
            active, = Agent(self.a.path).inspect()["goals"]
            self.assertEqual(active["state"], "running")
            self.assertNotEqual(active["request_id"], decision["request_id"])
            raise KeyboardInterrupt

        with patch.object(agent_models, "complete", side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.a.run(goal=goal)
        active, = Agent(self.a.path).inspect()["goals"]
        self.assertEqual(active["state"], "unknown")
        self.assertNotEqual(active["reason"], decision["reason"])
        return goal, active["request_id"]

    def test_retry_checkpoints_the_ordinary_receipt_after_a_refused_decision(self):
        goal, request = self.interrupted_after_refusal()
        self.settle(0, 40)
        worker = Agent(self.a.path)
        status, = worker.inspect()["goals"]
        self.assertEqual((status["request_id"], status["state"], status["reason"]),
                         (request, "failed", agent_outcomes.NO_ANSWER))
        self.assertEqual(self.score(worker)[:5], (1, 0, 1, 40, 40))
        worker.retry(goal)
        checkpoint, = worker.inspect()["checkpoints"]
        with worker.store() as db:
            receipt = ai.receipt(db, worker.actor, request)
        self.assertEqual((checkpoint["phase"], checkpoint["value"]), ("failed", agent_outcomes.NO_ANSWER))
        self.assertEqual(checkpoint["receipt"]["usage_ref"], receipt["usage_ref"])
        self.assertNotIn("decision", checkpoint["receipt"])
        self.call(goal, ms=10)
        self.settle(0, 40, 10)
        self.assertEqual(self.score(Agent(self.a.path))[:5], (1, 1, 2, 50, 50))

    def test_reconciled_missing_answer_counts_as_a_failed_attempt(self):
        goal = self.goal()
        with patch.object(agent_models, "complete", side_effect=TimeoutError):
            result = self.a.run(goal=goal, route=paid.CHEAP)
        self.assertEqual(result["state"], "unknown")
        self.settle(40)
        with patch.object(agent_models, "complete") as send:
            failed = Agent(self.a.path).run(goal=goal)
            send.assert_not_called()
        self.assertEqual((failed["state"], failed["reason"]), ("failed", agent_outcomes.NO_ANSWER))
        self.assertEqual(self.score(self.a)[:5], (1, 0, 1, 40, 40))
        self.a.retry(goal)
        self.call(goal, ms=10)
        self.settle(40, 10)
        self.assertEqual(self.score(Agent(self.a.path))[:5], (1, 1, 2, 50, 50))

    def test_answer_after_refused_decision_waits_for_its_own_delivery(self):
        goal, request = self.interrupted_after_refusal()
        worker = Agent(self.a.path)
        for stage in ("interrupted", "receipt"):
            if stage == "receipt":
                with worker.store(write=True) as db:
                    ai.reconcile(db, worker.actor, request, now=agent_local.now(),
                                 evidence="bill-" + request, spent_micros=40, text="stdio")
            with self.subTest(stage=stage):
                status, = worker.inspect()["goals"]
                self.assertEqual(status["request_id"], request)
                self.assertEqual(status["state"], "unknown" if stage == "interrupted" else "held")
                if stage == "receipt":
                    self.assertIn("Run this goal", status["reason"])
                    self.assertEqual(status["result"], "")
                self.assertEqual(status["evaluation"]["personal_check"], "pending")
                self.assertEqual(self.score(worker)[:5], (0, 0, 0, 0, 0))

        self.call(self.goal(), ms=200, route=paid.DEEP)
        self.settle(0, 40, 60)
        worker.prefer(paid.CHEAP, policy="measured")
        with worker.store() as db:
            self.assertEqual(ai.choose(db, worker.actor, objective=OBJECTIVE)["route"], paid.CHEAP)
        with patch.object(agent_models, "complete") as send:
            self.assertEqual(worker.run(goal=goal)["state"], "completed")
            send.assert_not_called()
        self.assertEqual(self.score(worker)[:5], (1, 1, 1, 40, 40))

    def test_local_help_does_not_grade_a_recovered_answer_before_delivery(self):
        question = "Which C header declares printf? Give its name without the extension."
        goal = self.a.goal(question, evaluation=paid.CHECK)
        self.assertEqual(self.a.run(goal=goal)["state"], "help")
        self.a.prefer(paid.CHEAP)
        with patch.object(agent_models, "complete", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.a.run(goal=goal)
        worker = Agent(self.a.path)
        request = worker.inspect()["goals"][0]["request_id"]
        with worker.store(write=True) as db:
            ai.reconcile(db, worker.actor, request, now=agent_local.now(),
                         evidence="bill-" + request, spent_micros=40, text="stdio")
        attempt = self.f.delivery(goal)
        self.assertEqual((attempt["personal_check"], attempt["eligible"]), ("pending", False))

        self.call(self.a.goal(question, evaluation=paid.CHECK), ms=200, route=paid.DEEP)
        self.settle(40, 60)
        worker.prefer(paid.CHEAP, policy="measured")
        with worker.store() as db:
            choice = ai.choose(db, worker.actor, objective=client_expenses.objective_id(question))
        self.assertEqual(choice["route"], paid.CHEAP)
        with patch.object(agent_models, "complete") as send:
            self.assertEqual(worker.run(goal=goal)["text"], "stdio")
            send.assert_not_called()
        self.assertTrue(self.f.delivery(goal)["passed"])

    @paid.decisions.ENGINE
    def test_rejected_model_input_counts_once_even_when_the_chosen_line_exists(self):
        from studio import source_ref
        self.a.synthesize("reader", paid.decisions.CASES, objective=paid.OBJECTIVE)
        header, record = paid.LOG.splitlines()
        cases = ((paid.CHEAP, paid.LOG, header),  # No field for this reader.
                 (paid.CHEAP, record + "\n" + record, record),
                 (paid.CHEAP, "crate[stdio]\n" + record, "crate[stdio]"),
                 (agent_models.LOCAL[0], paid.LOG, record))  # No unique row label for local search.
        for i, (route, brief, line) in enumerate(cases):
            with self.subTest(route=route, brief=brief):
                goal = self.a.goal(paid.OBJECTIVE, tool="reader", text=brief,
                                   selection=source_ref.records(brief),
                                   evaluation=dict(paid.CHECK, check_id=f"record-{i}"))
                with patch.object(agent_models, "complete", return_value=(line, (4, 2))) as send:
                    first = self.a.run(goal=goal, route=route)
                    self.assertEqual(first["state"], "help")
                    worker = Agent(self.a.path)
                    self.assertEqual(worker.run(goal=goal)["state"], "help")
                    send.assert_called_once()
                with worker.store(write=True) as db:
                    cost = 40 if route == paid.CHEAP else 0
                    request = first["request_id"]
                    receipt = ai.reconcile(db, worker.actor, request, now=agent_local.now(),
                                           evidence="bill-" + request, spent_micros=cost)
                    attempt, = ai.deliveries(db, worker.actor, goal)
                self.assertEqual((receipt["state"], receipt["text"]), ("completed", line))
                self.assertEqual((attempt["charges"], attempt["known_micros"]), (1, cost))
                self.assertEqual((attempt["personal_check"], attempt["eligible"]), ("failed", True))
                failed, = (c for c in worker.inspect()["checkpoints"]
                           if c["goal"] == goal and c["phase"] == "failed")
                self.assertEqual(failed["receipt"]["usage_ref"], receipt["usage_ref"])

    def test_decision_requiring_help_is_a_checked_miss(self):
        goal = self.goal()
        self.f.f.reply("clarify", "Which build?")
        result = self.a.run(goal=goal, route=paid.decisions.LLAMA, decide=True)
        self.assertEqual(result["state"], "help")
        attempt = self.f.delivery(goal)
        self.assertEqual((attempt["personal_check"], attempt["eligible"]), ("failed", True))

    def test_withdrawn_private_input_keeps_its_charge_without_a_ranking_sample(self):
        def withdrawn(*args, **kwargs):
            self.a.memory(enabled=False)
            return agent_models.NativeTurn("stdio"), (9, 3)

        self.a.memory(enabled=True, profile="Review the failing package.")
        with patch.object(agent_models, "complete", side_effect=withdrawn) as provider:
            result = self.a.run(goal=self.goal(None), route=paid.CHEAP)
        provider.assert_called_once()
        self.assertIn("remember_reflection", {f["name"] for f in provider.call_args.kwargs["functions"]})
        self.assertEqual(result["state"], "failed")
        self.assertIn("withdrawn", result["reason"])
        self.settle(40)
        self.assertEqual(self.score(Agent(self.a.path)), (0, 0, 0, 0, 0, 0))
        self.assertEqual(self.f.evidence()[0]["known_micros"], 40)

    def test_same_signature_does_not_merge_different_goals_or_efforts(self):
        goal = self.goal()
        self.call(goal, ms=30, fail=True)
        self.a.retry(goal)
        self.call(self.goal(), ms=900)
        self.call(goal, ms=700, effort="medium", fail=True)
        self.a.retry(goal)
        self.call(goal, ms=10, fail=True)
        self.a.retry(goal)
        self.call(goal, ms=5)
        self.settle(30, 900, 700, 10, 5)
        archive = self.f.f.root / "archive"
        self.a.export(archive)
        copy = Agent.restore(self.f.f.root / "copy", archive)
        self.assertNotIn(paid.CHEAP, {item["route"] for item in copy.inspect()["models"]})
        for worker in (self.a, copy):
            self.assertEqual(self.score(worker), (1, 1, 3, 45, 45, 45))
            self.assertEqual(self.score(worker, "medium"), (1, 0, 1, 700, 700, 700))
            self.assertTrue(worker.withdraw_evaluation(paid.CHECK["check_id"]))
            self.assertEqual(self.score(worker), (0, 0, 0, 0, 0, 0))
            with worker.store() as db:
                raw, _ = ai._measurements(db, worker.actor, OBJECTIVE)
                self.assertEqual(sum(row["cost"] for row in raw.values()), 1645)


class Handoffs(peers._Peers, TestCase):
    check = dict(check_id="check", reviewer="reviewer", expected="driver")

    def sample(self, goal):
        worker = self.reopen()
        with worker.store() as db:
            attempts = ai.deliveries(db, worker.actor, goal)
            row, = ai.measurements(db, worker.actor, client_expenses.objective_id(peers.discovery.NAME))
        return ([(r["personal_check"], r["eligible"]) for r in attempts], row["charges"],
                row["ranked_attempts"], row["checked"])

    def test_manual_question_is_neutral_through_received_and_reply(self):
        goal, operation = self.ask(recover=False, evaluation=self.check)
        pending = ([("pending", False)], 1, 0, 0)
        self.assertEqual(self.sample(goal), pending)
        self.agent.sync()
        self.peer.sync()
        self.agent.sync()
        self.assertEqual(self.sample(goal), pending)
        self.answer(operation)
        self.agent.sync()
        self.assertEqual(self.sample(goal), pending)
        self.assertEqual(self.record(goal)["evaluation"]["personal_check"], "pending")
        self.assertEqual(self.reopen().run()["state"], "idle")
        self.t.h.llama.request.assert_called_once()
        self.agent.withdraw_evaluation(self.check["check_id"])
        self.assertEqual(self.sample(goal), ([("withdrawn", False)], 1, 0, 0))

    def test_ungraded_question_is_not_a_failed_delivery(self):
        goal, _ = self.ask()
        self.agent.sync()
        self.peer.sync()
        self.agent.sync()
        self.assertEqual(self.sample(goal), ([("not_requested", False)], 1, 0, 0))

    def test_later_question_does_not_hide_an_actual_failure(self):
        goal = self.t.goal(contacts={"auxpow": peers.QUESTION}, evaluation=self.check)
        with patch.object(agent_models, "complete", side_effect=model.StepError("Failed", usage=(8, 3))):
            self.assertEqual(self.t.decision(goal)["state"], "failed")
        self.agent.retry(goal)
        self.t.h.reply("ask:auxpow")
        self.assertEqual(self.t.decision(goal)["state"], "queued")
        self.assertEqual(self.sample(goal), ([("failed", True), ("pending", False)], 2, 1, 1))
