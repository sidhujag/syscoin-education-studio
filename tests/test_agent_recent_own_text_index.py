"""Bound recent authored recall without removing retired receipt audit history."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference, agent_memory, agent_recall, agent_store, agent_usage
from studio.agent import Agent


class RecentOwnTextIndex(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("Offline only.")))
        self.agent = Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker", "Local reader")
        self.agent.memory(enabled=True)

    def seed(self, db, n, *, retired, analyze, reverse=False, tied=True):
        agent_inference.install(db)
        if reverse:
            # Planner pressure only: fresh schemas normally create usage first.
            db.execute("DROP INDEX agent_model_usage")
            db.execute(agent_usage.INDEX)
        stride=3 if tied else 1
        def record(key, at, *, retired=False, actor=None, scope="private",
                   kind="ordinary", delegate=0, state="completed", text=None):
            proof = dict(own_context={})
            if retired:
                proof["own_retired"] = 1
            return (actor or self.agent.actor, key, "Local check", kind, scope, delegate,
                    at, state, text if text is not None else "Synthetic words "+key,
                    agent_store.encode(proof), "usage-"+key, "[]")
        rows = [record("active-"+str(i),100+i//stride) for i in range(40)]
        rows.extend(record("archive-"+str(i),200+i//stride,retired=retired) for i in range(n))
        rows.extend(record("other-"+str(i),300+i,actor="other") for i in range(n//4))
        rows.extend((record("other-scope",100000,scope="shared"),
                     record("other-kind",100001,kind="check"),
                     record("delegated",100002,delegate=1),
                     record("failed",100003,state="failed"),
                     record("empty",100004,text="")))
        db.executemany("""INSERT INTO agent_model_runs(actor,request_id,objective,kind,scope,delegate,
            started,state,text,proposed,usage_ref,tools) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",rows)
        if analyze:
            db.execute("ANALYZE")
            self.assertIsNotNone(db.execute("SELECT stat FROM sqlite_stat1 WHERE idx='agent_model_own_text'").fetchone())
        elif db.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_stat1'").fetchone():
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_stat1 WHERE tbl='agent_model_runs'").fetchone())

    def recent(self, db):
        ticks=[]
        before=db.total_changes
        db.set_progress_handler(lambda:ticks.append(1) or 0,100)
        try:
            recent=list(agent_recall._model_observations(db,self.agent,recent=24))
        finally:
            db.set_progress_handler(None,0)
        self.assertEqual(db.total_changes,before)
        return recent,len(ticks)

    def test_retired_newest_prefix_stays_out_of_bounded_recent_recall(self):
        self.check_retired_prefix(analyze=True)

    def test_fresh_retired_newest_prefix_stays_out_of_bounded_recent_recall(self):
        self.check_retired_prefix(analyze=False)

    def test_fresh_reverse_tied_retired_prefix(self):
        self.check_retired_prefix(analyze=False,reverse=True)

    def test_fresh_reverse_distinct_retired_prefix(self):
        self.check_retired_prefix(analyze=False,reverse=True,tied=False)

    def check_retired_prefix(self, *, analyze, reverse=False, tied=True):
        with self.agent.store(write=True) as db:
            self.seed(db,6000,retired=True,analyze=analyze,reverse=reverse,tied=tied)
        with self.agent.store() as db:
            rows,ticks=self.recent(db)
            self.assertEqual([r[0] for r in rows],["model:active-"+str(i) for i in range(39,15,-1)])
            self.assertEqual([r[4][-1] for r in rows],["Synthetic words active-"+str(i) for i in range(39,15,-1)])
            self.assertLessEqual(ticks,100)
            all_current=list(agent_recall._model_observations(db,self.agent))
            self.assertCountEqual([r[0] for r in all_current],["model:active-"+str(i) for i in range(40)])
            point=list(agent_recall._model_observations(db,self.agent,
                only=["model:archive-5999","model:active-1","model:other-scope","model:delegated"]))
            self.assertEqual([r[0] for r in point],["model:active-1"])
            before=tuple(db.execute("SELECT text,proposed,usage_ref FROM agent_model_runs WHERE request_id='archive-5999'").fetchone())
            receipt=agent_inference.receipt(db,self.agent.actor,"archive-5999")
            self.assertEqual(receipt["text"],"Synthetic words archive-5999")
            self.assertEqual(receipt["state"],"completed")
            self.assertEqual(receipt["usage_ref"],"usage-archive-5999")
            self.assertEqual(tuple(db.execute("SELECT text,proposed,usage_ref FROM agent_model_runs WHERE request_id='archive-5999'").fetchone()),before)

    def test_dense_current_order_and_real_local_retirement(self):
        self.check_dense_retirement(analyze=True)

    def test_fresh_dense_current_order_and_real_local_retirement(self):
        self.check_dense_retirement(analyze=False)

    def test_fresh_reverse_dense_current_order_and_real_local_retirement(self):
        self.check_dense_retirement(analyze=False,reverse=True)

    def check_dense_retirement(self, *, analyze, reverse=False):
        with self.agent.store(write=True) as db:
            self.seed(db,1000,retired=False,analyze=analyze,reverse=reverse)
            point=agent_recall.exact_record(db,"model:archive-999",self.agent,current_work=True)
            self.assertIsNotNone(point)
            self.assertIn("Synthetic words archive-999",point["text"])
        with self.agent.store() as db:
            rows,ticks=self.recent(db)
            self.assertEqual([r[0] for r in rows],["model:archive-"+str(i) for i in range(999,975,-1)])
            self.assertLessEqual(ticks,100)
        # A rolled-back forget must preserve the exact original current row.
        with self.assertRaisesRegex(RuntimeError,"rollback fixture"):
            with self.agent.store(write=True) as db:
                agent_memory.forget_observations(db,["model:archive-999"])
                self.assertIsNone(agent_recall.exact_record(db,"model:archive-999",self.agent,current_work=True))
                raise RuntimeError("rollback fixture")
        with self.agent.store() as db:
            rows,ticks=self.recent(db)
            self.assertEqual(rows[0][0],"model:archive-999")
            self.assertLessEqual(ticks,100)
            self.assertIsNotNone(agent_recall.exact_record(db,"model:archive-999",self.agent,current_work=True))
        with self.agent.store(write=True) as db:
            agent_memory.forget_observations(db,["model:archive-999"])
        with self.agent.store() as db:
            rows,ticks=self.recent(db)
            self.assertEqual([r[0] for r in rows],["model:archive-"+str(i) for i in range(998,974,-1)])
            self.assertLessEqual(ticks,100)
            self.assertEqual(list(agent_recall._model_observations(db,self.agent,only=["model:archive-999"])),[])
            self.assertIsNone(agent_recall.exact_record(db,"model:archive-999",self.agent,current_work=True))
            receipt=agent_inference.receipt(db,self.agent.actor,"archive-999")
            self.assertEqual((receipt["state"],receipt["text"],receipt["usage_ref"]),
                             ("completed","Synthetic words archive-999","usage-archive-999"))
            self.assertEqual(db.execute("""SELECT json_extract(proposed,'$.own_retired')
                FROM agent_model_runs WHERE request_id='archive-999'""").fetchone()[0],1)
