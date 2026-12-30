"""Real signed worker turns with local model, price and elapsed-time fixtures."""
import os
import time
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference as ai, agent_models, agent_outcomes, agent_store, cloud_usage, model
from studio.agent import Agent
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_app_turn as apps, test_agent_resource_turn as resources


FAST, CHEAP = "openai:quick", "openai:small"


def scores(agent):
    with Agent(agent.path).store() as db:
        objective, = db.execute("SELECT DISTINCT objective FROM agent_model_runs").fetchone()
        return {(r["route"], r["effort"]): r for r in ai.measurements(db, agent.actor, objective)}


def totals(score):
    return tuple(score[k] for k in ("task", "attempts", "charges", "known_micros",
                                    "ranked_attempts", "ranked_completed"))


class Routing(TestCase):
    def setUp(self):
        self.f = setup_fixture(self, apps.AppTurn())
        self.agent = self.f.agent
        self.enterContext(patch.dict(os.environ, TEST_MAIL_MODEL="synthetic-local-fixture-only"))
        for route in (FAST, CHEAP):
            self.grant(route)
        self.elapsed = 0
        clock = self.enterContext(patch.object(ai, "time", wraps=time))
        clock.monotonic_ns.side_effect = lambda: self.elapsed

        def simulate(route, *args, **kw):
            text, usage = self.f.model(route, *args, **kw)
            self.elapsed += (2 if route == FAST else 12) * 1_000_000
            return text, cloud_usage.Usage(usage, {}, cost_micros=40 if route == FAST else 10)

        self.provider = self.enterContext(patch.object(agent_models, "complete", side_effect=simulate))

    def grant(self, route, **overrides):
        with self.agent.store(write=True) as db:
            opts = dict(payer="demo", calls=50, private=True, efforts=["low", "high"], budget_micros=100000,
                        input_rate=5, output_rate=5)
            ai.grant(db, self.agent.actor, route=route, key_env="TEST_MAIL_MODEL", **dict(opts, **overrides))

    def turn(self, route, policy, steps):
        self.agent.prefer(route, effort="low", policy=policy)
        if steps == 4:
            self.f.start()
        else:
            self.f.ask()
            self.f.inputs = [("worklog", "")] * (steps-1) + [("answer", "Checked.")]
        self.f.ready(steps-1)
        self.assertEqual(self.f.wake(), "completed")
        return [c.args[0] for c in self.provider.call_args_list[-steps:]]

    def test_app_economy_uses_all_four_charges_and_ignores_planning(self):
        for route in (FAST, CHEAP):
            self.assertEqual(self.turn(route, "fixed", 4), [route]*4)
        observed = scores(self.agent)
        for route, cost in ((FAST, 160), (CHEAP, 40)):
            self.assertEqual(totals(observed[route, "low"]), ("answer", 1, 4, cost, 1, 1))
        self.assertEqual(self.turn(FAST, "economy", 4), [CHEAP]*4)
        with self.agent.store() as db:
            objective, = db.execute("SELECT DISTINCT objective FROM agent_model_runs").fetchone()
            self.assertEqual(ai.choose(db, self.agent.actor, objective=objective, for_decision=True,
                                       context="private")["route"], FAST)
        self.assertEqual(len(self.f.answers()), 3)

    def test_fast_counts_each_direct_or_worklog_reply_once(self):
        for route in (CHEAP, FAST):
            for steps in (1, 2):
                self.assertEqual(self.turn(route, "fixed", steps), [route]*steps)
        for route, price, ms in ((FAST, 120, 3), (CHEAP, 30, 18)):
            entry = scores(self.agent)[route, "low"]
            self.assertEqual(totals(entry), ("answer", 2, 3, price, 2, 2))
            self.assertEqual(entry["mean_ms"], ms)
        self.assertEqual(self.turn(CHEAP, "fast", 2), [FAST, FAST])

    def priced_history(self, ceiling):
        self.grant(CHEAP, budget_micros=ceiling)
        for route in (CHEAP, FAST, FAST, FAST):
            self.assertEqual(self.turn(route, "fixed", 1), [route])
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT sum(cost) FROM agent_model_runs").fetchone()[0], 130)
        self.agent.prefer(FAST, effort="low", policy="economy")

    def test_alternative_must_afford_the_entire_first_message(self):
        self.priced_history(131)
        self.agent.remember("Use a concise answer on this project.")
        self.assertEqual(self.turn(FAST, "economy", 1), [FAST])
        self.assertEqual(self.provider.call_count, 5)
        self.assertEqual(len(self.f.answers()), 5)

    def test_exhausted_alternative_does_not_strand_the_message(self):
        self.priced_history(130)
        self.assertEqual(self.turn(FAST, "economy", 1), [FAST])
        self.assertEqual(self.provider.call_count, 5)

    def test_saved_speed_preference_cannot_pin_an_unaffordable_first_call(self):
        rates = ((FAST, 12), (CHEAP, 1))
        for route, price in rates:
            self.grant(route, input_rate=price, output_rate=price)
            self.assertEqual(self.turn(route, "fixed", 1), [route])
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT sum(cost) FROM agent_model_runs").fetchone()[0], 50)
        # Price the next turn against the same 30 remaining micros, independently
        # of the cost of the two requests that established the speed history.
        for route, price in rates:
            self.grant(route, input_rate=price, output_rate=price, budget_micros=80)
        self.assertEqual(self.turn(FAST, "fast", 1), [CHEAP])
        self.assertEqual(self.f.wake(), "idle")
        self.assertEqual(self.provider.call_count, 3)
        self.assertEqual(len(self.f.answers()), 3)

    def test_unpriced_default_effort_is_preserved_on_cheaper_route(self):
        self.grant(FAST, input_rate=100, output_rate=100, budget_micros=50)
        self.grant(CHEAP, input_rate=1, output_rate=1, budget_micros=50, efforts=["high", "low"])
        self.agent.prefer(FAST, policy="fixed")
        self.f.ask()
        self.f.inputs = [("answer", "Checked.")]
        self.assertEqual([self.f.wake(), self.f.wake()], ["completed", "idle"])
        call, = self.provider.call_args_list
        self.assertEqual((call.args[0], call.kwargs["effort"]), (CHEAP, "low"))

    def test_no_eligible_route_leaves_the_message_unspent(self):
        self.priced_history(131)
        self.grant(FAST, budget_micros=131)
        self.f.ask()
        self.f.inputs = [("answer", "Checked.")]
        for _ in range(2):
            self.assertEqual(self.f.wake(), "held")
        self.assertEqual(self.provider.call_count, 4)
        self.assertEqual(len(self.f.answers()), 4)
        self.grant(FAST)
        self.assertEqual(self.f.wake(), "completed")
        self.assertEqual(self.provider.call_args.args[0], FAST)
        self.assertEqual(self.provider.call_count, 5)

    def test_only_compatible_approved_models_can_win(self):
        for route in (FAST, CHEAP):
            self.turn(route, "fixed", 1)
        for change in (dict(private=False), dict(payer="other"), dict(efforts=["high"]), dict(calls=100)):
            self.grant(CHEAP, **change)
            self.assertEqual(self.turn(FAST, "economy", 1), [FAST])
        self.grant(CHEAP)
        self.assertEqual(self.turn(FAST, "economy", 1), [CHEAP])

    def test_cold_resume_keeps_original_effort_and_retries_only_the_delivery(self):
        self.agent.prefer(FAST, effort="high")
        self.f.ask()
        self.f.inputs = [("worklog", ""), ("answer", "Checked.")]
        self.f.ready(1)
        Agent(self.agent.path).prefer(CHEAP, effort="low")

        def lose(request):
            if request["action"] == "deliver":
                raise TimeoutError
            return self.f.f.exchange(request)

        self.assertEqual(self.f.wake(send=lose), "check slot")
        self.assertEqual(totals(scores(self.agent)[FAST, "high"]), ("answer", 1, 2, 80, 0, 0))
        self.assertEqual(self.f.wake(), "completed")
        self.assertEqual(self.f.wake(), "idle")
        self.assertEqual(totals(scores(self.agent)[FAST, "high"]), ("answer", 1, 2, 80, 1, 1))
        self.assertEqual([(c.args[0], c.kwargs["effort"]) for c in self.provider.call_args_list],
                         [(FAST, "high")]*2)
        self.assertEqual(self.f.answers(), ["Checked."])

    def test_billed_lookup_failure_then_fresh_question_keeps_both_costs(self):
        self.agent.prefer(FAST)
        self.f.ask()
        self.f.inputs = [("worklog", "")]
        self.f.ready(1)
        usage = cloud_usage.Usage((4, 1), {}, cost_micros=7)
        with patch.object(agent_models, "complete", side_effect=model.StepError("Declined", usage=usage)):
            self.assertEqual(self.f.wake(), "failed")
        self.assertEqual(totals(scores(self.agent)[FAST, "low"]), ("answer", 1, 2, 47, 1, 0))
        self.assertEqual(self.turn(FAST, "fixed", 1), [FAST])
        self.assertEqual(totals(scores(self.agent)[FAST, "low"]), ("answer", 2, 3, 87, 2, 1))

    def test_interruption_before_first_dispatch_pins_original_payer_and_effort(self):
        self.agent.prefer(FAST, effort="high")
        self.f.ask()
        self.f.inputs = [("answer", "Ready.")]
        with patch.object(ai, "infer", side_effect=OSError("Interrupted before reservation")):
            self.assertEqual(self.f.wake(), "check slot")
        self.provider.assert_not_called()
        self.grant(CHEAP, payer="different")
        self.agent.prefer(CHEAP, effort="low")
        self.assertEqual(self.f.wake(), "completed")
        with self.agent.store() as db:
            row, = db.execute("SELECT route,effort,payer,cost FROM agent_model_runs")
        self.assertEqual(tuple(row), (FAST, "high", "demo", 40))

    def test_lost_direct_ack_is_neutral_until_after_cold_reconciliation(self):
        self.agent.prefer(CHEAP)
        self.f.ask()
        self.f.inputs = [("answer", "Ready.")]

        def lost(request):
            response = self.f.f.exchange(request)
            if request["action"] == "deliver":
                raise TimeoutError
            return response

        self.assertEqual(self.f.wake(send=lost), "check slot")
        self.assertEqual(totals(scores(self.agent)[CHEAP, "low"]), ("answer", 1, 1, 10, 0, 0))
        self.assertEqual(self.f.wake(), "idle")
        self.assertEqual(totals(scores(self.agent)[CHEAP, "low"]), ("answer", 1, 1, 10, 1, 1))
        self.assertEqual(self.f.answers(), ["Ready."])
        self.provider.assert_called_once()

    def test_unstructured_engine_cannot_win_the_structured_reply(self):
        self.turn(FAST, "fixed", 1)
        local = agent_models.LOCAL[0]
        with self.agent.store(write=True) as db:
            ai.grant(db, self.agent.actor, route=local, private=True, payer="demo", calls=50)
            objective, = db.execute("SELECT DISTINCT objective FROM agent_model_runs").fetchone()
        with patch.object(agent_models, "complete", return_value=("Plain answer", (3, 1))), \
                agent_store.database(self.agent.path, detached=True) as db:
            result = ai.infer(db, self.agent.actor, "Answer", objective=objective, route=local, context="private",
                              now=int(time.time()), request_id="unstructured")
        self.assertEqual(result["state"], "completed")
        self.agent.prefer(FAST, policy="economy")
        with self.agent.store() as db:
            self.assertEqual(ai.choose(db, self.agent.actor, objective=objective, context="private")["route"], local)
        self.assertEqual(self.turn(FAST, "economy", 1), [FAST])

    def test_replacing_the_original_grant_holds_an_incomplete_app_turn(self):
        self.agent.prefer(CHEAP, effort="low")
        self.f.start()
        self.f.ready(1)
        self.grant(CHEAP)
        self.agent.prefer(FAST)
        self.assertEqual(self.f.wake(), "held")
        self.provider.assert_called_once()
        self.assertEqual(totals(scores(self.agent)[CHEAP, "low"]), ("answer", 1, 1, 10, 0, 0))


class RoutingFixtureLifetime(TestCase):
    def test_reporter_finishes_before_borrowed_workspace_closes(self):
        # The worker's ordinary finish is deliberately best-effort. Hold
        # its actual reporter until the fixture drains it, rather than
        # relying on a scheduler delay or allowing it to race schema DROP.
        from contextlib import contextmanager
        from threading import Event, Thread, current_thread
        from unittest import TestResult
        from studio import agent_activity
        from tests import native_pg_fixture

        started, release, dispatched = Event(), Event(), Event()
        reporters, closing = [], []
        send = agent_activity._Reporter.send
        workspace = native_pg_fixture.native_workspace
        join = Thread.join

        def held(reporter):
            reporters.append(current_thread())
            started.set()
            if release.wait(10):
                dispatched.set()
                send(reporter)

        def join_reporter(thread, timeout=None):
            # The normal worker's 0.1-second join must not release the
            # report. The fixture's bounded drain owns completion.
            if thread in reporters and (timeout is None or timeout > .1):
                release.set()
            return join(thread, timeout)

        @contextmanager
        def observed(*args, **kwargs):
            with workspace(*args, **kwargs) as ws:
                try:
                    yield ws
                finally:
                    closing.append(tuple(t.is_alive() for t in reporters))
                    release.set()

        class Owner(Routing):
            def runTest(self):
                self.assertEqual(self.turn(FAST, "fixed", 1), [FAST])
                self.assertTrue(started.wait(2))
                self.assertEqual(len(reporters), 1)
                self.assertTrue(reporters[0].is_alive())
                self.assertFalse(release.is_set())

        try:
            with patch.object(agent_activity._Reporter, "send", held), \
                    patch.object(Thread, "join", join_reporter), \
                    patch.object(native_pg_fixture, "native_workspace", observed):
                result = Owner().run(TestResult())
                self.assertTrue(result.wasSuccessful(), result.errors + result.failures)
                self.assertEqual(closing, [(False,)])
                self.assertTrue(dispatched.is_set(), "Reporter delay expired before actual send")
        finally:
            release.set()
            for reporter in reporters:
                join(reporter, 5)
        self.assertEqual(len(reporters), 1)
        self.assertFalse(reporters[0].is_alive())


class Handoff(TestCase):
    def test_waiting_resource_after_lookup_is_neutral_until_signed_ack(self):
        f = resources.Resources()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.h.sweep()
        f.read = "worklog"
        f.ask("Check work and available capacity.")
        agent = f.f.agent
        with patch.object(agent_outcomes, "_SAMPLE_LIMIT", 1):
            for state in ("ready", "ready", "waiting", "waiting"):
                self.assertEqual(f.wake(), state)
            prior, = scores(agent).values()
            self.assertEqual(totals(prior), ("answer", 1, 3, 0, 0, 0))
            self.assertEqual(f.h.sweep(), "completed")
            self.assertEqual(f.wake(), "completed")
            self.assertEqual(f.wake(), "idle")
            final, = scores(agent).values()
            self.assertEqual(totals(final), ("answer", 1, 4, 0, 1, 1))
            self.assertEqual(len(f.answers()), 1)

    def test_late_resource_report_recovers_every_charge_after_other_signed_answers(self):
        f = resources.Resources()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.h.sweep()
        f.read = "worklog"
        f.ask("Check capacity.\nRequest the full report.")
        self.assertEqual([f.wake() for _ in range(3)], ["ready", "ready", "waiting"])
        with patch.object(agent_outcomes, "_SAMPLE_LIMIT", 1):
            f.model.side_effect = None
            f.model.return_value = agent_models.NativeTurn("Checking."), (1, 1)
            for i in range(3):
                f.ask(f"Check capacity.\nQuick update number {i}?")
                self.assertEqual(f.wake(), "completed")
            latest, = scores(f.f.agent).values()
            self.assertEqual(totals(latest), ("answer", 1, 1, 0, 1, 1))
            f.model.side_effect = f.model_answer
            self.assertEqual(f.h.sweep(), "completed")
            self.assertEqual(f.wake(), "completed")
            report, = scores(f.f.agent).values()
            self.assertEqual(totals(report), ("answer", 1, 4, 0, 1, 1))
        full, = scores(f.f.agent).values()
        self.assertEqual(totals(full), ("answer", 4, 7, 0, 4, 4))

    def test_report_window_skips_invalid_proposals(self):
        import sqlite3
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        ai.install(db)

        def save(request, proposed=None):
            db.execute("""INSERT INTO agent_model_runs(actor,objective,request_id,usage_ref,
                scope,kind,state,cost,proposed) VALUES('worker','task',?,?,'private','ordinary','completed',1,?)""",
                (request, request, proposed))

        reports = []
        for i in range(5):
            stamp = agent_store.digest(i)
            request = "mail-answer:" + stamp
            save("mail-choose:" + stamp)
            save(request,agent_store.encode(dict(operation="action-"+agent_store.digest(request))))
            reports.append("mail-result-" + agent_store.digest(request))
        # Current model-ledger expression indexes reject non-JSON on entry.
        # A well-formed irrelevant proposal still cannot become a report.
        with self.assertRaisesRegex(sqlite3.OperationalError,"malformed JSON"):
            save("mail-tool:"+agent_store.digest("invalid"),"{")
        save("mail-tool:"+agent_store.digest("unrelated"),'{"action":"unrelated"}')
        for request in reversed(reports):
            save(request)
        with patch.object(agent_outcomes, "_SAMPLE_LIMIT", 2):
            turns = list(agent_outcomes.attempts(db, "worker", "task"))
            self.assertEqual([len(a.costs) for _, a in turns], [3, 3])
            self.assertTrue(all(a.delivered for _,a in turns))
            self.assertEqual(len(agent_outcomes._mail_reports(db, "worker", "task")), 2)
