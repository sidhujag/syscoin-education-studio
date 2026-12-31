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
