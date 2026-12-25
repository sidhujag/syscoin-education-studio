"""Current personal study polls must not revisit terminal work."""
from contextlib import contextmanager
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, agent_models, agent_peer_work as work
from studio.agent import Agent
from tests import test_peer_placement as fixture


class Interrupted(BaseException):
    pass


class QueueChecks:
    def setup_worker(self, location=None):
        p = self.team = fixture.Placement()
        self.addCleanup(p.doCleanups)
        token = p.workspace()
        self.agent = p.agent = Agent.create(location if location is not None else p.root / "personal", "Worker")
        self.assertEqual(agent_arrival.join(self.agent,token,dict(fixture.PROFILE,name="Worker"),p.exchange)["member"],"coordinator")
        p.share(True)
        self.approve("completed",["known"])
        self.assertEqual(self.advance(),"ready")
        self.assertEqual(self.advance(),"completed")
        self.assertEqual(work.report(self.agent,"completed")["answers"],{"0":"known"})

    def approve(self, operation, cases):
        return work.approve(self.agent,operation=operation,objective="Repeat the supplied known input",
                            topic="Build check",cases=[dict(input=s,output=s) for s in cases],
                            calls=len(cases),batches=0,share=False)

    def advance(self):
        return work.advance(self.agent,transport=self.team.exchange)

    def indexed(self, db):
        return db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='peer_study_queue'").fetchone() is not None

    def archive(self, db, count, *, pending=False):
        row=db.execute("SELECT * FROM peer_studies WHERE operation='completed'").fetchone()
        db.executemany("INSERT INTO peer_studies VALUES(?,?,?,?,?,?,?,?)",
            ((f"{'later' if pending else 'old'}-{i}",row["approval"],row["assignment"],row["binding"],
              row["progress"],row["version"],("waiting" if i%2 else "ready") if pending else
              ("completed" if i%2 else "stopped"),100000+i) for i in range(count)))

    def measure(self, db, fn):
        ticks=[]
        db.set_progress_handler(lambda:ticks.append(1) or 0,100)
        try:
            result=fn()
        finally:
            db.set_progress_handler(None,0)
        return result,len(ticks)

    def candidate(self):
        with Agent(self.agent.path).store() as db:
            db.execute("PRAGMA query_only=ON")
            row,ticks=self.measure(db,lambda:work._row(db,""))
            with patch.object(work.time,"time_ns",return_value=100):
                stamp,clock=self.measure(db,lambda:work._next_turn(db))
            return (row["operation"] if row else None,ticks,stamp,clock)

    def idle_sample(self):
        ticks=[]
        original=self.agent.store
        @contextmanager
        def measured(write=False):
            with original(write=write) as db:
                db.set_progress_handler(lambda:ticks.append(1) or 0,100)
                try:
                    yield db
                finally:
                    db.set_progress_handler(None,0)
        with patch.object(self.agent,"store",measured):
            self.assertEqual(self.advance(),"idle")
        return len(ticks)

    def test_terminal_history_and_indexless_mutation_migration(self):
        small=self.idle_sample()
        with self.agent.store(write=True) as db:
            self.assertTrue(self.indexed(db))
            self.archive(db,12000)
            db.execute("DROP INDEX peer_study_queue")
        original=work.report(self.agent,"completed")
        legacy=self.idle_sample()
        self.assertGreater(legacy,small+200)
        self.assertEqual(self.candidate()[0],None)
        with Agent(self.agent.path).store() as db:
            self.assertFalse(self.indexed(db))
        with self.assertRaises(RuntimeError):
            with self.agent.store(write=True) as db:
                work._setup(db)
                self.assertTrue(self.indexed(db))
                raise RuntimeError("Abort the ordinary mutation")
        with self.agent.store() as db:
            self.assertFalse(self.indexed(db))
        # Reapproving the exact existing operation is an ordinary study
        # writer, not a new job. Its receipt is not modified by this upgrade.
        self.assertEqual(self.approve("completed",["known"]),"completed")
        with self.agent.store() as db:
            self.assertTrue(self.indexed(db))
            schema=db.execute("PRAGMA schema_version").fetchone()[0]
            self.assertEqual(db.execute("SELECT count(*) FROM peer_studies").fetchone()[0],12001)
        self.assertEqual(work.report(self.agent,"completed"),original)
        self.assertLessEqual(self.idle_sample(),small+10)
        self.approve("completed",["known"])
        with self.agent.store() as db:
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],schema)
        # A stop is also a durable ordinary writer, even on an older image.
        self.approve("stop",["stop"])
        with self.agent.store(write=True) as db:
            db.execute("DROP INDEX peer_study_queue")
        work.stop(self.agent,"stop")
        self.assertEqual(work.report(self.agent,"stop")["state"],"stopped")
        with self.agent.store() as db:
            self.assertTrue(self.indexed(db))

    def test_current_fifo_later_waiting_history_and_cold_receipt(self):
        self.approve("first",["first-one","first-two"])
        self.approve("second",["second-one"])
        with self.agent.store(write=True) as db:
            db.execute("UPDATE peer_studies SET updated=10 WHERE operation IN ('first','second')")
            db.execute("UPDATE peer_studies SET state='waiting' WHERE operation='second'")
        self.assertEqual(self.candidate()[0],"first")
        self.assertEqual(self.advance(),"ready")
        self.assertEqual(self.candidate()[0],"second")
        self.assertEqual(self.advance(),"ready")
        self.assertEqual(self.candidate()[0],"first")
        self.assertEqual(self.advance(),"ready")
        self.assertEqual(self.candidate()[0],"second")
        self.assertEqual(self.advance(),"completed")
        self.assertEqual(self.candidate()[0],"first")
        self.assertEqual(self.advance(),"completed")
        self.assertEqual(self.candidate()[0],None)

        self.approve("earliest",["single-case"])
        with self.agent.store(write=True) as db:
            db.execute("UPDATE peer_studies SET updated=1 WHERE operation='earliest'")
            self.archive(db,12000,pending=True)
            db.execute("ANALYZE")
            db.execute("DROP INDEX peer_study_queue")
        legacy=self.candidate()
        self.assertEqual(legacy[0],"earliest")
        self.assertGreater(legacy[1],200)
        self.assertGreater(legacy[3],200)
        with self.agent.store() as db:
            self.assertFalse(self.indexed(db))
        self.approve("earliest",["single-case"])
        current=self.candidate()
        self.assertEqual((current[0],current[2]),(legacy[0],legacy[2]))
        self.assertLessEqual(current[1],10)
        self.assertLessEqual(current[3],10)
        self.assertEqual(self.advance(),"ready")
        self.assertNotEqual(self.candidate()[0],"earliest")  # yielded to a sibling
        with self.agent.store(write=True) as db:
            db.execute("UPDATE peer_studies SET state='stopped' WHERE operation LIKE 'later-%'")
            db.execute("DROP INDEX peer_study_queue")
            version=work._row(db,"earliest")["version"]
        # Offline rotation can be the first old-store mutation, too.
        work._rotate(self.agent,"earliest",version)
        with self.agent.store() as db:
            self.assertTrue(self.indexed(db))
        self.assertEqual(self.advance(),"completed")
        self.approve("recover",["recovery"])
        with self.agent.store(write=True) as db:
            db.execute("DROP INDEX peer_study_queue")
        with patch.object(agent_models,"complete",wraps=agent_models.complete) as model:
            with patch.object(work.Study,"finish",side_effect=Interrupted), self.assertRaises(Interrupted):
                self.advance()
            cold=Agent(self.agent.path)
            self.assertEqual(work.advance(cold,transport=self.team.exchange),"ready")
            self.assertEqual(work.advance(cold,transport=self.team.exchange),"completed")
            self.assertEqual(model.call_count,1)
        self.assertEqual(work.report(self.agent,"recover")["answers"],{"0":"recovery"})
        self.assertEqual(self.advance(),"idle")
        with self.agent.store() as db:
            self.assertTrue(self.indexed(db))


class SQLiteStudyQueue(QueueChecks,TestCase):
    def setUp(self):
        self.setup_worker()


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Requires disposable PostgreSQL")
class PostgresStudyQueue(QueueChecks,TestCase):
    def setUp(self):
        from studio import agent_cloud
        from tests.pg_fixture import pg_pool
        self.setup_worker(agent_cloud.Fleet(self.enterContext(pg_pool()),os.urandom(32)).slot("personal"))
