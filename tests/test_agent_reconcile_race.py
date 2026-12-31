"""A raw SQLite import can race a worker or another trusted importer."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference as ai, agent_local, agent_models, agent_outcomes, client_expenses
from studio.agent import Agent


class ReconcileRace(TestCase):
    route = "openai:deep"
    objective = "Review the build"

    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline only.")))
        self.enterContext(patch.dict(os.environ, {"DECISION_MODEL": "synthetic-choice-test-key"}))
        path = Path(self.enterContext(TemporaryDirectory())) / "worker"
        self.a = Agent.create(path, "Tester")
        self.grant()
        self.goal = self.a.goal(self.objective, text="A failing step.",
                                evaluation=dict(expected="stdio", reviewer="peer", check_id="check-1"))

    def grant(self):
        with self.a.store(write=True) as db:
            ai.grant(db, self.a.actor, route=self.route, key_env="DECISION_MODEL", private=True,
                     payer="team", input_rate=1, output_rate=1, budget_micros=10000, efforts=["low"])

    def import_after(self, request, winner):
        # The default SQLite context manager begins a transaction on first write.
        # Let a second connection commit immediately before that transaction starts.
        with closing(sqlite3.connect(self.a.path)) as db, db:
            db.row_factory = sqlite3.Row
            completed = []
            def trace(sql):
                if sql.startswith("BEGIN"):
                    completed.append(winner())
            db.set_trace_callback(trace)
            try:
                return ai.reconcile(db, self.a.actor, request, now=agent_local.now(),
                                    evidence="second", spent_micros=40)
            finally:
                self.assertEqual(len(completed), 1)

    def test_discarded_response_keeps_its_charge_and_stays_out_of_retry_ranking(self):
        started, release = Event(), Event()
        def provider(*args, **kwargs):
            started.set()
            self.assertTrue(release.wait(10))
            return "stdio", (9, 3)

        with patch.object(agent_models, "complete", side_effect=provider) as send, ThreadPoolExecutor(1) as pool:
            worker = pool.submit(self.a.run, goal=self.goal, route=self.route)
            try:
                self.assertTrue(started.wait(10))
                with self.a.store(write=True) as db:
                    request, = db.execute("SELECT request_id FROM agent_model_runs").fetchone()
                    ai.revoke(db, self.a.actor, self.route)
                def settle():
                    release.set()
                    return worker.result(10)
                imported = self.import_after(request, settle)
            finally:
                release.set()
            self.assertEqual(worker.result()["reason"], agent_outcomes.GRANT_CHANGED)
            send.assert_called_once()
        with self.subTest(stage="terminal receipt"):
            self.assertEqual((imported["state"], imported["reason"], imported["cost_micros"]),
                             ("failed", agent_outcomes.GRANT_CHANGED, 40))

        self.grant()
        self.a.retry(self.goal)
        with patch.object(agent_models, "complete", return_value=("stdio", (9, 3))) as send:
            retry = self.a.run(goal=self.goal, route=self.route)
            send.assert_called_once()
        self.assertEqual(retry["state"], "completed")
        with self.a.store(write=True) as db:
            (second,), = db.execute("SELECT request_id FROM agent_model_runs WHERE request_id!=?", (request,))
            ai.reconcile(db, self.a.actor, second, now=agent_local.now(),
                         evidence="retry", spent_micros=10)
        with Agent(self.a.path).store() as db:
            history, ranked = ai._measurements(db, self.a.actor, client_expenses.objective_id(self.objective))
            def totals(rows):
                row = rows[self.route, "low", "answer"]
                return tuple(row[k] for k in ("samples", "successes", "charges", "cost"))
            self.assertEqual(totals(history), (2, 1, 2, 50))
            self.assertEqual(totals(ranked), (1, 1, 1, 10))

    def test_matching_amount_cannot_replace_another_importers_evidence(self):
        with patch.object(agent_models, "complete", side_effect=TimeoutError):
            result = self.a.run(goal=self.goal, route=self.route)
        self.assertEqual(result["state"], "unknown")
        request = result["request_id"]
        def first():
            with self.a.store(write=True) as db:
                return ai.reconcile(db, self.a.actor, request, now=agent_local.now(),
                                    evidence="first", spent_micros=40)
        with self.assertRaises(ValueError):
            self.import_after(request, first)
        self.assertEqual(first()["reason"], agent_outcomes.NO_ANSWER)

    def test_raw_loser_releases_transaction_after_replay_or_conflict(self):
        with patch.object(agent_models, "complete", side_effect=TimeoutError):
            request = self.a.run(goal=self.goal, route=self.route)["request_id"]

        def settle(db, evidence):
            return ai.reconcile(db, self.a.actor, request, now=agent_local.now(),
                                evidence=evidence, spent_micros=40)

        winner = []
        def before_begin(sql):
            if not winner and sql.startswith("BEGIN"):
                with self.a.store(write=True) as other:
                    winner.append(settle(other, "same"))

        with closing(sqlite3.connect(self.a.path, isolation_level="IMMEDIATE")) as db:
            db.row_factory = sqlite3.Row
            db.set_trace_callback(before_begin)
            self.assertEqual(settle(db, "same"), winner[0])
            self.assertFalse(db.in_transaction)
            with self.assertRaises(ValueError):
                settle(db, "other")
            self.assertFalse(db.in_transaction)
            self.assertEqual(db.execute("SELECT count(*) FROM org_cost_receipts").fetchone()[0], 1)
            db.execute("PRAGMA query_only=ON")
            self.assertEqual(settle(db, "same"), winner[0])

    def test_busy_autocommit_rolls_back_before_retry(self):
        with patch.object(agent_models, "complete", side_effect=TimeoutError):
            request = self.a.run(goal=self.goal, route=self.route)["request_id"]

        with closing(sqlite3.connect(self.a.path, isolation_level=None, timeout=0)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA journal_mode=DELETE")
            def settle():
                return ai.reconcile(db, self.a.actor, request, now=agent_local.now(),
                                    evidence="bill", spent_micros=40)

            # A reader permits the writes but blocks the outermost RELEASE.
            with self.a.store() as reader:
                before = ai.receipt(reader, self.a.actor, request)
                with self.assertRaises(sqlite3.OperationalError) as busy:
                    settle()
                self.assertEqual(busy.exception.sqlite_errorcode, sqlite3.SQLITE_BUSY)
                self.assertFalse(db.in_transaction)
                self.assertEqual(ai.receipt(db, self.a.actor, request), before)
                self.assertEqual(db.execute("SELECT count(*) FROM org_cost_receipts").fetchone()[0], 0)
            paid = settle()
        with self.a.store() as reopened:
            self.assertEqual(ai.receipt(reopened, self.a.actor, request), paid)
            self.assertEqual(reopened.execute("SELECT count(*) FROM org_cost_receipts").fetchone()[0], 1)
