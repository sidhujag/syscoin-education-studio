"""A signed idle report should not revisit finished personal goals or calls."""
from contextlib import contextmanager
import json
import os
import time
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,actual_functions

from studio import agent_activity as activity, agent_arrival as wire, agent_inference as ai, agent_models
from studio.agent import Agent
from tests.agent_fixture import operator_directory
from tests import test_peer_placement as fixture


_INDEXES = ("agent_activity_leases", "agent_activity_unfinished", "agent_activity_unknown")


class IdleChecks:
    def setup_worker(self, location=None):
        p = self.team = fixture.Placement()
        self.addCleanup(p.doCleanups)
        token = p.workspace()
        self.agent = p.agent = Agent.create(location if location is not None else p.root / "personal", "Worker")
        self.assertEqual(wire.join(self.agent, token, dict(fixture.PROFILE, name="Worker"), p.exchange)["member"], "coordinator")
        p.share(True)
        with self.agent.store(write=True) as db:
            ai.grant(db, self.agent.actor, route="llama:test", private=True)
            ai.prefer(db, self.agent.actor, route="llama:test", now=p.now)
        self.agent.continuation(dict(route="llama:test", effort="low", steps=2, budget_micros=0))
        goal = self.agent.goal("Ordinary completed check.")
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=(json.dumps(
                dict(action="answer",text="Passed.",next="keep")),(3,2))):
            self.assertEqual(self.agent.run(goal=goal)["state"],"completed")
        self.agent.continuation(False)

    def indexes(self, db):
        return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE name IN (?,?,?)", _INDEXES)}

    def report(self, expected):
        p = self.team
        p.now += 20
        work, reports = [], []
        original = self.agent.store
        @contextmanager
        def measured(write=False):
            with original(write=write) as db:
                db.set_progress_handler(lambda: work.append(1) or 0, 100)
                try:
                    yield db
                finally:
                    db.set_progress_handler(None, 0)
        send = wire.report_activity
        def report(*args, **kwargs):
            reports.append((args[2], send(*args, **kwargs)))
        clock = SimpleNamespace(time=lambda:p.now, time_ns=lambda:p.now*10**9, monotonic=time.monotonic)
        with (patch.object(self.agent,"store",measured), patch.object(wire,"report_activity",report),
                patch.object(activity,"time",clock), patch.dict(activity._last,{},clear=True)):
            track = activity.begin(self.agent,p.exchange)
            reporter = track.reporter
            self.assertIsNotNone(reporter)
            track.finish("idle")
            if reporter.thread:
                reporter.thread.join(4)
                self.assertFalse(reporter.thread.is_alive())
        self.assertEqual([state for state,_ in reports], [] if expected is None else [expected])
        self.assertTrue(all(result["accepted"] for _,result in reports))
        return len(work)

    def test_signed_idle_report_after_rollback_and_terminal_history(self):
        small = self.report("idle")
        with self.agent.store(write=True) as db:
            self.assertEqual(self.indexes(db),set(_INDEXES))
            # The same ordinary terminal shape as saved completed worker runs.
            db.execute("""WITH RECURSIVE history(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM history WHERE n<12000)
                INSERT INTO goals(id,objective,brief,memories,context,tool,arguments,step,phase,state,reason,result,created)
                SELECT 'old-'||n,'Completed check','','[]','minimal','','null',1,'done',
                CASE n%2 WHEN 0 THEN 'completed' ELSE 'failed' END,'','Passed',1 FROM history""")
            # Historical model receipts have the actual settled row's schema,
            # with distinct synthetic request and usage references.
            columns = [r[1] for r in db.execute("PRAGMA table_info(agent_model_runs)")]
            selected = ["'old-model-'||n" if c=="request_id" else "'old-usage-'||n" if c=="usage_ref" else
                        "NULL" if c=="reconciled" else "r."+c for c in columns]
            self.assertTrue(db.execute("SELECT 1 FROM agent_model_runs WHERE state='completed'").fetchone())
            db.execute("""WITH RECURSIVE h(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM h WHERE n<12000)
                INSERT INTO agent_model_runs("""+",".join(columns)+") SELECT "+",".join(selected)+"""
                FROM h CROSS JOIN agent_model_runs r WHERE r.request_id=(SELECT request_id FROM agent_model_runs
                    WHERE state='completed' ORDER BY started,request_id LIMIT 1)""")
            schema=db.execute("PRAGMA schema_version").fetchone()[0]
        def history():
            with Agent(self.agent.path).store() as db:
                return (db.execute("SELECT count(*) FROM goals").fetchone()[0],
                        db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],
                        tuple(db.execute("SELECT state,usage_ref FROM agent_model_runs WHERE request_id='old-model-12000'").fetchone()))
        prior=history()
        with self.assertRaisesRegex(RuntimeError, "Rollback"):
            with Agent(self.agent.path).store(write=True) as db:
                db.execute("DELETE FROM goals WHERE id='old-12000'")
                raise RuntimeError("Rollback this ordinary write")
        with Agent(self.agent.path).store(write=True) as db:
            self.assertEqual(self.indexes(db),set(_INDEXES))
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],schema)
        self.assertEqual(history(),prior)
        self.assertLessEqual(self.report("idle"),small+20)
        # A restored interrupted terminal lease can be expired or still live.
        # Neither should contaminate the sparse unfinished-goal scan.
        with self.agent.store(write=True) as db:
            db.execute("UPDATE goals SET lease='old-process',deadline=1 WHERE id LIKE 'old-%'")
            db.execute("ANALYZE")
        self.assertLessEqual(self.report("idle"),small+20)
        with self.agent.store(write=True) as db:
            db.execute("UPDATE goals SET deadline=? WHERE id='old-12000'",(self.team.now+21,))
        self.assertLessEqual(self.report(None),small+20)
        with self.agent.store(write=True) as db:
            db.execute("UPDATE goals SET deadline=? WHERE id='old-12000'",(self.team.now+20,))
        self.assertLessEqual(self.report("idle"),small+20)  # exact expiry is not active
        # A genuine unresolved model receipt must still take precedence over
        # the idle projection. Settling it must not replay any work.
        with self.agent.store(write=True) as db:
            db.execute("UPDATE agent_model_runs SET state='unknown',ended=NULL WHERE request_id='old-model-12000'")
        self.assertLessEqual(self.report("waiting"),small+20)
        with self.agent.store(write=True) as db:
            db.execute("UPDATE agent_model_runs SET actor='other-fixture' WHERE request_id='old-model-12000'")
        self.assertLessEqual(self.report("idle"),small+20)  # another actor's receipt is not ours
        with self.agent.store(write=True) as db:
            db.execute("UPDATE agent_model_runs SET actor=?,state='completed',ended=? WHERE request_id='old-model-12000'",
                       (self.agent.actor,self.team.now))
        self.assertLessEqual(self.report("idle"),small+20)

    def test_early_real_wait_is_not_sorted_behind_declined_history(self):
        goal = self.agent.goal("A future current task",text="Known input.")
        with self.agent.store(write=True) as db:
            db.execute("UPDATE goals SET deadline=? WHERE id=?",(self.team.now+300,goal))
        small = self.report("waiting")
        with self.agent.store(write=True) as db:
            db.execute("""WITH RECURSIVE history(n) AS(SELECT 1 UNION ALL SELECT n+1 FROM history WHERE n<12000)
                INSERT INTO goals(id,objective,brief,memories,context,tool,arguments,step,phase,state,reason,result,created)
                SELECT 'declined-'||n,'Declined check','','[]','minimal','','null',1,'plan','help','No action','',1 FROM history""")
            db.execute("""INSERT INTO checkpoints(goal,step,phase,value,receipt,recorded) SELECT id,0,'decision',
                '{"action":"decline","state":"help","text":"No action"}','{}',1
                FROM goals WHERE id LIKE 'declined-%'""")
            db.execute("ANALYZE")
        self.assertLessEqual(self.report("waiting"),small+20)
        with self.agent.store(write=True) as db:
            db.execute("UPDATE goals SET state='completed',deadline=0 WHERE id=?",(goal,))
        self.report("idle")  # actual explicit declines do not count as unresolved
        with self.agent.store(write=True) as db:
            db.execute("""UPDATE checkpoints SET value=json_set(value,'$.action','clarify')
                WHERE goal='declined-12000'""")
        self.report("waiting")
        with self.agent.store(write=True) as db:
            db.execute("UPDATE person SET paused=1")
        self.report("paused")


    def test_late_ready_wait_seeks_past_declined_history(self):
        early = self.agent.goal("An ordinary early task",text="Known input.")
        small = self.report("waiting")
        with self.agent.store(write=True) as db:
            db.execute("UPDATE goals SET state='completed' WHERE id=?",(early,))
            db.execute("""WITH RECURSIVE history(n) AS(SELECT 1 UNION ALL SELECT n+1 FROM history WHERE n<12000)
                INSERT INTO goals(id,objective,brief,memories,context,tool,arguments,step,phase,state,reason,result,created)
                SELECT 'prior-declined-'||n,'Declined check','','[]','minimal','','null',1,'plan','help','No action','',1 FROM history""")
            db.execute("""INSERT INTO checkpoints(goal,step,phase,value,receipt,recorded) SELECT id,0,'decision',
                '{"action":"decline","state":"help","text":"No action"}','{}',1
                FROM goals WHERE id LIKE 'prior-declined-%'""")
        self.report("idle")
        late = self.agent.goal("A later ordinary task",text="Known input.")
        fresh = self.report("waiting")
        with self.agent.store(write=True) as db:
            db.execute("ANALYZE")
        analyzed = self.report("waiting")
        print("Activity late ready SQLite VM blocks:",small,fresh,analyzed)
        self.assertLessEqual(max(fresh,analyzed),small+20)
        with self.agent.store(write=True) as db:
            db.execute("UPDATE goals SET state='completed' WHERE id=?",(late,))
        self.report("idle")
        # Retain the original help fallback: a real clarification at the
        # same step replaces its settled decline without becoming queued.
        with self.agent.store(write=True) as db:
            db.execute("""UPDATE checkpoints SET value=json_set(value,'$.action','clarify')
                WHERE goal='prior-declined-12000'""")
        self.report("waiting")


class LocalIdleActivity(IdleChecks,TestCase):
    def setUp(self):
        self.setup_worker()


class HostedIdleActivity(IdleChecks,TestCase):
    def setUp(self):
        from studio import agent_cloud
        self.setup_worker(agent_cloud.Fleet(operator_directory(self),os.urandom(32)).slot("personal"))
