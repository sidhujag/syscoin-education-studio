"""Due managed-session receipt claims ignore settled audit history."""
from contextlib import contextmanager
import sqlite3
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference as ai, agent_local, agent_managed as managed
from studio import agent_model_pool as pools, agent_session_plan as plan, agent_store


NOW=1_800_000_000
ENTRY=dict(public=False,efforts=["low"])
ARGS=dict(brief="Check a fictional arithmetic result.",cents=8)


class Registry:
    def __init__(self,actor="a"*32):
        self.db=sqlite3.connect(":memory:")
        self.db.row_factory=sqlite3.Row
        self.actor=actor
        self.path=None
        for sql in ai._SCHEMA:
            self.db.execute(sql)
        self.db.commit()

    @contextmanager
    def store(self,write=False):
        if not write:
            yield self.db
            return
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield self.db
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def reserve(self,operation):
        # Isolate only the existing grant/provider-selection boundary.
        # The real reservation writer creates all local request tables,
        # indexes, nonce/handle, lease and the original charged request.
        key="synthetic-provider-fixture"
        grant=dict(route="openai:synthetic",payer="fixture",epoch=1,generation="generation",
                   key_env="FIXTURE_ONLY",pin="pin",calls=100,budget=None)
        with (patch.object(managed,"_grants",return_value=[grant]),patch.object(managed,"_offer",return_value=ENTRY),
              patch.object(ai,"receipt",return_value=None),patch.object(ai,"_window",return_value=(0,0,0)),
              patch.object(ai,"remaining_calls",return_value=100),patch.object(ai,"_credentials",return_value=([key],"pin")),
              patch.object(ai,"_record"),patch.object(plan,"choose",return_value={}),
              patch.object(plan,"selected",return_value=[]),patch.object(pools,"separate",return_value=False),
              patch.object(pools,"select",return_value=key)):
            job,fresh=managed._reserve(self,ENTRY,"Fictional work",ARGS,operation,lambda db:True)
            if not fresh:
                raise AssertionError("Expected actual fresh reservation.")
        return job

    def settle(self,job,**kw):
        # Unrelated expense posting is already covered by signed session
        # tests. The real receipt/queue writer is not mocked.
        with patch.object(ai,"_record") as record:
            managed._settle(self,job,**kw)
        return record.call_count

    def read(self,request):
        return self.db.execute(managed._QUERY,(self.actor,request)).fetchone()

    def copy(self,template,i,*,state="failed",due=-1,actor=None,keep_plan=True):
        old=template["request"]
        req=managed._request(f"copy-{i}")
        sandbox=dict(self.db.execute("SELECT * FROM agent_sandboxes WHERE request=?",(old,)).fetchone())
        nonce=format(i+1,"032x")
        sandbox.update(request=req,nonce=nonce,handle=managed._handle(nonce),due=due,lease="")
        self.db.execute("INSERT INTO agent_sandboxes VALUES("+",".join("?" for _ in sandbox)+")",tuple(sandbox.values()))
        run=dict(self.db.execute("SELECT * FROM agent_model_runs WHERE actor=? AND request_id=?",
                                  (self.actor,old)).fetchone())
        who=actor or self.actor
        # Retained settled calls span many rolling allowance windows.
        # Synthetic multiple unresolved controls use independent payers.
        started=NOW-60 if state=="unknown" else NOW-86400*(i//50+1)-2*(i%50)
        if state=="unknown":
            run.update(payer=f"fixture-{i}",reason="Awaiting the sandbox receipt.")
        run.update(actor=who,request_id=req,usage_ref="personal:"+agent_store.digest([who,req]),
                   state=state,started=started,ended=None if state=="unknown" else started+1,
                   cost=None if state=="unknown" else 0)
        self.db.execute("INSERT INTO agent_model_runs VALUES("+",".join("?" for _ in run)+")",tuple(run.values()))
        if keep_plan:
            saved=dict(self.db.execute("SELECT * FROM agent_session_plans WHERE request=?",(old,)).fetchone())
            saved.update(request=req)
            self.db.execute("INSERT INTO agent_session_plans VALUES(?,?,?,?)",tuple(saved.values()))
        return req


class DueClaims(TestCase):
    def setUp(self):
        self.clock=self.enterContext(patch.object(agent_local,"now",return_value=NOW))

    def registry(self):
        db=Registry()
        self.addCleanup(db.db.close)
        return db

    def check(self,db,expected,*,bounded=True):
        ticks=[]
        db.db.set_progress_handler(lambda:ticks.append(1) or 0,100)
        try:
            job=managed._claim(db)
        finally:
            db.db.set_progress_handler(None,0)
        self.assertEqual(job["request"] if job else None,expected)
        self.last_blocks=len(ticks)
        if bounded:
            self.assertLessEqual(self.last_blocks,12)
        return job

    def test_retained_due_seek_fresh_and_analyzed(self):
        for analyzed in (False,True):
            with self.subTest(analyzed=analyzed):
                db=self.registry()
                first=db.reserve("seed")
                self.assertEqual(db.settle(first,state="failed",spent=0),1)
                settled=db.read(first["request"])
                self.assertEqual((settled["state"],settled["due"],settled["lease"]),("failed",-1,""))
                with self.subTest(kind="install"):
                    self.assertTrue(db.db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_sandbox_due'").fetchone())
                for i in range(3000):
                    db.copy(settled,i)
                ordinary=dict(db.db.execute("SELECT * FROM agent_model_runs WHERE request_id=?",
                                             (first["request"],)).fetchone())
                ordinary.update(request_id="ordinary-unrelated",usage_ref="ordinary-unused",kind="ordinary",
                                state="unknown",payer="independent-payer",route="llama:local-native",
                                started=NOW-60,ended=None,cost=None,reason="Awaiting the model receipt.",
                                tools="[]")
                db.db.execute("INSERT INTO agent_model_runs VALUES("+",".join("?" for _ in ordinary)+")",tuple(ordinary.values()))
                db.db.commit()
                if analyzed:
                    db.db.execute("ANALYZE")
                    db.db.commit()
                with self.subTest(kind="empty"):
                    self.check(db,None)
                # Only a known current due receipt can be selected; equal
                # due times retain reservation order. These small synthetic
                # controls also model damaged or foreign matching data.
                bad1=db.copy(settled,10000,state="unknown",due=NOW-1,actor="b"*32)
                bad2=db.copy(settled,10001,state="unknown",due=NOW-1,keep_plan=False)
                bad3=db.copy(settled,10002,state="unknown",due=-1)
                one=db.copy(settled,10003,state="unknown",due=NOW)
                two=db.copy(settled,10004,state="unknown",due=NOW)
                future=db.copy(settled,10005,state="unknown",due=NOW+3600)
                db.db.commit()
                for key in (one,two):
                    # Each count failure remains an isolated subcase so all
                    # actual lifecycle and selection controls still run.
                    job=self.check(db,key,bounded=False)
                    with self.subTest(kind="due",request=key):
                        self.assertLessEqual(self.last_blocks,12)
                    self.assertIsNotNone(job["lease"])
                    self.assertEqual(db.settle(job,state="failed",spent=0),1)
                    self.assertEqual(db.read(key)["due"],-1)
                with self.subTest(kind="future-and-ineligible"):
                    self.check(db,None)
                self.assertEqual(db.read(future)["due"],NOW+3600)
                self.assertEqual(db.read(bad2)["due"],NOW-1)
                self.assertEqual(db.read(bad3)["due"],-1)
                self.assertIsNone(managed._claim(db,request=bad1))
                self.assertIsNone(managed._claim(db,request=bad2))
                self.assertIsNone(managed._claim(db,request=future))

    def test_expired_lease_transient_then_terminal_and_no_index(self):
        db=self.registry()
        self.assertIsNone(managed._claim(db))
        job=db.reserve("worker")
        # Fresh reservation still owns its original active lease.
        self.assertIsNone(managed._claim(db))
        self.clock.return_value=NOW+managed._LEASE
        claimed=self.check(db,job["request"])
        self.assertNotEqual(claimed["lease"],job["lease"])
        self.assertEqual(db.settle(job,state="failed",spent=0),0)
        self.assertEqual(db.read(job["request"])["lease"],claimed["lease"])
        self.assertEqual(db.settle(claimed,spent=None,state="failed",delay=5),0)
        waiting=db.read(job["request"])
        self.assertEqual((waiting["state"],waiting["due"],waiting["lease"]),
                         ("unknown",self.clock.return_value+5,""))
        self.assertIsNone(managed._claim(db))
        # Same correctness for a table without the new optional index; no
        # read-path DDL, index hint, or alternate authorization branch.
        db.db.execute("DROP INDEX IF EXISTS agent_sandbox_due")
        db.db.commit()
        self.clock.return_value+=5
        again=self.check(db,job["request"],bounded=False)
        self.assertEqual(db.settle(again,state="failed",spent=0),1)
        self.assertIsNone(managed._claim(db))
        self.assertEqual(db.read(job["request"])["due"],-1)
