"""Parallel discovery skips reserved manual-reply goals before route previews."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio.agent import Agent
from studio import agent_local, agent_models, agent_parallel, agent_store


class ReservedParallel(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("Stay offline.")))
        self.enterContext(patch.object(agent_local, "now", return_value=1800000000))
        directory = self.enterContext(TemporaryDirectory())
        self.agent = Agent.create(Path(directory)/"worker", "Reviewer")

    def goal(self, title):
        return self.agent.goal(title, text="Fictional evidence")

    def choices(self, expected, *, offers, query_bound=None, vm_bound=None):
        agent = self.agent
        with agent.store() as db:
            exact = [agent_parallel._offer(db, agent, db.execute(
                "SELECT * FROM goals WHERE id=?", (key,)).fetchone())[0] for key in expected]
        original = agent.store
        queries, ticks = [], []

        @contextmanager
        def measured(*args, **kwargs):
            with original(*args, **kwargs) as db:
                before = db.total_changes
                db.set_trace_callback(queries.append)
                db.set_progress_handler(lambda: ticks.append(1) or 0, 100)
                try:
                    yield db
                finally:
                    db.set_trace_callback(None)
                    db.set_progress_handler(None, 0)
                    self.assertEqual(db.total_changes, before)

        with patch.object(agent, "store", side_effect=measured), patch.object(
                agent_parallel, "_offer", wraps=agent_parallel._offer) as preview:
            self.assertEqual(agent_parallel.choose(agent, 2), exact)
        self.assertLessEqual(preview.call_count, offers)
        if query_bound is not None:
            self.assertLessEqual(len(queries), query_bound)
        if vm_bound is not None:
            self.assertLessEqual(len(ticks), vm_bound)
        return exact

    def test_ready_reserved_manual_reply_and_retained_queue(self):
        agent = self.agent
        # A real route-reserved question can become ready when evidence is
        # provided, while still belonging to the manual reply lane.
        pilot = agent.goal("Which build failed?", operation="signed-synthetic-question",
                           require_route=True)
        answer = agent.run(goal=pilot, route=agent_models.LOCAL[0])
        self.assertEqual(answer["state"], "help")
        self.assertEqual(agent.provide(pilot, "Build one failed.",
                                      question_id=answer["question_id"])["state"], "ready")
        first = self.goal("First independent question")
        with agent.store(write=True) as db:
            row = dict(db.execute("SELECT * FROM goals WHERE id=?", (pilot,)).fetchone())
            self.assertEqual((row["state"], row["phase"], row["step"]), ("ready", "answer", 0))
            self.assertTrue(db.execute("SELECT 1 FROM reserved_goals WHERE goal=?",
                                       (pilot,)).fetchone())
            # Expand this exact eligible-looking retained state without
            # invoking external providers or adding unrelated model grants.
            keys = ["retained-"+str(i) for i in range(1000)]
            fields = ",".join(row)
            marks = ",".join("?" for _ in row)
            db.executemany(f"INSERT INTO goals({fields}) VALUES({marks})",
                           [tuple(dict(row, id=key).values()) for key in keys])
            db.executemany("INSERT INTO reserved_goals VALUES(?)", [(key,) for key in keys])
        last = self.goal("Last independent question")
        # Both planners must skip the entire reserved archive before the
        # expensive per-goal preview while retaining FIFO and exact stamps.
        for analyzed in (False, True):
            with self.subTest(analyzed=analyzed):
                if analyzed:
                    with agent.store(write=True) as db:
                        db.execute("ANALYZE")
                self.choices([first, last], offers=2, query_bound=60, vm_bound=400)
        with agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM reserved_goals").fetchone()[0], 1001)
            self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?", (pilot,)).fetchone()[0], "ready")
        # The final lease-time preview still independently fences an answer
        # that became reserved after read-only discovery.
        selected = self.choices([first, last], offers=2)
        with agent.store(write=True) as db:
            agent_store.reserve_goal(db, first)
            row = db.execute("SELECT * FROM goals WHERE id=?", (first,)).fetchone()
            self.assertFalse(selected[0].current(db, row))
        self.choices([last], offers=1)

    def test_absent_empty_and_asymmetric_reservations(self):
        first, second, third = [self.goal(str(i)) for i in range(3)]
        with self.agent.store() as db:
            self.assertFalse(agent_store._reservations(db))
        self.choices([first, second], offers=2)
        with self.agent.store(write=True) as db:
            agent_store.reserve_goal(db, second)
        self.choices([first, third], offers=2)
        with self.agent.store(write=True) as db:
            db.execute("DELETE FROM reserved_goals WHERE goal=?", (second,))
            row = dict(db.execute("SELECT * FROM goals WHERE id=?", (third,)).fetchone())
            marks = ",".join("?" for _ in row)
            db.executemany(f"INSERT INTO goals({','.join(row)}) VALUES({marks})",
                           [tuple(dict(row, id="ordinary-"+str(i)).values()) for i in range(1000)])
        # Dense ordinary queue: only the two earliest offers inspected.
        for analyzed in (False, True):
            with self.subTest(analyzed=analyzed):
                if analyzed:
                    with self.agent.store(write=True) as db:
                        db.execute("ANALYZE")
                self.choices([first, second], offers=2, query_bound=60, vm_bound=100)
