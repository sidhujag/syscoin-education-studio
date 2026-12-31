"""Exact payer windows seek current/unknown receipts, including cold older stores."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tests.agent_fixture import operator_directory
from studio import agent_inference as ai, agent_models, agent_store
from studio.agent import Agent


NOW = 1_800_000_000
BOUNDARY = NOW - 86400
ROUTE = agent_models.LOCAL[0]
PROMPT = "Which build failed?\nBuild 1 passed.\nBuild 2 failed."


class WindowChecks:
    def setup_agent(self, location):
        self.agent = Agent.create(location, "Worker")
        self.assertEqual(self.invoke("original", NOW-10)["state"], "completed")

    def invoke(self, request, now=NOW):
        with agent_store.database(self.agent.path, detached=True) as store:
            return ai.infer(store, self.agent.actor, PROMPT, objective="build",
                            request_id=request, route=ROUTE, now=now)

    def grant(self, db, calls):
        ai.grant(db, self.agent.actor, route=ROUTE, payer="self", calls=calls)

    def choose(self, db, now=NOW):
        return ai.choose(db, self.agent.actor, route=ROUTE, objective="build",
                         input_bound=1000, now=now)

    def expected(self, db, payer, now, *, paid_peers=False):
        peer = " AND peer_reply=1" if paid_peers else ""
        return tuple(db.execute(f"""SELECT {ai._dispatches(db)},coalesce(sum(coalesce(cost,reserve)),0),
            count(*) FILTER (WHERE state='unknown' AND reserve>0) FROM agent_model_runs
            WHERE payer=? AND (max(started,coalesce(ended,started))>? OR state='unknown'){peer}""",
            (payer, now-86400)).fetchone())

    def expiry(self, db, payer, now, calls):
        return db.execute("""SELECT min(max(started,coalesce(ended,started)))
            FROM agent_model_runs WHERE payer=? AND state!='unknown'
            AND max(started,coalesce(ended,started))>?
            AND (? OR coalesce(cost,reserve)>0)""", (payer, now-86400, calls)).fetchone()[0]

    def exact(self, db):
        for payer in ("self", "retired", "absent"):
            for now in (NOW, NOW+5, NOW+86401, NOW+172800):
                self.assertEqual(tuple(ai._window(db, payer, now)), self.expected(db, payer, now))
                for calls in (True, False):
                    self.assertEqual(ai._expiry(db, payer, now, calls), self.expiry(db, payer, now, calls))

    def indexed(self, db):
        return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='agent_model_window'").fetchone())

    def archive(self, db, count, *, current=False):
        # Synthetic long-lived payer receipt history on the actual personal
        # ledger, not model dispatches or access to any provider account.
        begin = NOW-100 if current else BOUNDARY-10000
        db.executemany("""INSERT INTO agent_model_runs(actor,request_id,payer,started,ended,state,
                         reserve,cost,dispatches) VALUES(?,?,'self',?,?,'completed',1,1,1)""",
            ((self.agent.actor, f"{'recent' if current else 'older'}-{i}", begin, begin+1) for i in range(count)))

    def sample(self, db, call):
        ticks=[]
        db.set_progress_handler(lambda: ticks.append(1) or 0,100)
        try:
            result=call()
        finally:
            db.set_progress_handler(None,0)
        return result,len(ticks)

    def read(self):
        with Agent(self.agent.path).store() as db:
            db.execute("PRAGMA query_only=ON")
            self.exact(db)
            return self.sample(db, lambda: (tuple(ai._window(db,"self",NOW)),
                                            self.choose(db), ai._expiry(db,"self",NOW,False)))

    def mixed(self, db):
        actor = self.agent.actor
        db.executemany("""INSERT INTO agent_model_runs(actor,request_id,payer,started,ended,state,
                         reserve,cost,dispatches) VALUES(?,?,?,?,?,?,?,?,?)""", (
            (actor,"boundary","self",BOUNDARY,BOUNDARY,"completed",9,9,1),
            (actor,"late","self",BOUNDARY-1000,BOUNDARY+5,"completed",7,7,2),
            (actor,"recent-null-end","self",BOUNDARY+10,None,"completed",3,None,1),
            (actor,"old-unresolved","self",BOUNDARY-5000,None,"unknown",11,None,2),
            (actor,"undated-unresolved","self",None,None,"unknown",None,None,1),
            (actor,"recent-null-state","self",BOUNDARY+4,None,None,6,5,1),
            (actor,"null-start","self",None,NOW,"completed",999,999,1),
            (actor,"future","self",NOW+60,None,"failed",2,2,1),
            ("other-actor","same-payer","self",NOW,None,"completed",1,1,1),
            (actor,"other-payer","retired",NOW,None,"unknown",100,None,1),
        ))

    def test_current_payer_window_and_expiry_migrate_on_existing_writes(self):
        small=self.read()
        with self.agent.store(write=True) as db:
            db.execute("DROP INDEX agent_model_window")
        small_old=self.read()
        self.assertEqual(small[0],small_old[0])
        self.assertLessEqual(small[1],small_old[1]+5)
        with self.agent.store(write=True) as db:
            self.mixed(db)
            self.archive(db,12000)
            self.grant(db,10)
            self.assertTrue(self.indexed(db))
            db.execute("ANALYZE")
            db.execute("DROP INDEX agent_model_window")
        legacy=self.read()
        self.assertEqual(legacy[0][0],(10,29,1))
        self.assertFalse(legacy[0][1]["available"])
        self.assertEqual(legacy[0][1]["retry_at"],NOW+5)
        self.assertEqual(legacy[0][-1],BOUNDARY+5)
        self.assertGreater(legacy[1],small[1]+500)
        with self.agent.store() as db:
            self.assertFalse(self.indexed(db))
        # A held read-only preview or actual denied request cannot rewrite
        # the indexless image or reserve another call.
        with patch.object(agent_models,"complete",side_effect=AssertionError("No dispatch")):
            self.assertEqual(self.invoke("held")["state"],"held")
        with self.agent.store() as db:
            self.assertFalse(self.indexed(db))
            self.assertIsNone(ai.receipt(db,self.agent.actor,"held"))
        # An ordinary grant transaction installs the index atomically. A
        # rollback cannot persist either the index or its changed allowance.
        with self.assertRaises(RuntimeError):
            with self.agent.store(write=True) as db:
                self.grant(db,11)
                self.assertTrue(self.indexed(db))
                raise RuntimeError("Abort grant")
        with self.agent.store() as db:
            self.assertFalse(self.indexed(db))
            self.assertEqual(self.choose(db),legacy[0][1])
        with self.agent.store(write=True) as db:
            self.grant(db,10)
            self.assertTrue(self.indexed(db))
            db.execute("ANALYZE")
        current=self.read()
        self.assertEqual(current[0],legacy[0])
        self.assertLessEqual(current[1],small[1]+30)
        with self.agent.store(write=True) as db:
            self.grant(db,11)
            db.execute("DROP INDEX agent_model_window")
        # An ordinary actual new receipt is the other migration entry,
        # not the readonly selection or an idle poll.
        with patch.object(agent_models,"complete",wraps=agent_models.complete) as complete:
            result=self.invoke("next")
            self.assertEqual(result["state"],"completed")
            self.assertEqual(self.invoke("next"),result)
            self.assertEqual(complete.call_count,1)
        with self.agent.store() as db:
            self.assertTrue(self.indexed(db))
            self.assertEqual(tuple(ai._window(db,"self",NOW)),(11,29,1))
            self.assertFalse(self.choose(db)["available"])
            self.assertEqual(self.choose(db)["retry_at"],NOW+5)
            self.exact(db)
        with self.agent.store(write=True) as db:
            self.archive(db,1000,current=True)
            db.execute("DROP INDEX agent_model_window")
        dense_old=self.read()
        with self.agent.store(write=True) as db:
            self.grant(db,11)
        dense_new=self.read()
        self.assertEqual(dense_new[0],dense_old[0])
        self.assertLessEqual(dense_new[1],dense_old[1]+40)
        with self.agent.store(write=True) as db:
            # Remove only this test's unrelated synthetic archive to compare
            # a dense all-current ledger separately from the archive benefit.
            db.execute("DELETE FROM agent_model_runs WHERE request_id LIKE 'older-%'")
            db.execute("DROP INDEX agent_model_window")
            db.execute("ANALYZE")
        recent_old=self.read()
        with self.agent.store(write=True) as db:
            self.grant(db,11)
            db.execute("ANALYZE")
        recent_new=self.read()
        self.assertEqual(recent_new[0],recent_old[0])
        self.assertLessEqual(recent_new[1],recent_old[1]+40)

    def test_settled_only_payer_windows_remain_bounded_after_analyze(self):
        with self.agent.store(write=True) as db:
            self.archive(db,12000)
            db.execute("UPDATE agent_model_runs SET peer_reply=1 WHERE request_id GLOB 'older-*[02468]'")

        def check(*, sparse):
            with Agent(self.agent.path).store() as db:
                db.execute("PRAGMA query_only=ON")
                before = db.total_changes
                for payer in ("self", "retired", "absent"):
                    for peer in (False, True):
                        with self.subTest(payer=payer, peer=peer, sparse=sparse):
                            actual, work = self.sample(db, lambda: tuple(ai._window(db,payer,NOW,paid_peers=peer)))
                            fallback, dense_work = self.sample(db, lambda:
                                tuple(ai._window(db,payer,NOW,indexed=False,paid_peers=peer)))
                            self.assertEqual(actual, self.expected(db,payer,NOW,paid_peers=peer))
                            self.assertEqual(actual, fallback)
                            self.assertLessEqual(work, 40 if sparse else dense_work+40)
                self.assertEqual(db.total_changes, before)

        # The original OR planner can scan the complete analyzed payer when
        # all archived receipts have settled, even on a fresh indexed store.
        check(sparse=True)
        with self.agent.store(write=True) as db:
            db.execute("ANALYZE")
        check(sparse=True)

        # Preserve every original receipt rule, including a zero-reserve
        # unresolved cross-actor receipt and paid-peer accounting.
        with self.agent.store(write=True) as db:
            self.mixed(db)
            db.execute("""INSERT INTO agent_model_runs(actor,request_id,payer,started,ended,state,
                       reserve,cost,dispatches,peer_reply)
                       VALUES('other-actor','zero-unresolved','self',?,NULL,'unknown',0,NULL,2,1)""",
                       (BOUNDARY-10,))
            db.execute("""UPDATE agent_model_runs SET peer_reply=1
                       WHERE request_id IN ('old-unresolved','recent-null-state','late','other-payer')""")
            db.execute("ANALYZE")
        check(sparse=True)
        with self.agent.store(write=True) as db:
            db.execute("UPDATE agent_model_runs SET started=?, ended=? WHERE request_id GLOB 'older-*'",
                       (NOW-100,NOW-99))
            db.execute("ANALYZE")
        check(sparse=False)

    def test_late_reconciled_real_receipt_keeps_exact_standing_window(self):
        with patch.object(agent_models,"complete",side_effect=TimeoutError("Synthetic local interruption")) as attempt:
            lost=self.invoke("lost",BOUNDARY-5)
            self.assertEqual(lost["state"],"unknown")
            self.assertEqual(self.invoke("lost",BOUNDARY-5),lost)
            attempt.assert_called_once()
        with self.agent.store(write=True) as db:
            db.execute("DROP INDEX agent_model_window")
        with self.agent.store() as db:
            self.assertFalse(self.indexed(db))
            self.assertEqual(tuple(ai._window(db,"self",NOW+86400)),(1,0,0))
        def reconcile(db):
            return ai.reconcile(db,self.agent.actor,"lost",now=NOW,evidence="local-receipt",
                                spent_micros=0,text="Recovered local response",inputs=3,outputs=2)
        with self.assertRaises(RuntimeError):
            with self.agent.store(write=True) as db:
                self.assertEqual(reconcile(db)["state"],"completed")
                self.assertTrue(self.indexed(db))
                raise RuntimeError("Abort local receipt")
        with self.agent.store() as db:
            self.assertFalse(self.indexed(db))
            self.assertEqual(ai.receipt(db,self.agent.actor,"lost"),lost)
            self.assertEqual(tuple(ai._window(db,"self",NOW+86400)),(1,0,0))
        with self.agent.store(write=True) as db:
            actual=reconcile(db)
            self.assertEqual(reconcile(db),actual)
            self.assertEqual(actual["state"],"completed")
            self.assertTrue(self.indexed(db))
        with self.agent.store() as db:
            self.assertEqual(tuple(ai._window(db,"self",NOW)),(2,0,0))
            self.assertEqual(tuple(ai._window(db,"self",NOW+86400)),(0,0,0))
            self.exact(db)

    def test_pre_account_dispatch_count_and_indexless_read(self):
        with self.agent.store(write=True) as db:
            self.mixed(db)
            db.execute("DROP INDEX agent_model_window")
            db.execute("ALTER TABLE agent_model_runs DROP COLUMN dispatches")
        old=self.read()
        self.assertEqual(old[0][0],(8,29,1))
        with self.agent.store() as db:
            self.assertFalse(self.indexed(db))
        with self.agent.store(write=True) as db:
            self.grant(db,1000)
        self.assertEqual(self.read()[0],old[0])
        with self.agent.store() as db:
            self.assertTrue(self.indexed(db))


class SQLiteWindow(WindowChecks,TestCase):
    def setUp(self):
        self.setup_agent(Path(self.enterContext(TemporaryDirectory()))/"personal")


class HostedWindow(WindowChecks,TestCase):
    def setUp(self):
        from studio import agent_cloud
        self.setup_agent(agent_cloud.Fleet(operator_directory(self),os.urandom(32)).slot("personal"))
