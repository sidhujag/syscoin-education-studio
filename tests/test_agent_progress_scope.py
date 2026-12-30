"""Bound current owner progress across prior placements in one local worker."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_memory
from studio.agent import Agent


class ProgressScopeIndex(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("Offline only.")))
        self.agent = Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker", "Local worker")
        self.agent.memory(enabled=True)
        with self.agent.store(write=True) as db:
            agent_arrival.seed(db)
            self.prior = self.place(db,"prior")
        self.old = self.agent.goal("Prior placement work")
        with self.agent.store(write=True) as db:
            self.assertEqual(db.execute("SELECT scope FROM agent_goal_scope WHERE goal=?",(self.old,)).fetchone()[0],self.prior)
            # Fictional prior local goals retained after leaving a placement.
            self.goals(db,[(f"{i+1:032x}", "ready", "answer", 0, i) for i in range(6000)],self.prior)
            db.execute("UPDATE arrival_link SET state='left'")
            self.current = self.place(db,"current")
            self.assertNotEqual(self.current,self.prior)
        self.new = self.agent.goal("Current placement work")

    def place(self, db, label):
        # The reader uses the already verified local placement only. No
        # server request or actual application is necessary for this fixture.
        db.execute("""UPDATE arrival_link
            SET workspace=?,reference=?,origin=?,member=?,state='placed'""",(label,)*4)
        return agent_memory.owner(db)

    def goals(self, db, rows, scope):
        db.executemany("""INSERT INTO goals(id,objective,brief,memories,context,tool,arguments,
            state,phase,step,created,reason,result)
            VALUES(?,'Synthetic work','','[]','private','','null',?,?,?,?, '', '')""",rows)
        db.executemany("INSERT INTO originated VALUES(?)",[(r[0],) for r in rows])
        db.executemany("INSERT INTO agent_goal_scope VALUES(?,?)",[(r[0],scope) for r in rows])

    def check_progress(self, *, analyze):
        with self.agent.store(write=True) as db:
            self.assertEqual(db.execute("SELECT scope FROM agent_goal_scope WHERE goal=?",(self.new,)).fetchone()[0],self.current)
            db.execute("UPDATE goals SET created=0 WHERE id=?",(self.new,))
            rows=[(f"{7000+i:032x}","ready","answer",0,100+i) for i in range(40)]
            # Valid terminal/held states, an invalid phase and a withdrawn
            # result. Checkpoint time outranks creation time; ties use rowid.
            rows.extend((f"{8000+i:032x}",state,phase,step,created)
                        for i,(state,phase,step,created) in enumerate((
                ("completed","done",1,200),("failed","answer",0,201),
                ("help","answer",0,202),("loop_ready","iterate",0,203),
                ("unknown","answer",0,204),("held","answer",0,205),
                ("ready","invalid",0,99999),("completed","done",1,99998),
                ("help","answer",1,206),("held","answer",1,207))))
            self.goals(db,rows,self.current)
            db.executemany("""INSERT INTO checkpoints(goal,step,phase,value,receipt,recorded)
                VALUES(?,0,'answer','null','{}',?)""",
                ((f"{8000:032x}",1000),(f"{8008:032x}",2000),(f"{8009:032x}",2000)))
            db.execute("""INSERT INTO selected VALUES('withdrawn-work','result',?,'proof','fictional',
                1,'withdrawn','',1)""",(f"{8007:032x}",))
            if analyze:
                db.execute("ANALYZE")
            elif db.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_stat1'").fetchone():
                self.assertIsNone(db.execute("SELECT 1 FROM sqlite_stat1 WHERE tbl='agent_goal_scope'").fetchone())
        with self.agent.store() as db:
            ticks=[]
            before=db.total_changes
            db.set_progress_handler(lambda:ticks.append(1) or 0,100)
            try:
                result=agent_memory.progress(db,self.current)
            finally:
                db.set_progress_handler(None,0)
            self.assertEqual(db.total_changes,before)
            self.assertEqual(result,dict(counts=dict(ready=42,completed=1,failed=1,help=2,unknown=1,held=2),
                latest=dict(state="held",phase="answer",step=1,created=207,last_checkpoint=2000)))
            self.assertLessEqual(len(ticks),150)
            self.assertEqual(agent_memory.progress(db,"not-a-scope"),{})
            self.assertEqual(agent_memory.progress(db,""),{})
            self.assertEqual(agent_memory.progress(db,self.prior)["counts"],{"ready":6001})
            self.assertEqual(db.execute("SELECT count(*) FROM agent_goal_scope WHERE scope=?",(self.prior,)).fetchone()[0],6001)

    def test_fresh_current_progress_ignores_prior_placements(self):
        self.check_progress(analyze=False)

    def test_analyzed_current_progress_ignores_prior_placements(self):
        self.check_progress(analyze=True)
