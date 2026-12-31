"""Private check histories, coordinator decisions and the attempts that may inform routing."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference as ai, agent_local, agent_models, agent_outcomes, client_expenses, model
from studio import source_ref
from studio.agent import Agent
from tests.portable_challenge import Challenge, Problem
from studio.agent_mission import Mission, Offer
from studio.agent_volunteer import Volunteer
from tests import test_agent_affordability as paid, test_agent_cooperation as team, test_agent_decisions as decisions


QUESTION = "Which build failed?"
TEXT = "Build 2 failed. Check the linker."
ANSWER = "Build 2 failed."
CHECK = dict(check_id="build", reviewer="reviewer", expected=ANSWER)
FIRST, SECOND = agent_models.LOCAL
OBJECTIVE = client_expenses.objective_id(QUESTION)


def scores(agent):
    with agent.store() as db:
        return {(s["route"], s["effort"], s["task"]): s
                for s in ai.measurements(db, agent.actor, OBJECTIVE)}


def totals(row):
    return tuple(row[k] for k in ("attempts", "charges", "ranked_attempts", "ranked_completed", "checked", "passed"))


def selected(agent, **options):
    with agent.store() as db:
        return ai.choose(db, agent.actor, objective=OBJECTIVE, **options)["route"]


def archive(agent, destination):
    agent.export(destination.with_suffix(".json"))
    return Agent.restore(destination, destination.with_suffix(".json"))


class Retry(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.a = Agent.create(self.root / "worker", "Builder", actor="builder")
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Offline only")))

    def failed(self, route=FIRST, **options):
        goal = self.a.goal(QUESTION, text=TEXT, evaluation=CHECK)
        failure = model.StepError("Confirmed failure", usage=(8, 3))
        with patch.object(agent_models, "complete", side_effect=failure):
            self.assertEqual(self.a.run(goal=goal, route=route, **options)["state"], "failed")
        return goal

    def test_queued_and_refused_retry_keep_the_original_comparison_after_restore(self):
        text = ANSWER + " Background detail." * 520
        self.a.prefer(SECOND, effort="low", policy="measured")
        failed = self.a.goal(QUESTION, text=text, evaluation=CHECK)
        self.assertEqual(self.a.run(goal=failed, route=SECOND)["state"], "failed")
        other = self.a.goal(QUESTION, text=text, evaluation=CHECK)
        self.assertEqual(self.a.run(goal=other, route=FIRST)["text"], ANSWER)
        before = scores(self.a)
        self.assertEqual(totals(before[SECOND, "low", "answer"]), (1, 1, 1, 0, 1, 0))
        self.a.retry(failed)
        for worker in (Agent(self.a.path), archive(self.a, self.root / "copy")):
            self.assertEqual(scores(worker), before)
            self.assertEqual(selected(worker), FIRST)
            self.assertEqual(worker.run(goal=failed, route=SECOND, effort="xhigh")["state"], "held")
            self.assertEqual(scores(worker), before)
            self.assertEqual(selected(worker), FIRST)
            self.assertEqual(worker.run(goal=worker.goal(QUESTION, text=text))["text"], ANSWER)

    def test_retries_do_not_fill_the_recent_case_window_and_evict_the_winner(self):
        self.a.prefer(SECOND, policy="measured")
        winner = self.a.goal(QUESTION, text=TEXT, evaluation=CHECK)
        self.assertEqual(self.a.run(goal=winner, route=FIRST)["text"], ANSWER)
        failed = self.failed(SECOND)
        # Even if the pair ages out between attempts, reopening its case
        # must bring the complete comparison back into the window.
        for i in range(2):
            other = self.a.goal(QUESTION, text=f"Build {i} failed.")
            self.assertEqual(self.a.run(goal=other, route=FIRST)["state"], "completed")
        with patch.object(agent_outcomes, "_SAMPLE_LIMIT", 2):
            self.assertEqual(selected(self.a), SECOND)
            for _ in range(3):
                self.a.retry(failed)
                with patch.object(agent_models, "complete", side_effect=model.StepError("Declined", usage=(2, 1))):
                    self.assertEqual(self.a.run(goal=failed, route=SECOND)["state"], "failed")
            self.assertEqual(selected(Agent(self.a.path)), FIRST)
            self.assertEqual(totals(scores(self.a)[SECOND, "low", "answer"]), (4, 4, 1, 0, 1, 0))

    @decisions.ENGINE
    def test_rejected_plan_counts_only_after_the_worker_checks_its_receipt(self):
        from tests.test_agent_tools import copy_tool
        goal = self.a.goal(QUESTION, tool="echo", text="green apple\nred apple", evaluation=CHECK)
        self.assertEqual(self.a.run(goal=goal)["state"], "help")  # No method yet.
        method = dict(copy_tool(), purpose=QUESTION,
                      tests=[dict(input=value, output=value) for value in ("red", "blue")])
        self.assertTrue(self.a.author(method, objective=QUESTION)["ok"])
        plan = (FIRST, "low", "plan")
        infer = ai.infer

        def interrupted(*args, **kwargs):
            infer(*args, **kwargs)
            raise KeyboardInterrupt

        with patch.object(ai, "infer", side_effect=interrupted), \
             patch.object(agent_models, "complete", return_value=("apple", (4, 2))):
            with self.assertRaises(KeyboardInterrupt):
                self.a.run(goal=goal)
        worker = Agent(self.a.path)
        self.assertEqual(totals(scores(worker)[plan]), (1, 1, 0, 0, 0, 0))
        with patch.object(agent_models, "complete") as send:
            for _ in range(2):
                self.assertEqual(worker.run(goal=goal)["state"], "help")
            send.assert_not_called()
        restored = archive(worker, self.root / "copy")
        self.assertEqual(totals(scores(restored)[plan]), (1, 1, 1, 0, 1, 0))
        restored.replan(goal, tool="echo", args="green apple")
        self.assertEqual(totals(scores(restored)[plan]), (1, 1, 0, 0, 0, 0))

    @decisions.ENGINE
    def test_confirmed_summary_failure_counts_before_reopening_the_goal(self):
        self.a.synthesize("reader", decisions.CASES, objective=QUESTION)
        goal = self.a.goal(QUESTION, text=decisions.LOG, tool="reader", **source_ref.record(decisions.LOG),
                           evaluation=dict(CHECK, expected="stdio"))
        self.assertEqual(self.a.run(goal=goal, route=FIRST, steps=2)["state"], "ready")
        with patch.object(agent_models, "complete", side_effect=TimeoutError):
            result = self.a.run(goal=goal, route=FIRST)
        self.assertEqual(result["state"], "unknown")
        plan = (FIRST, "low", "plan")
        self.assertEqual(totals(scores(self.a)[plan]), (1, 3, 0, 0, 0, 0))
        with self.a.store(write=True) as db:
            ai.reconcile(db, self.a.actor, result["request_id"], evidence="summary",
                         now=agent_local.now(), spent_micros=0)
        self.assertEqual(totals(scores(Agent(self.a.path))[plan]), (1, 3, 1, 0, 1, 0))

    @decisions.ENGINE
    def test_failed_continuation_stays_with_planner_when_summary_retried(self):
        method = self.a.synthesize("reader", decisions.CASES, objective=QUESTION)
        goal = self.a.goal(QUESTION, text=decisions.LOG, tool="reader", **source_ref.record(decisions.LOG),
                           evaluation=dict(CHECK, expected="stdio"))
        self.assertEqual(self.a.run(goal=goal, route=FIRST, steps=2)["state"], "ready")
        with patch.object(agent_models, "complete", side_effect=model.StepError("Declined", usage=(2, 1))):
            self.assertEqual(self.a.run(goal=goal, route=FIRST)["state"], "failed")
        self.a.retry(goal)
        agent = Agent(self.a.path)
        plan, summary = (FIRST, "low", "plan"), (FIRST, "low", "summarize")
        self.assertEqual(totals(scores(agent)[plan]), (1, 3, 1, 0, 1, 0))
        self.assertEqual(agent.run(goal=goal, route=FIRST)["text"], "stdio")
        self.assertEqual(totals(scores(agent)[plan]), (1, 3, 1, 0, 1, 0))
        self.assertEqual(totals(scores(agent)[summary]), (1, 1, 1, 1, 1, 1))
        agent.rollback_tool(method["id"], method["version"], reason="Retired.")
        self.assertEqual(totals(scores(agent)[plan]), (1, 3, 0, 0, 0, 0))
        self.assertEqual(totals(scores(agent)[summary]), (1, 1, 0, 0, 0, 0))

    def authorize_fake_provider(self):
        f = paid.Worker()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.grant(paid.CHEAP, 1, budget_micros=10000)
        self.a = f.a
        return f

    def test_decision_input_excludes_pending_withdrawn_and_duplicate_observations(self):
        f = self.authorize_fake_provider()
        f.grant(paid.DEEP, 1, budget_micros=10000)

        def packet(key, *, reserved=False):
            check = dict(CHECK, expected="stdio", check_id=key)
            goal = self.a.goal(QUESTION, text=TEXT, evaluation=check, operation=key, require_route=reserved)
            f.reply()
            result = Agent(self.a.path).run(goal=goal, decide=True, route=paid.CHEAP)
            self.assertEqual(result["state"], "completed")
            body = json.loads(f.f.remote.request.call_args.kwargs["body"])
            return json.loads(body["input"]).get("delivered_results")

        self.assertIsNone(packet("pending", reserved=True))
        self.assertIsNone(packet("first"))
        eligible = {paid.CHEAP + "/low": dict(attempts=1, completed=1, passed=1, checked=1)}
        self.assertEqual(packet("second"), eligible)
        self.assertEqual(packet("third"), eligible)
        for key in ("first", "second", "third"):
            self.a.withdraw_evaluation(key)
        self.assertIsNone(packet("new"))
        self.assertEqual(totals(scores(self.a)[paid.CHEAP, "low", "decision"]), (5, 5, 1, 1, 1, 1))

    def test_decision_retry_uses_the_new_step_and_preserves_both_unpriced_receipts(self):
        a = self.authorize_fake_provider().a
        goal = self.failed(paid.CHEAP, decide=True)
        a.retry(goal)
        row, = scores(Agent(a.path)).values()
        self.assertEqual((row["task"], totals(row)), ("decision", (1, 1, 1, 0, 1, 0)))
        answer = agent_models.NativeTurn(ANSWER)
        with patch.object(agent_models, "complete", return_value=(answer, (8, 2))) as send:
            self.assertEqual(Agent(a.path).run(goal=goal, decide=True)["text"], ANSWER)
            send.assert_called_once()
        row, = scores(a).values()
        self.assertEqual((row["task"], totals(row)), ("decision", (2, 2, 1, 1, 1, 1)))
        self.assertEqual((row["known_micros"], row["missing_prices"]), (None, 2))

    def test_multiple_failed_attempts_then_success_count_once_and_keep_all_charges(self):
        a = self.authorize_fake_provider().a
        goal = self.failed(paid.CHEAP)
        a.retry(goal)
        with patch.object(agent_models, "complete", side_effect=model.StepError("Declined", usage=(3, 2))):
            self.assertEqual(Agent(a.path).run(goal=goal, route=paid.CHEAP)["state"], "failed")
        a.retry(goal)
        self.assertEqual(totals(scores(a)[paid.CHEAP, "low", "answer"]), (2, 2, 1, 0, 1, 0))
        with patch.object(agent_models, "complete", side_effect=TimeoutError):
            self.assertEqual(Agent(a.path).run(goal=goal, route=paid.CHEAP)["state"], "unknown")
        self.assertEqual(totals(scores(a)[paid.CHEAP, "low", "answer"]), (3, 3, 1, 0, 1, 0))
        with a.store(write=True) as db:
            ids = [r[0] for r in db.execute("SELECT request_id FROM agent_model_runs ORDER BY rowid")]
            for price, key in zip((7, 11, 13), ids, strict=True):
                ai.reconcile(db, a.actor, key, now=agent_local.now(), evidence="bill-" + str(price),
                             spent_micros=price, text=ANSWER if price == 13 else "")
        # The receipt alone is not a delivery. Only the matching final checkpoint supersedes.
        self.assertEqual(totals(scores(a)[paid.CHEAP, "low", "answer"]), (3, 3, 1, 0, 1, 0))
        with patch.object(agent_models, "complete") as extra:
            self.assertEqual(Agent(a.path).run(goal=goal)["text"], ANSWER)
            extra.assert_not_called()
        row = scores(a)[paid.CHEAP, "low", "answer"]
        self.assertEqual((totals(row), row["known_micros"]), ((3, 3, 1, 1, 1, 1), 31))
        with a.store() as db:
            attempts = ai.deliveries(db, a.actor, goal)
        self.assertEqual([(r["checked"], r["passed"], r["known_micros"]) for r in attempts],
                         [(True, False, 7), (True, False, 11), (True, True, 13)])
        self.assertTrue(a.withdraw_evaluation(CHECK["check_id"]))
        self.assertEqual(totals(scores(a)[paid.CHEAP, "low", "answer"]), (3, 3, 0, 0, 0, 0))
        clone = archive(a, self.root / "paid-copy")
        self.assertNotIn(paid.CHEAP, {m["route"] for m in clone.inspect()["models"]})
        with clone.store() as db:
            receipts = ai.deliveries(db, clone.actor, goal)
        self.assertEqual([r["known_micros"] for r in receipts], [7, 11, 13])
        self.assertTrue(all(r["personal_check"] == "withdrawn" for r in receipts))

    def test_new_goals_cannot_replace_the_original_miss_but_its_own_success_can(self):
        goal = self.failed()
        self.a.retry(goal)
        for key in ("build", "another-id"):
            duplicate = self.a.goal(QUESTION, text=TEXT, evaluation=dict(CHECK, check_id=key))
            self.assertEqual(self.a.run(goal=duplicate, route=FIRST)["text"], ANSWER)
        self.assertEqual(totals(scores(self.a)[FIRST, "low", "answer"]), (3, 3, 1, 0, 1, 0))
        self.assertEqual(self.a.run(goal=goal, route=FIRST)["text"], ANSWER)
        restored = archive(self.a, self.root / "copy")
        self.assertEqual(totals(scores(restored)[FIRST, "low", "answer"]), (4, 4, 1, 1, 1, 1))
        for key in ("build", "another-id"):
            restored.withdraw_evaluation(key)
        self.assertEqual(totals(scores(restored)[FIRST, "low", "answer"]), (4, 4, 0, 0, 0, 0))

    def test_wrong_answer_does_not_improve_a_check_or_its_delivery_tiebreaker(self):
        goal = self.failed(SECOND)
        self.a.retry(goal)
        self.assertEqual(self.a.run(goal=goal, route=SECOND)["text"], TEXT)
        row = scores(self.a)[SECOND, "low", "answer"]
        self.assertEqual((row["completed"], totals(row)), (1, (2, 2, 1, 0, 1, 0)))

    def test_another_route_and_effort_do_not_replace_the_original_attempt(self):
        self.a.prefer(SECOND, policy="measured", effort="low")
        goal = self.failed(SECOND)
        self.a.retry(goal)
        self.assertEqual(self.a.run(goal=goal, route=FIRST, effort="medium")["state"], "completed")
        rows = scores(self.a)
        self.assertEqual(totals(rows[SECOND, "low", "answer"]), (1, 1, 1, 0, 1, 0))
        self.assertEqual(totals(rows[FIRST, "medium", "answer"]), (1, 1, 1, 1, 1, 1))
        self.assertEqual(selected(self.a), SECOND)
        self.assertEqual(selected(self.a, task="plan"), SECOND)

    def test_default_efforts_and_raw_benchmarks_on_different_tasks_cannot_mix(self):
        self.a.prefer(SECOND, policy="measured")
        with self.a.store(write=True) as db:
            ai.grant(db, self.a.actor, route=FIRST, efforts=["medium"])
            ai.benchmark(db, self.a.actor, objective=OBJECTIVE, prompt=QUESTION + "\n" + TEXT,
                         **CHECK)
        from studio.agent_store import database
        with database(self.a.path, detached=True) as db:
            for name, route, kind in (("helper", FIRST, "helper"), ("first", FIRST, "ordinary"),
                                      ("second", SECOND, "ordinary")):
                result = ai.infer(db, self.a.actor, QUESTION + "\n" + TEXT, objective=OBJECTIVE,
                                  request_id=name, route=route, now=20, kind=kind, check_id=CHECK["check_id"])
                self.assertEqual(result["state"], "completed")
        self.assertEqual(selected(self.a), SECOND)
        rows = scores(self.a)
        self.assertEqual(set(rows), {(FIRST, "medium", "helper"), (FIRST, "medium", "answer"),
                                     (SECOND, "low", "answer")})
        self.assertEqual((rows[FIRST, "medium", "answer"]["passed"], rows[SECOND, "low", "answer"]["passed"]),
                         (1, 0))
        self.a.withdraw_evaluation(CHECK["check_id"])
        clone = archive(self.a, self.root / "copy")
        self.assertTrue(all(totals(s) == (1, 1, 0, 0, 0, 0) for s in scores(clone).values()))


class Delayed:
    version = "build-1"
    result = None

    def verify(self, case, answer, *, operation):
        if self.result is None:
            raise OSError("Verification pending")
        return {"passed": self.result}


class Witness(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        from tests import seeded_roster
        self.workspace=seeded_roster.init(self)
        self.witness = Delayed()
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Offline only")))
        self.study = self.reopen(create=True)
        self.worker = self.study.people["auxpow"].agent
        self.assertEqual(self.study.tick()["state"], "held")
        self.job = self.study.board.inspect()["active"]
        self.costs = self.worker.inspect()["costs"]

    def reopen(self, **options):
        original = team.charter(self.root, workspace=self.workspace, include_update=False, **options)
        volunteer = Volunteer(original.people["auxpow"].agent, 1)
        return Challenge(original.board.coordinator, "direct", objective=QUESTION,
                         problems={"one": Problem(TEXT, ANSWER)}, volunteers=[volunteer],
                         limit=1, witness=self.witness)

    def status(self, award, *, personal="passed", worker=None):
        worker = worker or Agent(self.worker.path)
        goal, = worker.inspect()["goals"]
        active = award == "verified" and personal == "passed"
        self.assertEqual(goal["evaluation"], dict(personal_check=personal, shared_award=award, eligible=active))
        self.assertEqual(totals(scores(worker)[FIRST, "low", "answer"]),
                         (1, 1, 1, 1, 1, 1) if active else (1, 1, 0, 0, 0, 0))
        with worker.store() as db:
            best = Volunteer(worker, 1)._routes(db, QUESTION, "answer")[0]
        self.assertEqual(best[0], 2/3 if active else 0.5)
        self.assertEqual(worker.inspect()["costs"], self.costs)

    def test_delayed_verification_and_withdrawal_only_change_the_active_award(self):
        self.status("pending")
        self.status("pending", worker=archive(self.worker, self.root / "pending"))
        self.witness.result = True
        self.assertEqual(self.reopen().tick()["state"], "verified")
        self.assertEqual(self.reopen().tick()["state"], "completed")
        self.status("verified")
        self.status("verified", worker=archive(self.worker, self.root / "verified"))
        self.reopen().withdraw(self.job["operation"], "Retired check")
        self.status("withdrawn", personal="withdrawn")
        self.assertEqual(self.reopen().tick()["state"], "held")
        self.status("withdrawn", personal="withdrawn", worker=archive(self.worker, self.root / "withdrawn"))

    def test_rejected_exact_match_is_personal_only_and_no_faster_or_cheaper(self):
        self.status("pending")
        for policy in ("economy", "fast"):
            self.worker.prefer(SECOND, policy=policy)
            self.assertEqual(selected(self.worker), SECOND)
        self.witness.result = False
        self.assertEqual(self.reopen().tick()["state"], "rejected")
        self.status("rejected")
        self.assertEqual(selected(self.worker), SECOND)
        self.assertEqual(self.reopen().tick()["state"], "held")
        self.status("rejected", worker=archive(self.worker, self.root / "rejected"))

    def test_private_withdrawal_does_not_claim_to_change_the_shared_award(self):
        self.witness.result = True
        self.assertEqual(self.reopen().tick()["state"], "verified")
        self.worker.withdraw_evaluation(self.job["operation"])
        self.assertEqual(self.reopen().tick()["state"], "completed")
        self.status("verified", personal="withdrawn")
        self.assertEqual(self.study.board.inspect()["missing"], [])

    def test_lost_commit_and_replay_do_not_repeat_a_witness_or_revive_withdrawal(self):
        self.witness.result = True
        with patch.object(agent_outcomes, "record_award", side_effect=OSError("Lost private update")):
            self.assertEqual(self.reopen().tick()["state"], "held")
        self.status("pending")
        saved, = self.study.board.inspect()["jobs"]
        self.assertEqual(saved["state"], "verified")
        with patch.object(self.witness, "verify", side_effect=AssertionError("Already committed")):
            self.assertEqual(self.reopen().tick()["state"], "completed")
        self.status("verified")
        self.reopen().withdraw(saved["operation"], "Withdraw original decision")
        with self.worker.store(write=True) as db:
            agent_outcomes.record_award(db, self.worker.actor, saved)
        self.status("withdrawn", personal="withdrawn")

    def test_old_snapshot_without_decisions_waits_for_exact_attempt(self):
        self.witness.result = True
        saved = self.reopen().tick()
        self.assertEqual(saved["state"], "verified")
        # The older export has the reservation and personal comparison but
        # no award table. A mismatched attempt cannot supply the missing proof.
        with self.worker.store(write=True) as db:
            db.execute("DROP TABLE agent_model_awards")
        old = archive(self.worker, self.root / "legacy")
        self.status("pending", worker=old)
        wrong = json.loads(json.dumps(saved))
        wrong["trace"]["attempts"][0]["usage_refs"] = ["different-attempt"]
        with old.store(write=True) as db:
            agent_outcomes.record_award(db, old.actor, wrong)
        self.status("pending", worker=old)
        self.assertEqual(self.reopen().tick()["state"], "completed")
        self.status("verified")

    def test_same_method_different_objective_cannot_inherit_a_prior_score(self):
        self.witness.result = True
        self.assertEqual(self.reopen().tick()["state"], "verified")
        for key, objective, expected in (("same", QUESTION, 1), ("different", "Which job passed?", 0)):
            board = Mission(self.study.board.coordinator, key)
            need = self.job["need"]
            plan = board.start(objective, goals=[need], limit=1, participants={"auxpow": [need]},
                               reviewers={"coordinator": [need]})
            offer = Offer("auxpow", need, self.job["method"], 1, "Repeat the original approach.")
            self.assertEqual(board.select([offer], version=plan["version"])["prior_score"], expected)
