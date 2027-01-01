"""The personal worker's candidate scan should not grow with finished goals."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import os

from tests.agent_fixture import operator_directory
from studio import agent_cloud, agent_store
from studio.agent import Agent


class QueueChecks:
    def setup_agent(self, location):
        self.a = Agent.create(location, "Worker")

    def goal(self, state, deadline=0):
        key = self.a.goal("Check the result", text="The build passed.")
        with self.a.store(write=True) as db:
            db.execute("UPDATE goals SET state=?,deadline=? WHERE id=?", (state, deadline, key))
        return key

    def candidate(self, db, decide=False, now=100):
        # Count VM instruction groups instead of asserting timing on a busy
        # CI machine or relying on version-specific EXPLAIN strings.
        work = []
        db.set_progress_handler(lambda: work.append(1) or 0, 100)
        try:
            row = agent_store.next_goal(db, now, decide=decide)
        finally:
            db.set_progress_handler(None, 0)
        return row["id"] if row else None, len(work)

    def test_cold_queue_preserves_fifo_and_bounds_poll_work(self):
        with self.a.store(write=True) as db:
            db.execute("""WITH RECURSIVE history(n) AS (
                SELECT 1 UNION ALL SELECT n+1 FROM history WHERE n<12000)
                INSERT INTO goals(id,objective,brief,memories,context,tool,arguments,step,
                    phase,state,reason,result,created)
                SELECT 'old-'||n,'Completed check','','[]','minimal','','null',1,'done',
                    'completed','','Passed',1 FROM history""")
        future = self.goal("ready", 101)
        pilot = self.goal("ready")
        retry = self.goal("decision_retry")
        route = self.goal("routing")
        loop = self.goal("loop_ready")
        deciding = self.goal("deciding")
        ready = self.goal("ready")
        with self.a.store(write=True) as db:
            agent_store.reserve_goal(db, pilot)
            for index in ("agent_goal_queue", "agent_goal_fifo", "agent_goal_fifo_normal"):
                self.assertTrue(db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (index,)).fetchone())
        with Agent(self.a.path).store() as db:
            for decide, expected in ((False, route), (True, retry)):
                key, work = self.candidate(db, decide=decide)
                self.assertEqual(key, expected)
                self.assertLess(work, 20)

        # Exercise transitions across indexed and terminal states. The
        # original insertion order wins, not the order of individual states.
        with self.a.store(write=True) as db:
            for state, first, next_choice in (
                (True, retry, route), (True, route, loop),
                (True, loop, deciding), (True, deciding, ready),
                (False, ready, None),
            ):
                self.assertEqual(self.candidate(db, decide=state)[0], first)
                db.execute("UPDATE goals SET state='completed' WHERE id=?", (first,))
                self.assertEqual(self.candidate(db, decide=state)[0], next_choice)
            self.assertIsNone(self.candidate(db, decide=True)[0])
            idle, idle_work = self.candidate(db)
            self.assertIsNone(idle)
            self.assertLess(idle_work, 20)
            self.assertEqual(db.execute("SELECT deadline FROM goals WHERE id=?", (future,)).fetchone()[0], 101)
            self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?", (pilot,)).fetchone()[0], "ready")

    def test_reopening_for_writes_keeps_both_queues_without_schema_work(self):
        decision = self.goal("decision_retry")
        ordinary = self.goal("routing")
        reopened = Agent(self.a.path)
        database = agent_store.database
        queries = []

        @contextmanager
        def traced(*args, **kwargs):
            with database(*args, **kwargs) as db:
                db.set_trace_callback(queries.append)
                yield db

        with patch.object(agent_store, "database", traced):
            with reopened.store(write=True) as db:
                self.assertEqual(self.candidate(db)[0], ordinary)
                self.assertEqual(self.candidate(db, decide=True)[0], decision)
        self.assertTrue(queries)
        for sql in queries:
            self.assertNotIn(sql.lstrip().split()[0].upper(), ("CREATE", "DROP", "ALTER"), sql)

    def suffix(self, db, state, deadline=0):
        db.execute("""WITH RECURSIVE pending(n) AS (
            SELECT 1 UNION ALL SELECT n+1 FROM pending WHERE n<12000)
            INSERT INTO goals(id,objective,brief,memories,context,tool,arguments,step,
                phase,state,reason,result,created,deadline)
            SELECT 'tail-'||n,'Check','','[]','minimal','','null',0,'answer',?,'','',1,?
            FROM pending""", (state, deadline))

    def test_fifo_winner_does_not_scan_later_future_state(self):
        first = self.goal("ready")
        with self.a.store(write=True) as db:
            self.suffix(db, "routing", deadline=101)
            for decide in (False, True):
                key, work = self.candidate(db, decide=decide)
                self.assertEqual(key, first)
                self.assertLess(work, 20)
            db.execute("UPDATE goals SET state='completed' WHERE id=?", (first,))
            self.assertIsNone(self.candidate(db)[0])
            self.assertEqual(self.candidate(db, now=101)[0], "tail-1")

    def test_fifo_winner_does_not_scan_later_reserved_state(self):
        first = self.goal("routing")
        with self.a.store(write=True) as db:
            self.suffix(db, "ready")
            agent_store.reserve_goal(db, "tail-1")
            db.execute("""INSERT OR IGNORE INTO reserved_goals
                SELECT id FROM goals WHERE id LIKE 'tail-%'""")
            for decide in (False, True):
                key, work = self.candidate(db, decide=decide)
                self.assertEqual(key, first)
                self.assertLess(work, 20)
            db.execute("UPDATE goals SET state='completed' WHERE id=?", (first,))
            self.assertIsNone(self.candidate(db)[0])
            db.execute("DELETE FROM reserved_goals WHERE goal='tail-2'")
            self.assertEqual(self.candidate(db)[0], "tail-2")

    def test_ordinary_fifo_does_not_scan_earlier_decision_only_backlog(self):
        with self.a.store(write=True) as db:
            self.suffix(db, "decision_retry")
            key, work = self.candidate(db)
            self.assertIsNone(key)
            self.assertLess(work, 20)
        first = self.goal("ready")
        with self.a.store() as db:
            for decide, expected in ((False, first), (True, "tail-1")):
                key, work = self.candidate(db, decide=decide)
                self.assertEqual(key, expected)
                self.assertLess(work, 20)

    def test_due_scan_excludes_reserved_and_leased_work_and_skips_deadline_backlog(self):
        first=self.goal("ready")
        reserved=self.goal("loop_ready",50)
        leased=self.goal("loop_ready",150)
        with self.a.store(write=True) as db:
            agent_store.reserve_goal(db,reserved)
            db.execute("UPDATE goals SET lease='working' WHERE id=?", (leased,))
            self.suffix(db,"loop_ready",deadline=100)
            for decide in (False,True):
                key,work=self.candidate(db,decide=decide)
                self.assertEqual(key,"tail-1")
                self.assertLess(work,20)
            self.assertEqual(agent_store.next_goal(db,100,advance=True)["id"],"tail-1")
            db.execute("UPDATE goals SET state='completed' WHERE id='tail-1'")
            self.assertEqual(agent_store.next_goal(db,100,decide=True,advance=True)["id"],first)
            self.assertEqual(agent_store.next_goal(db,100,advance=True)["id"],"tail-2")

    def test_normal_polls_do_not_spend_the_skipped_decision_turn(self):
        retry = self.goal("decision_retry")
        normal = self.goal("ready")
        first = self.goal("loop_ready", 60)
        second = self.goal("loop_ready", 70)
        third = self.goal("loop_ready", 80)
        with self.a.store(write=True) as db:
            def claim(decide):
                row = agent_store.next_goal(db, 100, decide=decide, advance=True)
                db.execute("UPDATE goals SET state='completed',deadline=0 WHERE id=?", (row["id"],))
                return row["id"]

            self.assertEqual(claim(True), first)
            self.assertEqual(claim(False), second)
            self.assertEqual(claim(True), retry)
            self.assertEqual(claim(False), normal)
            self.assertEqual(claim(True), third)

    def test_many_runnable_goals_do_not_require_sorting_the_full_queue(self):
        first = self.goal("ready")
        with self.a.store(write=True) as db:
            self.suffix(db, "ready")
        with self.a.store() as db:
            key, work = self.candidate(db)
            self.assertEqual(key, first)
            self.assertLess(work, 20)


class SQLiteQueue(QueueChecks, TestCase):
    def setUp(self):
        self.setup_agent(Path(self.enterContext(TemporaryDirectory())) / "personal")


class HostedQueue(QueueChecks, TestCase):
    def setUp(self):
        self.setup_agent(agent_cloud.Fleet(operator_directory(self), os.urandom(32)).slot("personal"))
