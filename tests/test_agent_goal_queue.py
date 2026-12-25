"""The personal worker's candidate scan should not grow with finished goals."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
import os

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

    def test_archive_migration_preserves_fifo_and_bounds_poll_work(self):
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
                db.execute(f"DROP INDEX {index}")

        # Legacy snapshots remain readable, without a write or a schema
        # change just to preview the queue.
        with Agent(self.a.path).store() as db:
            normal_before, work_before = self.candidate(db)
            decide_before, _ = self.candidate(db, decide=True)
            self.assertFalse(db.execute("""SELECT 1 FROM sqlite_master
                WHERE name IN ('agent_goal_queue','agent_goal_fifo','agent_goal_fifo_normal')""").fetchone())
        self.assertEqual((normal_before, decide_before), (route, retry))
        self.assertGreater(work_before, 200)

        # The next write, in either personal store implementation, makes
        # the index durable without editing or reordering any goal.
        with self.a.store(write=True):
            pass
        with Agent(self.a.path).store() as db:
            normal_after, work_after = self.candidate(db)
            decide_after, _ = self.candidate(db, decide=True)
        self.assertEqual((normal_after, decide_after), (route, retry))
        self.assertLess(work_after * 10, work_before)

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
            self.assertLess(idle_work * 10, work_before)
            self.assertEqual(db.execute("SELECT deadline FROM goals WHERE id=?", (future,)).fetchone()[0], 101)
            self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?", (pilot,)).fetchone()[0], "ready")

    def test_state_index_only_reads_then_migrates_without_changing_queue(self):
        decision = self.goal("decision_retry")
        ordinary = self.goal("routing")
        with self.a.store(write=True) as db:
            db.execute("DROP INDEX agent_goal_fifo")
            db.execute("DROP INDEX agent_goal_fifo_normal")
        with Agent(self.a.path).store() as db:
            self.assertEqual(self.candidate(db)[0], ordinary)
            self.assertEqual(self.candidate(db, decide=True)[0], decision)
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name IN ('agent_goal_fifo','agent_goal_fifo_normal')").fetchone())
            self.assertTrue(db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_goal_queue'").fetchone())
        with self.a.store(write=True):
            pass
        with Agent(self.a.path).store() as db:
            self.assertEqual(self.candidate(db)[0], ordinary)
            self.assertEqual(self.candidate(db, decide=True)[0], decision)
            self.assertEqual(db.execute("""SELECT count(*) FROM sqlite_master
                WHERE name IN ('agent_goal_queue','agent_goal_fifo','agent_goal_fifo_normal')""").fetchone()[0], 3)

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


class EncryptedImageQueue(QueueChecks, TestCase):
    def setUp(self):
        from tests.independent_fixtures import _Pool
        pool = _Pool()
        self.addCleanup(pool.db.close)
        self.setup_agent(agent_cloud.Fleet(pool, os.urandom(32)).slot("personal"))


@skipUnless(os.environ.get("STUDIO_TEST_PG_URL"), "Requires disposable loopback PostgreSQL")
class PostgresQueue(QueueChecks, TestCase):
    def setUp(self):
        from tests.pg_fixture import pg_pool
        self.setup_agent(agent_cloud.Fleet(self.enterContext(pg_pool()), os.urandom(32)).slot("personal"))
