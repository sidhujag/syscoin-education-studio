"""A local answer's reconciled receipt can settle its reserved challenge."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_models, agent_inference as ai, agent_local, agent_relay, agent_wasm
from tests import portable_review as agent_review
from tests.portable_challenge import Challenge, Problem
from studio.agent_connector import Binding
from studio.agent_volunteer import Volunteer
from studio.agent import Agent
from tests import test_agent_cooperation as fixture, seeded_roster


ANSWER = "Dependency stdio failed."


class _LocalStudio:
    """An empty, non-relaying catalogue for an entirely local answer."""
    def __init__(self, agent):
        self.binding = Binding("local-challenge", agent.actor, agent.identity, 1)

    def session(self, identity):
        if identity != self.binding.identity:
            raise AssertionError("Unexpected device.")
        return self.binding

    def methods(self, binding):
        if binding != self.binding:
            raise AssertionError("Unexpected connection.")
        return []


class LocalChallengeCancellation(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.coordinator = Agent.create(self.home / "judge", "Judge", actor="judge")
        self.worker = Agent.create(self.home / "worker", "Worker", actor="worker")
        self.studio = _LocalStudio(self.worker)
        for name in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(name, side_effect=AssertionError("Offline only.")))

    def reopen(self):
        worker = Agent(self.worker.path)
        worker.connect(self.studio, reconcile=False)
        return Challenge(Agent(self.coordinator.path), "local-cancellation", objective=fixture.OBJECTIVE,
                         problems={"local": Problem(ANSWER, ANSWER, [])},
                         volunteers=[Volunteer(worker, 1)], limit=1)

    def withdraw(self, *, leased=False, dispatched=False):
        # Commit the retirement on a separate opened coordinator store.
        cold = self.reopen()
        active = cold.board.inspect()["active"]
        self.assertEqual(active["state"], "running")
        self.assertTrue(active["method"].startswith("answer:"))
        with self.worker.store() as db:
            row = db.execute("SELECT * FROM goals WHERE id=?", (active["goal"],)).fetchone()
            self.assertEqual(bool(row["lease"]), leased)
            request = agent_local._step(self.worker.identity, row).key
            prior = ai.receipt(db, self.worker.actor, request)
            self.assertEqual(bool(prior), dispatched)
            if dispatched:
                self.assertEqual(prior["state"], "unknown")
            self.assertFalse(db.execute("SELECT 1 FROM checkpoints").fetchone())
        self.assertEqual(cold.board.withdraw(active["operation"], "Withdraw before continuing."),
                         [active["operation"]])
        return request

    def assert_unspent(self):
        with self.worker.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM checkpoints").fetchone())
        cold = self.reopen()
        self.assertIn("withdrawal", cold.board.inspect()["active"])
        # Retiring running work is not a receipt release. Never allocate its
        # remaining reservation to a second request merely because it stopped.
        with patch.object(agent_models, "complete",
                          side_effect=AssertionError("Withdrawn work cannot dispatch.")) as model:
            self.assertEqual(cold.tick()["state"], "held")
            model.assert_not_called()
        self.assertEqual(cold.board.inspect()["available"], 0)

    def test_withdrawal_before_worker_claim_does_not_start_local_answer(self):
        trial = self.reopen()
        run = agent_local.run

        def cancel(*args, **kwargs):
            self.withdraw()
            return run(*args, **kwargs)

        with patch.object(agent_local, "run", side_effect=cancel), \
                patch.object(agent_models, "complete", wraps=agent_models.complete) as model:
            event = trial.tick()
            model.assert_not_called()
            self.assertIn(event["state"], ("route_check", "held"))
        self.assert_unspent()

    def test_withdrawal_after_lease_before_reservation_does_not_start_local_answer(self):
        trial = self.reopen()
        infer = ai.infer

        def cancel(*args, **kwargs):
            self.withdraw(leased=True)
            return infer(*args, **kwargs)

        with patch.object(ai, "infer", side_effect=cancel), \
                patch.object(agent_models, "complete", wraps=agent_models.complete) as model:
            event = trial.tick()
            model.assert_not_called()
            self.assertEqual(event["state"], "held")
        self.assert_unspent()

    def settled(self, *, withdraw=False):
        trial = self.reopen()
        complete = agent_models.complete
        requests = []

        def answer(*args, **kwargs):
            result = complete(*args, **kwargs)
            if withdraw:
                # The original local computation was admitted and completed.
                # Settlement must retain its actual receipt and cost.
                requests.append(self.withdraw(leased=True, dispatched=True))
            return result

        with patch.object(agent_models, "complete", side_effect=answer) as model:
            outcome = trial.tick()
            self.assertEqual(outcome["state"], "withdrawn" if withdraw else "verified")
            self.assertEqual(outcome["calls"], 1)
            model.assert_called_once()
        with self.worker.store() as db:
            row = db.execute("SELECT * FROM goals WHERE id=?", (outcome["goal"],)).fetchone()
            self.assertEqual((row["state"], row["step"]), ("completed", 1))
            receipt, = db.execute("SELECT request_id FROM agent_model_runs").fetchone()
            self.assertEqual(receipt, agent_local._step(
                self.worker.identity, dict(row, step=0, phase="answer")).key)
            if withdraw:
                self.assertEqual(requests, [receipt])
            original = ai.receipt(db, self.worker.actor, receipt)
            self.assertEqual((original["state"], original["text"], original["cost_micros"]),
                             ("completed", ANSWER, 0))
            checkpoint, = db.execute("SELECT phase,step,json_extract(receipt,'$.usage_ref') FROM checkpoints")
            self.assertEqual(tuple(checkpoint), ("answer", 0, original["usage_ref"]))
        cold = self.reopen()
        self.assertIsNone(cold.board.inspect()["active"])
        with patch.object(agent_models, "complete",
                          side_effect=AssertionError("Already settled.")) as model:
            self.assertEqual(cold.tick()["state"], "held" if withdraw else "completed")
            model.assert_not_called()
        with self.worker.store() as db:
            self.assertEqual(ai.receipt(db, self.worker.actor, receipt), original)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0], 1)

    def test_current_local_answer_settles_once(self):
        self.settled()

    def test_withdrawal_after_local_dispatch_keeps_exact_receipt(self):
        self.settled(withdraw=True)


class ChallengeRecovery(TestCase):
    postgres = False

    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.workspace = seeded_roster.init(self)
        self.slots = None
        if self.postgres:
            from tests.pg_fixture import pg_pool
            from studio.agent_cloud import Fleet
            self.slots = Fleet(self.enterContext(pg_pool()), os.urandom(32))
        for transport in ("HTTPConnection", "HTTPSConnection"):
            self.enterContext(patch.object(agent_models, transport, side_effect=AssertionError("Offline only.")))
        self.enterContext(patch.object(agent_review, "inspect_candidate", side_effect=AssertionError("No shared review.")))
        self.enterContext(patch.object(agent_relay, "send", side_effect=AssertionError("No peer action.")))
        fixture.charter(self.home, create=True, workspace=self.workspace, slots=self.slots, include_update=False)

    def reopen(self, *, practice=False):
        original = fixture.charter(self.home, workspace=self.workspace, slots=self.slots, include_update=False)
        person = original.people["auxpow"]
        problems = original.problems if practice else {"local": Problem(ANSWER, ANSWER, [])}
        return Challenge(original.board.coordinator, "local-recovery", objective=fixture.OBJECTIVE,
                         problems=problems, volunteers=[Volunteer(person.agent, 1,
                            person.examples if practice else {})], limit=1)

    def interrupted(self, *, practice=False):
        c = self.reopen(practice=practice)
        with patch.object(agent_models, "complete", side_effect=TimeoutError("Synthetic interrupted local result.")) as model:
            self.assertEqual(c.tick()["state"], "unknown")
            self.assertEqual(self.reopen(practice=practice).tick()["state"], "unknown")
            model.assert_called_once()
        active = c.board.inspect()["active"]
        a = self.reopen(practice=practice).people[active["member"]].agent
        with a.store() as db:
            row = db.execute("SELECT * FROM goals WHERE id=?", (active["goal"],)).fetchone()
            self.assertEqual(row["state"], "unknown")
            request = agent_local._step(a.identity, row).key
            self.assertEqual(ai.receipt(db, a.actor, request)["state"], "unknown")
        return active, a, request

    def settle(self, a, request, text):
        with a.store(write=True) as db:
            return ai.reconcile(db, a.actor, request, now=agent_local.now(),
                                evidence="trusted-local-result", spent_micros=0, text=text)

    def check(self, text):
        active, a, request = self.interrupted()
        receipt = self.settle(a, request, text)
        self.assertEqual(receipt["state"], "completed" if text else "failed")
        self.assertEqual(self.reopen().board.inspect()["active"], active)
        with patch.object(agent_models, "complete", side_effect=AssertionError("Do not repeat original attempt.")) as model:
            if text:
                # The original reconciled call is already committed. Losing
                # its first attempted checkpoint must not cause a second call.
                with patch.object(agent_local.Personal, "finish", side_effect=OSError("Lost local checkpoint")):
                    self.assertEqual(self.reopen().tick()["state"], "held")
            cold = self.reopen()
            result = cold.tick()
            self.assertEqual(result["state"], "verified" if text else "rejected")
            self.assertEqual((result["operation"], result["goal"], result["calls"]),
                             (active["operation"], active["goal"], 1))
            self.assertIsNone(cold.board.inspect()["active"])
            self.assertEqual(cold.board.inspect()["peak_bound"], 1)
            with cold.people[active["member"]].agent.store() as db:
                self.assertEqual(ai.receipt(db, a.actor, request), receipt)
                self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0], 1)
            model.assert_not_called()

    def test_known_completed_local_receipt_releases_original_reservation(self):
        self.check(ANSWER)

    def test_known_failed_local_receipt_releases_original_reservation(self):
        self.check("")

    def test_unrelated_result_cannot_settle_unknown_and_withdrawal_blocks_checkpoint(self):
        active, a, request = self.interrupted()
        # An independent ordinary local goal is not the outstanding receipt.
        own = a.goal("Other local question.", text="Known unrelated result.")
        self.assertEqual(Agent(a.path).run(goal=own, route="local:extractive")["state"], "completed")
        with patch.object(agent_models, "complete", side_effect=AssertionError("No repeated model.")) as model:
            self.assertEqual(self.reopen().tick()["state"], "unknown")
            receipt = self.settle(a, request, ANSWER)
            c = self.reopen()
            c.board.withdraw(active["operation"], "Retired original assignment.")
            self.assertEqual(self.reopen().tick()["state"], "held")
            with a.store() as db:
                self.assertEqual(ai.receipt(db, a.actor, request), receipt)
                self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?", (active["goal"],)).fetchone()[0], "unknown")
                self.assertFalse(db.execute("SELECT 1 FROM checkpoints WHERE goal=?", (active["goal"],)).fetchone())
            self.assertIn("withdrawal", self.reopen().board.inspect()["active"])
            model.assert_not_called()

    def test_another_local_route_cannot_supply_the_original_assignment(self):
        old = agent_local.run
        def different(agent, **options):
            if options["route"] in agent_models.LOCAL:
                options["route"] = next(r for r in agent_models.LOCAL if r != options["route"])
            return old(agent, **options)
        with patch.object(agent_local, "run", side_effect=different):
            active, a, request = self.interrupted()
        receipt = self.settle(a, request, ANSWER)
        self.assertNotEqual(receipt["route"], active["method"].split(":", 2)[2])
        with patch.object(agent_models, "complete", side_effect=AssertionError("No replacement model.")) as model:
            self.assertEqual(self.reopen().tick()["state"], "unknown")
            self.assertEqual(self.reopen().board.inspect()["active"], active)
            with a.store() as db:
                self.assertEqual(ai.receipt(db, a.actor, request), receipt)
                self.assertFalse(db.execute("SELECT 1 FROM checkpoints WHERE goal=?", (active["goal"],)).fetchone())
            model.assert_not_called()

    def test_unknown_practice_remains_unchanged_after_receipt_settlement(self):
        # A practice may lead to a separate shared review. Local answer
        # recovery does not change that workflow.
        active, a, request = self.interrupted(practice=True)
        original = self.reopen(practice=True)
        problem = original.problems["initial"]
        receipt = self.settle(a, request, problem.brief)
        self.assertEqual(receipt["state"], "completed")
        with patch.object(agent_models, "complete", side_effect=AssertionError("No replacement model.")) as model, \
                patch.object(agent_wasm, "run", side_effect=AssertionError("Do not advance the practice.")) as guest:
            self.assertEqual(original.tick()["state"], "unknown")
            guest.assert_not_called()
            model.assert_not_called()
        with a.store() as db:
            self.assertEqual(ai.receipt(db, a.actor, request), receipt)
            self.assertEqual(tuple(db.execute(
                "SELECT state,phase FROM goals WHERE id=?", (active["goal"],)).fetchone()), ("unknown", "plan"))
            self.assertFalse(db.execute("SELECT 1 FROM agent_tool_runs WHERE phase='run'").fetchone())
        self.assertEqual(original.board.inspect()["active"], active)

    def test_stale_recovery_cannot_dispatch_a_siblings_next_local_attempt(self):
        active, a, request = self.interrupted()
        receipt = self.settle(a, request, "")
        self.assertEqual(receipt["state"], "failed")
        original = self.reopen()
        old = agent_local.run
        entered = False

        def overlap(agent, **options):
            nonlocal entered
            if not entered:
                entered = True
                sibling = self.reopen().people[active["member"]].agent
                self.assertEqual(old(sibling, **options)["state"], "failed")
                self.assertEqual(sibling.retry(active["goal"])["state"], "ready")
            return old(agent, **options)

        with patch.object(agent_models, "complete", side_effect=AssertionError("No replacement model.")) as model, \
                patch.object(agent_local, "run", side_effect=overlap):
            self.assertEqual(original.tick()["state"], "ready")
            self.assertTrue(entered)
            model.assert_not_called()
        with a.store() as db:
            self.assertEqual(ai.receipt(db, a.actor, request), receipt)
            self.assertEqual(tuple(db.execute(
                "SELECT state,phase,step FROM goals WHERE id=?", (active["goal"],)).fetchone()), ("ready", "answer", 1))
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0], 1)
        self.assertEqual(original.board.inspect()["active"], active)


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable PostgreSQL.")
class PostgresChallengeRecovery(ChallengeRecovery):
    postgres = True
