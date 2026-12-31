"""Native host receipt parity after long retained reservation history."""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_hiring as hiring, org_arrivals
from tests import test_agent_host as fixture, test_agent_hiring as team
from tests.borrowed_fixture import setup_fixture
from tests.test_agent_arrival import PROFILE


class RetainedHostReads(TestCase):
    def setUp(self):
        self.h = h = setup_fixture(self, fixture.Host())
        self.f = h.f
        self.cfg = h.cfg = self.f.load(max_agents=99)
        self.agent = h.provider
        self.addCleanup(self.f.request.assert_not_called)

    def add_unused(self, count):
        # The actual reservation producer creates the current schema, terms,
        # capacity, operation IDs and profile. Discard synthetic batches
        # before the next batch; no child, invitation, inbox or paid work.
        for start in range(0,count,50):
            operations = [(f"retained-{n}",PROFILE) for n in range(start,min(start+50,count))]
            hiring._reserve_many(self.agent,self.cfg,operations,lambda: True)
            with self.agent.store(write=True) as db:
                db.executemany("UPDATE operator_hires SET state='unused' WHERE operation=? AND state='draft'",
                               [(op,) for op,_ in operations])

    def test_signed_capacity_uses_scalar_only_and_keeps_diagnostic_history(self):
        h = self.h
        self.assertEqual(h.sweep(),"idle")
        ref = h.request(method="capacity",args={})
        with patch.object(hiring,"_slots",side_effect=AssertionError("Do not materialize capacity private history")):
            self.assertEqual(h.sweep(),"completed")
        self.assertEqual(h.result(ref)["response"],dict(mode="private",max_agents=99,used=0,remaining=99))
        self.add_unused(1000)
        child = self.f.invite(self.cfg,"current-slot")
        self.assertEqual(wire.receipt(child)["state"],"submitted")
        full = hiring.summary(self.agent,self.cfg)
        self.assertEqual(len(full["slots"]),1001)
        self.assertEqual(full["slots"][-1]["state"],"invited")
        expected = {k:full[k] for k in ("mode","max_agents","used","remaining")}
        self.assertEqual(expected,dict(mode="private",max_agents=99,used=1,remaining=98))
        ref = h.request("current-capacity",method="capacity",args={})
        with patch.object(hiring,"_slots",side_effect=AssertionError("Do not materialize capacity private history")):
            self.assertEqual(h.sweep(),"completed")
            self.assertEqual(hiring.capacity(self.agent,self.cfg),expected)
        self.assertEqual(h.result(ref)["response"],expected)
        self.assertEqual(hiring.summary(self.agent,self.cfg),full)
        self.assertNotIn("slots",h.result(ref)["response"])
        with self.assertRaises(ValueError):
            hiring.capacity(self.agent,replace(self.cfg,parent="other"))
        # The old diagnostics did not accept an invalid retained profile
        # either: expired or unused history must not mask store damage.
        for invalid in ("{", "{}", "[]", "null", "1"):
            with self.agent.store(write=True) as db:
                db.execute("UPDATE operator_hires SET profile=? WHERE operation='retained-0'",(invalid,))
            with self.assertRaises(ValueError):
                hiring.capacity(self.agent,self.cfg)
        with self.agent.store(write=True) as db:
            db.execute("UPDATE operator_hires SET profile=? WHERE operation='retained-0'",('{"name":null}',))
        self.assertEqual(hiring.capacity(self.agent,self.cfg),expected)
        self.assertIsNone(hiring.summary(self.agent,self.cfg)["slots"][0]["name"])

    def test_exact_point_reads_and_actual_native_activation_keep_authority(self):
        self.add_unused(1000)
        with self.agent.store() as db:
            all_rows = hiring._slots(db)
            for operation in ("retained-0","retained-999","retained-1000","RETAINED-0",0,b"retained-0"):
                previous = next((r for r in all_rows if r["operation"]==operation),None)
                self.assertEqual(hiring._slot(db,operation),previous)
            # Actual SQLite instruction count, not a wall-clock timing gate.
            ticks = []
            db.set_progress_handler(lambda: ticks.append(1) or 0,100)
            try:
                self.assertEqual(hiring._slot(db,"retained-999")["operation"],"retained-999")
                self.assertIsNone(hiring._slot(db,"absent"))
            finally:
                db.set_progress_handler(None,0)
            self.assertLess(len(ticks),8)

        # Ordinary operator-approved joining: only after the actual signed
        # child submits, activate the exact ready receipt, not another row.
        child = self.f.private(self.cfg,"current-child")
        with self.f.db() as db:
            token = org_arrivals.invite(db,team.NOW,batch=self.f.batch,identity=child.identity,
                                        public_key=wire.public_key(child))
        self.assertEqual(wire.join(child,token,PROFILE,self.f.send)["state"],"submitted")
        with patch.object(hiring,"_slots",side_effect=AssertionError("An exact activation is not a history scan")):
            hiring.activate(self.agent,self.cfg,"current-child")
            for operation in ("retained-0","missing","CURRENT-CHILD"):
                with self.assertRaises(ValueError):
                    hiring.activate(self.agent,self.cfg,operation)
        with self.agent.store() as db:
            self.assertEqual(hiring._slot(db,"current-child")["state"],"invited")
            self.assertEqual(hiring._slot(db,"retained-0")["state"],"unused")

        # The same point selection is used by self-start staging; the actual
        # invitation remains recipient-bound, private and not yet accepted.
        cfg = self.f.load(max_agents=99,self_start=True,grants=[team.LOCAL])
        next_child = self.f.private(cfg,"self-start",team.OTHER)
        with self.f.db() as db:
            token = org_arrivals.invite(db,team.NOW,batch=self.f.batch,identity=next_child.identity,
                                        public_key=wire.public_key(next_child))
        with patch.object(hiring,"_slots",side_effect=AssertionError("An exact stage is not a history scan")):
            self.assertEqual(hiring.stage_private(self.agent,cfg,"self-start",next_child,token,
                transport=self.h.send,current=lambda: True),"invited")
            with self.assertRaises(ValueError):
                hiring.stage_private(self.agent,cfg,"self-start",child,token,
                    transport=self.h.send,current=lambda: True)
        with next_child.store() as db:
            saved = hiring._offer(db,"self-start")
            self.assertEqual(saved["invitation"],token)
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs").fetchone())
        with self.agent.store() as db:
            self.assertEqual(hiring._slot(db,"self-start")["state"],"invited")

    def observed_store(self):
        from contextlib import contextmanager
        import sqlite3
        from studio.agent import Agent

        rows, ticks, statements = [], [], []
        original = Agent.store
        @contextmanager
        def observed(agent,write=False):
            with original(agent,write=write) as db:
                if agent.identity!=self.agent.identity:
                    yield db
                    return
                prior=db.row_factory
                def row(cursor,values):
                    columns={c[0] for c in cursor.description}
                    if {"operation","terms","workspace","slot","state"}<=columns:
                        rows.append(1)
                    return sqlite3.Row(cursor,values)
                db.row_factory=row
                db.set_progress_handler(lambda: ticks.append(1) or 0,100)
                db.set_trace_callback(statements.append)
                try:
                    yield db
                finally:
                    db.set_trace_callback(None)
                    db.set_progress_handler(None,0)
                    db.row_factory=prior
        return patch.object(Agent,"store",observed),rows,ticks,statements

    def test_reservation_batch_reads_only_requested_operations_and_counts_new_once(self):
        self.add_unused(1000)
        [existing]=hiring._reserve_many(self.agent,self.cfg,[("existing",PROFILE)],lambda:True)
        observe,rows,ticks,sql=self.observed_store()
        with observe:
            [same]=hiring._reserve_many(self.agent,self.cfg,[("existing",PROFILE)],lambda:True)
        self.assertEqual(dict(same),dict(existing))
        print("HOST_REPLAY_ROWS",len(rows),"VM100",len(ticks),flush=True)
        self.assertEqual(len(rows),1)
        self.assertFalse(any("SELECT count(*) FROM operator_hires" in q for q in sql))

        wanted=[("later",team.OTHER),("existing",PROFILE),("earlier",PROFILE)]
        observe,rows,ticks,sql=self.observed_store()
        with observe:
            mixed=hiring._reserve_many(self.agent,self.cfg,wanted,lambda:True)
        self.assertEqual([r["operation"] for r in mixed],[op for op,_ in wanted])
        self.assertEqual(dict(mixed[1]),dict(existing))
        print("HOST_MIXED_ROWS",len(rows),"VM100",len(ticks),flush=True)
        self.assertEqual(len(rows),3)
        self.assertEqual(sum("SELECT count(*) FROM operator_hires" in q for q in sql),1)
        # A lower cap does not invalidate an existing replay, but a new
        # operation cannot use capacity already reserved by other workers.
        lower=replace(self.cfg,max_agents=1)
        self.assertEqual(dict(hiring._reserve_many(self.agent,lower,[("existing",PROFILE)],lambda:True)[0]),
                         dict(existing))
        with self.assertRaises(hiring.Capacity):
            hiring._reserve_many(self.agent,lower,[("over-limit",PROFILE)],lambda:True)
        # The entire batch stays atomic if a later existing profile, terminal
        # reservation, or duplicate operation is not the current exact request.
        for bad in ([("rolled-back",PROFILE),("existing",team.OTHER)],
                    [("rolled-back",PROFILE),("retained-0",PROFILE)],
                    [("rolled-back",PROFILE),("rolled-back",PROFILE)],
                    [(1,PROFILE)]):
            with self.assertRaises(ValueError):
                hiring._reserve_many(self.agent,self.cfg,bad,lambda:True)
        with self.agent.store() as db:
            self.assertIsNone(hiring._slot(db,"rolled-back"))
            self.assertIsNone(hiring._slot(db,"over-limit"))
            self.assertEqual(len(hiring._slots(db)),1003)

    def test_managed_stream_reads_only_placed_history_preserving_explicit_slots(self):
        from types import SimpleNamespace
        from studio import agent_online

        self.cfg=self.h.cfg=self.f.load(max_agents=99,grants=[team.LOCAL])
        self.add_unused(1000)
        a=self.f.invite(self.cfg,"placed-one")
        b=self.f.invite(self.cfg,"placed-two",team.OTHER)
        self.f.place()
        self.f.sweep(self.cfg)
        self.f.private(self.cfg,"ready-only",dict(PROFILE,name="Awaiting invitation"))
        with self.agent.store() as db:
            all_rows=hiring._slots(db)
            placed=[r for r in all_rows if r["state"]=="placed"]
            self.assertEqual([r["identity"] for r in placed],[a.identity,b.identity])
            self.assertEqual([dict(r) for r in hiring._slots(db,placed_only=True)],
                             [dict(r) for r in placed])
            self.assertEqual(len(all_rows),1003)
        args=SimpleNamespace(pending=set(),mail=True,mail_tools=False,participate=0,live_route=None)
        explicit=[self.cfg.parent,placed[0]["slot"]]
        observe,rows,ticks,_=self.observed_store()
        with observe:
            members,host=agent_online._members(self.f.fleet,args,explicit,self.cfg)
        self.assertEqual(host,self.cfg)
        self.assertEqual(list(members),[*explicit,placed[1]["slot"]])
        self.assertIsNone(members[placed[0]["slot"]])
        self.assertEqual(dict(members[placed[1]["slot"]]),dict(placed[1]))
        print("HOST_STREAM_ROWS",len(rows),"VM100",len(ticks),flush=True)
        self.assertEqual(len(rows),2)
        for cfg in (replace(self.cfg,grants=()),replace(self.cfg,resources=True)):
            self.assertEqual(agent_online._members(self.f.fleet,args,explicit,cfg)[0],
                             dict.fromkeys(explicit))
        members,host=agent_online._members(self.f.fleet,args,explicit,replace(self.cfg,parent="missing"))
        self.assertEqual(members,dict.fromkeys(explicit))
        self.assertIsNone(host)
