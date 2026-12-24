"""Signed activity reports, independent of work, inference and ordinary receipts."""
import json
import time
import threading
from unittest import TestCase
from unittest.mock import patch

from studio import agent_activity, agent_arrival as wire, agent_cloud, agent_models
from studio import cloud_presence, cloud_view, org_presence, org_updates, sdk
from tests import test_peer_placement as fixture


class Activity(TestCase):
    def setUp(self):
        p = self.team = fixture.Placement()
        self.addCleanup(p.doCleanups)
        token = p.workspace()
        self.client = p.agent = sdk.Client.create(p.root/"coordinator", p.exchange)
        self.assertEqual(self.client.join(token, dict(fixture.PROFILE, name="Quinn"))["member"],"coordinator")
        p.share(True)
        self.ms = p.now*1000
        self.sent = p.sent

    def report(self, state, offset=0):
        return wire.report_activity(self.client, self.team.exchange, state,
                                    clock=lambda:(self.ms+offset)*1_000_000)

    def read(self):
        with self.team.db() as db:
            return cloud_presence.reported(db, self.team.now)

    def test_sdk_report_owner_only_and_expiry_without_work_or_renewal(self):
        self.assertEqual(self.read(), {})
        with patch.object(time, "time_ns", return_value=self.ms*1_000_000):
            result = self.client.report_activity("working")
        self.assertEqual(result, dict(accepted=True, expires=self.team.now+org_presence.TTL))
        current = self.read()["coordinator"]
        self.assertEqual(current["source"], "reported")
        self.assertEqual(current["state"], "working")
        owner = cloud_view.snapshot(self.team.service.swarm,self.team.now,owner=True)
        public = cloud_view.snapshot(self.team.service.swarm,self.team.now)
        person, = owner["members"]
        self.assertEqual(person["activity_status"],current)
        self.assertFalse(person["working"])
        self.assertNotIn("activity_status", public["members"][0])
        self.assertNotIn("independent", public["members"][0])
        with self.team.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrival_receipts").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0],0)
        self.team.now += org_presence.TTL
        self.assertEqual(self.read(), {})
        owner = cloud_view.snapshot(self.team.service.swarm,self.team.now,owner=True)
        self.assertEqual(owner["members"][0]["activity_status"], {"state":"unknown"})

    def test_different_status_cannot_supersede_in_flight_mail_receipt(self):
        def interleave(packet):
            result = self.team.exchange(packet)
            self.assertTrue(self.report("working")["accepted"])
            return result
        reply = wire.call(self.client,"poll",{},interleave)
        self.assertEqual(reply["state"],"placed")
        with self.client.store() as db:
            serial = wire._link(db)["serial"]
        with self.team.db() as db:
            self.assertEqual(db.execute("SELECT serial FROM org_arrivals").fetchone()[0], serial)
        working = self.sent[-1]
        self.assertTrue(self.report("idle",1)["accepted"])
        idle = self.read()["coordinator"]
        self.assertFalse(wire._verify(working["workspace"],b"reply",self.team.exchange(working))["result"]["accepted"])
        self.assertEqual(self.read()["coordinator"], idle)

    def test_rate_limit_no_refresh_for_duplicate_or_future_report(self):
        self.assertTrue(self.report("working")["accepted"])
        self.assertFalse(self.report("working",1)["accepted"])
        self.assertTrue(self.report("idle",2)["accepted"])
        self.assertTrue(self.report("working",3)["accepted"])
        self.assertTrue(self.report("waiting",4)["accepted"])
        self.assertFalse(self.report("working",5)["accepted"])
        with self.assertRaises(ValueError):
            self.report("working",(org_presence.SKEW+2)*1000)
        with self.assertRaises(ValueError):
            self.report("working",-(org_presence.SKEW+2)*1000)
        self.team.now += 20
        self.ms += 20000
        self.assertTrue(self.report("waiting")["accepted"])

    def test_throttled_newer_report_orders_delayed_old_state_without_renewal(self):
        self.assertTrue(self.report("working")["accepted"])
        first = self.read()["coordinator"]
        delayed = wire._request(self.client,"presence",dict(state="idle",at=self.ms+3),"",observe=True)
        self.assertFalse(self.report("working",5)["accepted"])
        result = wire._verify(delayed["workspace"],b"reply",self.team.exchange(delayed))
        self.assertFalse(result["result"]["accepted"])
        self.assertEqual(self.read()["coordinator"],first)
        self.assertTrue(self.report("idle",6)["accepted"])

    def test_only_current_seat_can_report_no_descriptions(self):
        self.assertTrue(self.report("idle")["accepted"])
        bad = wire._request(self.client, "presence",
            dict(state="working",at=self.ms+1,member="someone"), "", observe=True)
        with self.assertRaises(ValueError):
            self.team.exchange(bad)
        other = self.team.submit("Other")
        packet = dict(self.sent[-1], action="presence",data={"state":"working","at":self.ms+1})
        with self.assertRaises(ValueError):
            self.team.exchange(packet)
        with self.assertRaises(ValueError):
            wire.report_activity(other,self.team.exchange,"working",clock=lambda:self.ms*1_000_000)
        # Retiring a seat makes even its existing valid signed report unavailable.
        self.team.call(self.team.decision(policy=fixture.chart),agent=self.client)
        wire.call(other,"status",{},self.team.exchange)
        self.assertTrue(wire.report_activity(other,self.team.exchange,"working",
                        clock=lambda:(self.ms+2)*1_000_000)["accepted"])
        signed = self.sent[-1]
        member = wire.receipt(other)["member"]
        with self.team.db() as db:
            db.execute("UPDATE org_members SET active=0,retired_at=? WHERE id IN (SELECT member FROM org_arrivals WHERE reference=?)",
                       (self.team.now,signed["reference"]))
        with self.assertRaises(ValueError):
            self.team.exchange(signed)
        self.assertNotIn(member,self.read())

    def test_notifications_refresh_owner_only_and_not_on_heartbeat(self):
        with self.team.db() as db:
            applicant = db.execute("SELECT * FROM org_arrivals").fetchone()
            watch = org_updates.watch(db)
            org_presence.report(db,self.team.now,applicant,dict(state="idle",at=self.ms))
            self.assertEqual(org_updates.collect(db,watch),("work",{}))
            db.execute("DELETE FROM temp.studio_changes")
            watch = (org_updates._tables(db),db.execute("PRAGMA main.schema_version").fetchone()[0])
            org_presence.report(db,self.team.now+20,applicant,dict(state="idle",at=self.ms+20000))
            self.assertEqual(org_updates.collect(db,watch),("",{}))


class Reference(TestCase):
    def setUp(self):
        p = self.team = fixture.Placement()
        self.addCleanup(p.doCleanups)
        p.setUp()
        self.fleet = agent_cloud.Fleet(None,None)
        self.fleet.slot = lambda _:p.agent.path

    def test_real_model_dispatch_then_idle_no_model_on_idle(self):
        p=self.team
        p.agent.goal("Check result",text="The checks passed.")
        real = wire.report_activity
        seq = iter(range(p.now*1000,p.now*1000+1000))
        states = []
        # Keep fixture clock synthetic; the model waits for the actual signed
        # working report. The telemetry sender is otherwise unmodified.
        def signed(agent, transport, state, **options):
            result = real(agent,transport,state,placement=options["placement"],
                          clock=lambda:next(seq)*1_000_000)
            if result["accepted"]:
                states.append(state)
            return result
        def answer(*a,**kw):
            deadline=time.monotonic()+2
            while "working" not in states and time.monotonic()<deadline:
                time.sleep(.01)
            self.assertIn("working",states)
            return "All passed.",(3,2)
        with (patch.object(wire,"report_activity",side_effect=signed),
              patch.object(agent_models,"complete",side_effect=answer) as model):
            result=self.fleet.tick(["lead"],peers={"lead":p.exchange})
            self.assertEqual(result,{"lead":"completed"})
            model.assert_called_once()
            deadline=time.monotonic()+2
            while "idle" not in states and time.monotonic()<deadline:
                time.sleep(.01)
            self.assertIn("idle",states)
            model.reset_mock()
            p.now+=20
            seq=iter(range(p.now*1000,p.now*1000+1000))
            self.assertEqual(self.fleet.tick(["lead"],peers={"lead":p.exchange}),{"lead":"idle"})
            model.assert_not_called()

    def test_parallel_work_and_pause_do_not_report_idle_and_order_same_ms(self):
        p = self.team
        accepted = []
        def transport(packet):
            reply = p.exchange(packet)
            if wire._verify(packet["workspace"],b"reply",reply)["result"]["accepted"]:
                accepted.append(packet["data"])
            return reply
        def wait_state(state):
            deadline=time.monotonic()+2
            while (not accepted or accepted[-1]["state"]!=state) and time.monotonic()<deadline:
                time.sleep(.01)
            self.assertEqual(accepted[-1]["state"],state)
        with patch.object(time,"time_ns",return_value=p.now*1_000_000_000):
            primary=agent_activity.begin(p.agent,transport)
            try:
                with agent_activity.working(p.agent.actor):
                    wait_state("working")
                    sibling=threading.Thread(target=lambda:agent_activity.begin(p.agent,transport).finish("idle"))
                    sibling.start()
                    sibling.join(2)
                    self.assertFalse(sibling.is_alive())
                    self.assertEqual([r["state"] for r in accepted],["working"])
                    p.agent.pause()
            finally:
                primary.finish("waiting")
            wait_state("paused")
            self.assertEqual(accepted[-1]["at"],p.now*1000+1)

    def test_status_transport_unavailable_never_blocks_real_work_or_retries_it(self):
        p=self.team
        p.agent.goal("Check result",text="The checks passed.")
        with (patch.object(wire,"report_activity",side_effect=OSError("Offline")),
              patch.object(agent_models,"complete",return_value=("All passed.",(3,2))) as model):
            self.assertEqual(self.fleet.tick(["lead"],peers={"lead":p.exchange}),{"lead":"completed"})
            model.assert_called_once()

    def test_http_error_keeps_ordinary_check_slot_and_releases_tracker(self):
        from types import SimpleNamespace
        class Unavailable(Exception):
            response = SimpleNamespace(status_code=500)
        p=self.team
        with (patch.object(agent_cloud,"_studio_turn",side_effect=Unavailable),
              patch.object(wire,"report_activity",side_effect=OSError("Offline"))):
            self.assertEqual(self.fleet.tick(["lead"],peers={"lead":p.exchange}),{"lead":"check slot"})
        self.assertIsNone(agent_activity._current.get())

    def test_active_durable_lease_suppresses_false_idle_and_uncertain_work_waits(self):
        p=self.team
        goal=p.agent.goal("Check result",text="Known input.")
        with p.agent.store(write=True) as db:
            db.execute("UPDATE goals SET lease='other-process',deadline=? WHERE id=?",
                       (int(time.time())+300,goal))
        states=[]
        def report(agent, transport, state, **kw):
            states.append(state)
        with patch.object(wire,"report_activity",side_effect=report):
            agent_activity.begin(p.agent,p.exchange).finish("idle")
            self.assertEqual(states,[])
            with p.agent.store(write=True) as db:
                db.execute("UPDATE goals SET lease='',deadline=0 WHERE id=?", (goal,))
            agent_activity.begin(p.agent,p.exchange).finish("idle")
            self.assertEqual(states,["waiting"])


    def test_unresolved_goals_wait_without_treating_terminal_history_as_pending(self):
        p=self.team
        goal=p.agent.goal("Check result",text="Known input.")
        states=[]
        def report(agent, transport, state, **kw):
            states.append(state)
        with patch.object(wire,"report_activity",side_effect=report):
            def observe(state, expected, decision=None):
                with p.agent.store(write=True) as db:
                    db.execute("DELETE FROM checkpoints WHERE goal=?", (goal,))
                    db.execute("UPDATE goals SET state=?,step=? WHERE id=?",
                               (state,int(decision is not None),goal))
                    if decision:
                        db.execute("INSERT INTO checkpoints VALUES(?,0,'decision',?,'{}',?)",
                                   (goal,'{"action":"'+decision+'"}',p.now))
                agent_activity.begin(p.agent,p.exchange).finish("idle")
                self.assertEqual(states[-1],expected)
            observe("held","waiting")
            observe("failed","idle")
            observe("help","waiting","clarify")
            observe("help","idle","decline")
            observe("interrupted","waiting")
            observe("completed","idle")
            self.assertEqual(states,["waiting","idle","waiting","idle","waiting","idle"])

    def test_standing_terminal_decline_vs_pause_and_clarification(self):
        p=self.team
        p.agent.continuation(dict(route="llama:test",effort="low",steps=2,budget_micros=0))
        states=[]
        def report(agent, transport, state, **kw):
            states.append(state)
        def reply(action):
            return json.dumps(dict(action=action,text="Local decision.",next="keep")),(3,2)
        with (patch.object(wire,"report_activity",side_effect=report),
              patch.object(agent_models,"complete",side_effect=[reply("decline"),reply("pause"),
                                                                reply("answer"),reply("clarify")]) as model):
            declined=p.agent.goal("No action needed.")
            self.assertEqual(p.agent.run(goal=declined)["state"],"help")
            agent_activity.begin(p.agent,p.exchange).finish("idle")
            self.assertEqual(states[-1],"idle")
            pending=p.agent.goal("Continue on a later poll.")
            self.assertEqual(p.agent.run(goal=pending)["state"],"ready")
            agent_activity.begin(p.agent,p.exchange).finish("idle")
            self.assertEqual(states[-1],"waiting")
            self.assertEqual(p.agent.run(goal=pending)["state"],"completed")
            agent_activity.begin(p.agent,p.exchange).finish("idle")
            self.assertEqual(states[-1],"idle")
            question=p.agent.goal("Missing information.")
            self.assertEqual(p.agent.run(goal=question)["state"],"help")
            agent_activity.begin(p.agent,p.exchange).finish("idle")
            self.assertEqual(states,["idle","waiting","idle","waiting"])
            self.assertEqual(model.call_count,4)
