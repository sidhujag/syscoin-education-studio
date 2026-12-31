"""A read-only personal inspection identifies an interrupted current model receipt."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,actual_functions
from tests import test_agent_decisions as decisions

from studio import agent_inference, agent_local, agent_models, source_ref
from studio.agent import Agent


NOW = 1_800_000_000
ROUTE = "llama:inspect-fixture"
OBJECTIVE = "Check the package result."
TEXT = "The package phase passed."


class InspectUnresolved(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline only.")))
        self.enterContext(patch.object(agent_local, "now", return_value=NOW))
        self.a = Agent.create(Path(self.enterContext(TemporaryDirectory())) / "worker", "Reader")
        with self.a.store(write=True) as db:
            agent_inference.grant(db, self.a.actor, route=ROUTE, payer="own", calls=5, private=True)

    def cold(self):
        return Agent(self.a.path)

    def dump(self):
        with self.a.store() as db:
            return tuple(db.iterdump())

    def snapshot(self):
        worker, before = self.cold(), self.dump()
        original = Agent.store

        @contextmanager
        def read_only(agent, write=False):
            self.assertFalse(write, "Inspection must not write.")
            with original(agent, write=write) as db:
                db.execute("PRAGMA query_only=ON")
                yield db

        with patch.object(Agent, "store", read_only):
            result = worker.inspect()
        self.assertEqual(self.dump(), before)
        return result, {g["id"]:g for g in result["goals"]}

    def interrupted(self, kind, *, recover=True):
        options = dict(loop=dict(route=ROUTE, effort="low", steps=3, budget_micros=0)) if kind == "iteration" else {}
        goal = self.a.goal(OBJECTIVE, text=TEXT, **options)
        run = {} if kind == "iteration" else dict(route=ROUTE, decide=kind == "decision")
        ids = []

        def lost(*args, **kwargs):
            # The real inference boundary reserves the attempt before this
            # synthetic interruption. Inspect while the original lease is live.
            with self.a.store() as db:
                receipt = db.execute("SELECT request_id,state,dispatches FROM agent_model_runs WHERE route=?",
                                     (ROUTE,)).fetchone()
                row = db.execute("SELECT lease,deadline FROM goals WHERE id=?", (goal,)).fetchone()
            self.assertTrue(row["lease"])
            self.assertGreater(row["deadline"], NOW)
            self.assertEqual((receipt["state"], receipt["dispatches"]), ("unknown", 1))
            ids.append(receipt["request_id"])
            snap, goals = self.snapshot()
            self.assertEqual((goals[goal]["state"], goals[goal]["request_id"]), ("running", ids[0]))
            self.assertEqual(goals[goal]["reason"], "A step is active. Use resume --recover only after a crash.")
            self.assertIn((ids[0], "unknown"), [(r["request_id"], r["state"]) for r in snap["unreconciled"]])
            raise KeyboardInterrupt("Synthetic interruption before the original response.")

        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture, side_effect=lost) as model:
            with self.assertRaises(KeyboardInterrupt):
                self.a.run(goal=goal, **run)
            model.assert_called_once()
        if recover:
            self.cold().resume(recover=True)
        key, = ids
        with self.a.store() as db:
            row = db.execute("SELECT lease,deadline FROM goals WHERE id=?", (goal,)).fetchone()
            self.assertEqual(tuple(row), ("", 0))
            receipt = db.execute("SELECT state,dispatches FROM agent_model_runs WHERE request_id=?", (key,)).fetchone()
            self.assertEqual(tuple(receipt), ("unknown", 1))
        return goal, key

    def exercise(self, kind):
        # Other objectives can share the exact same label without owning
        # the original request. Their status must not change with its receipt.
        queued = self.a.goal(OBJECTIVE, text=TEXT)
        finished = self.a.goal(OBJECTIVE, text=TEXT, local_only=True)
        self.assertEqual(self.a.run(goal=finished, route="local:extractive")["state"], "completed")
        _, controls = self.snapshot()
        self.assertEqual(controls[queued]["state"], "ready")
        self.assertEqual(controls[finished]["state"], "completed")
        goal, key = self.interrupted(kind)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture, side_effect=AssertionError("Never repeat an uncertain dispatch.")) as model:
            snap, goals = self.snapshot()
            self.assertEqual(goals[queued], controls[queued])
            self.assertEqual(goals[finished], controls[finished])
            pending, = snap["unreconciled"]
            self.assertEqual((pending["request_id"], pending["state"]), (key, "unknown"))
            self.assertEqual((goals[goal]["state"], goals[goal]["request_id"]), ("unknown", key))
            self.assertIn("Reconcile", goals[goal]["reason"])
            result = self.cold().run(goal=goal, decide=kind == "decision")
            self.assertEqual((result["state"], result["request_id"]), ("unknown", key))
            _, reported = self.snapshot()
            self.assertEqual((reported[goal]["state"], reported[goal]["request_id"]), ("unknown", key))
            # Already-persisted unknown status keeps its existing reason.
            with self.a.store() as db:
                row = db.execute("SELECT state,reason FROM goals WHERE id=?", (goal,)).fetchone()
                if row["state"] == "unknown":
                    self.assertEqual(reported[goal]["reason"], row["reason"])
                receipt = db.execute("SELECT state,dispatches FROM agent_model_runs WHERE request_id=?", (key,)).fetchone()
                self.assertEqual(tuple(receipt), ("unknown", 1))
            model.assert_not_called()

    def test_interrupted_ordinary_model_request(self):
        self.exercise("ordinary")

    def test_interrupted_structured_decision(self):
        self.exercise("decision")

    def test_interrupted_iterative_decision(self):
        self.exercise("iteration")

    def settled(self, text, expected):
        goal, key = self.interrupted("ordinary")
        with self.a.store(write=True) as db:
            receipt = agent_inference.reconcile(db, self.a.actor, key, now=NOW,
                evidence="original-model-receipt", spent_micros=0, text=text)
        self.assertEqual(receipt["state"], expected)
        snap, goals = self.snapshot()
        self.assertEqual(snap["unreconciled"], [])
        self.assertEqual((goals[goal]["state"], goals[goal]["request_id"]), ("held", key))
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture, side_effect=AssertionError("Never repeat a settled dispatch.")) as model:
            self.assertEqual(self.cold().run(goal=goal)["state"], expected)
            model.assert_not_called()
        _, goals = self.snapshot()
        self.assertEqual(goals[goal]["state"], expected)

    def test_confirmed_original_receipt_releases_unknown(self):
        self.settled(TEXT, "completed")

    def test_confirmed_failure_is_not_unknown(self):
        self.settled("", "failed")

    def test_settled_decision_status_belongs_to_its_own_request(self):
        failed, review = [self.a.goal(OBJECTIVE, text=TEXT) for _ in range(2)]
        with patch.object(agent_models, "complete", side_effect=TimeoutError):
            first, second = [self.a.run(goal=g, route=ROUTE, decide=True) for g in (failed, review)]
        _, before = self.snapshot()
        with self.a.store(write=True) as db:
            agent_inference.reconcile(db, self.a.actor, first["request_id"], now=NOW,
                                      evidence="missing-answer", spent_micros=0)
        snap, mixed = self.snapshot()
        self.assertEqual([r["request_id"] for r in snap["unreconciled"]], [second["request_id"]])
        self.assertEqual(mixed[review], before[review])
        self.assertEqual(mixed[failed]["state"], "held")
        self.assertIn("--decide", mixed[failed]["reason"])
        with self.a.store(write=True) as db:
            agent_inference.reconcile(db, self.a.actor, second["request_id"], now=NOW,
                                      evidence="text-only", spent_micros=0, text="Private recovered text.")
        snap, settled = self.snapshot()
        self.assertEqual(snap["unreconciled"], [])
        self.assertEqual(settled[failed], mixed[failed])
        self.assertEqual(settled[review]["state"], "held")
        self.assertIn("no confirmed action", settled[review]["reason"])
        self.assertNotIn("Private recovered text.", str(settled))
        with patch.object(agent_models, "complete") as model:
            self.assertEqual(self.cold().run(goal=failed, decide=True)["state"], "failed")
            self.assertEqual(self.cold().run(goal=review, decide=True)["state"], "held")
            model.assert_not_called()

    def test_restored_decision_only_offers_available_recovery(self):
        goal = self.a.goal(OBJECTIVE, text=TEXT)
        with patch.object(agent_models, "complete", side_effect=TimeoutError) as send:
            request = self.a.run(goal=goal, route=ROUTE, decide=True)["request_id"]
            for settle_first in (False, True):
                with self.subTest(settle_first=settle_first), TemporaryDirectory() as folder:
                    def settle(worker):
                        with worker.store(write=True) as db:
                            agent_inference.reconcile(db, worker.actor, request, now=NOW,
                                                      evidence="missing-answer", spent_micros=0)
                    if settle_first:
                        settle(self.a)
                    root = Path(folder)
                    self.a.export(root / "archive")
                    restored = Agent.restore(root / "worker", root / "archive")
                    with restored.store(write=True) as db:
                        agent_inference.grant(db, restored.actor, route=ROUTE, payer="own", calls=5, private=True)
                    restored.resume()
                    if not settle_first:
                        settle(restored)
                    snapshot = restored.inspect()
                    self.assertFalse(snapshot["unreconciled"])
                    item, = snapshot["goals"]
                    self.assertEqual(item["request_id"], request)
                    self.assertEqual(item["state"], "held")
                    self.assertNotIn("--decide", item["reason"])
                    self.assertIn("locally", item["reason"])
                    refused = restored.run(goal=goal, decide=True)
                    self.assertEqual(refused["reason"], item["reason"])
            self.assertEqual(send.call_count, 1)

    def test_restored_failed_tool_decision_needs_a_new_goal(self):
        goals = [self.a.goal(OBJECTIVE, text=TEXT, **options)
                 for options in (dict(tool="auto"), dict(examples=decisions.CASES))]
        with patch.object(agent_models, "complete", side_effect=TimeoutError) as send:
            keys = [self.a.run(goal=g, route=ROUTE, decide=True)["request_id"] for g in goals]
            root = Path(self.enterContext(TemporaryDirectory()))
            self.a.export(root / "archive")
            restored = Agent.restore(root / "worker", root / "archive")
            with restored.store(write=True) as db:
                for key in keys:
                    agent_inference.reconcile(db, restored.actor, key, now=NOW,
                                              evidence="missing-" + key, spent_micros=0)
            restored.resume()
            before = restored.inspect()["goals"]
            for item, key in zip(before, keys):
                self.assertEqual((item["state"], item["request_id"]), ("held", key))
                self.assertIn("new goal", item["reason"])
                self.assertNotIn("continue locally", item["reason"])
                for options in ({}, dict(route="local:extractive"), dict(decide=True)):
                    result = Agent(restored.path).run(goal=item["id"], **options)
                    self.assertEqual((result["state"], result["request_id"], result["reason"]),
                                     ("held", key, item["reason"]))
            self.assertEqual(Agent(restored.path).inspect()["goals"], before)
            self.assertEqual(send.call_count, len(goals))

    @decisions.ENGINE
    def test_settled_summary_needs_a_named_run_not_another_bill(self):
        self.a.synthesize("reader", decisions.CASES, objective=OBJECTIVE)
        goal = self.a.goal(OBJECTIVE, tool="reader", **source_ref.record(decisions.LOG))
        self.assertEqual(self.a.run(goal=goal, steps=2)["state"], "ready")
        with patch.object(agent_models, "complete", side_effect=TimeoutError):
            pending = self.a.run(goal=goal, route=ROUTE)
        self.assertEqual(pending["state"], "unknown")
        with self.a.store(write=True) as db:
            agent_inference.reconcile(db, self.a.actor, pending["request_id"], now=NOW,
                                      evidence="summary", spent_micros=0, text="stdio")
        snap, goals = self.snapshot()
        self.assertEqual(snap["unreconciled"], [])
        self.assertEqual(goals[goal]["state"], "held")
        self.assertIn("Run this goal by ID", goals[goal]["reason"])
        self.assertNotIn("--decide", goals[goal]["reason"])
        with patch.object(agent_models, "complete") as model:
            self.assertEqual(self.cold().run(goal=goal)["text"], "stdio")
            model.assert_not_called()

    def test_delayed_retry_is_not_an_unknown_model_request(self):
        route = "llama:inspect-rolling-limit"
        with self.a.store(write=True) as db:
            agent_inference.grant(db, self.a.actor, route=route, payer="other", calls=1, private=True)
        delayed = self.a.goal(OBJECTIVE, text=TEXT,
            loop=dict(route=route, effort="low", steps=3, budget_micros=0))
        completed = self.a.goal(OBJECTIVE, text=TEXT)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture, return_value=(TEXT, (10, 4))) as model:
            self.assertEqual(self.a.run(goal=completed, route=route)["state"], "completed")
            waiting = self.a.run(goal=delayed)
            self.assertEqual((waiting["state"], waiting["retry_at"]), ("ready", NOW+86400))
            model.assert_called_once()
        _, before = self.snapshot()
        # A cold interruption releases its own lease, not another goal's
        # legitimate delay. Do not explicitly reset all delayed deadlines.
        _, key = self.interrupted("ordinary", recover=False)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture, side_effect=AssertionError("Capacity has not renewed.")) as model:
            snap, after = self.snapshot()
            self.assertEqual(after[delayed], before[delayed])
            self.assertEqual(after[completed], before[completed])
            self.assertEqual([(r["request_id"], r["state"]) for r in snap["unreconciled"]], [(key, "unknown")])
            self.assertEqual(self.cold().run(goal=delayed),
                {k:v for k,v in waiting.items() if k != "request_id"})
            model.assert_not_called()
