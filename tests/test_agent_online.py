"""Pushes are wake hints, never an instruction, credential or budget."""
from contextlib import nullcontext
from pathlib import Path
import threading
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_arrival as wire, agent_cloud, agent_models, agent_online as online, agent_worker
from tests import test_agent_team as team, test_agent_hiring as hiring, test_agent_resource_turn as resources


class Wake(TestCase):
    def setUp(self):
        self.t = t = team.Team()
        self.addCleanup(t.doCleanups)
        t.setUp()
        t.cohort(3)
        self.inbox = online.Inbox()
        self.argv = [hiring.PARENT, "--parallel", "2", "--serve-resources", str(t.f.root / "team.json")]
        self.enterContext(patch.object(agent_cloud, "deployment", side_effect=lambda: nullcontext(t.f.fleet)))
        self.enterContext(patch.object(wire, "https", return_value=t.send))
        self.model = self.enterContext(patch.object(agent_models, "complete", return_value=("Checking.", (4, 2))))

    def test_target_only_and_coalesced_during_response(self):
        first, second, _ = self.t.slots
        self.t.ask(0)
        self.t.ask(1)
        for _ in range(12):
            self.inbox.wake(first, "chat")
        self.inbox.wake("not-a-slot", "all")

        def responding(*args, **kwargs):
            self.inbox.wake(second, "chat")
            return "Checking.", (8, 1)

        self.model.side_effect = responding
        self.assertEqual(self.inbox.respond(self.argv, self.inbox.take()), ["completed"])
        self.assertEqual(self.model.call_count, 1)
        self.assertTrue(self.inbox.event.is_set())
        pending = self.inbox.take()
        self.assertEqual(pending, {first:"chat", second:"chat"})
        self.assertFalse(self.inbox.event.is_set())
        self.assertCountEqual(self.inbox.respond(self.argv, pending), ["idle", "completed"])
        self.assertEqual(self.inbox.respond(self.argv, self.inbox.take()), ["idle"])
        self.assertEqual(self.model.call_count, 2)
        self.assertFalse(self.inbox.event.is_set())
        self.assertCountEqual([m["identity"] for m in self.t.f.sent if m["action"] == "deliver"],
                              [a.identity for a in self.t.workers[:2]])

    def test_no_message_does_not_run_personal_goals_or_advance_another_slot(self):
        worker = self.t.workers[0]
        goal = worker.goal("Which build failed?", text="Build 17 failed.")
        self.t.ask(1)
        self.assertEqual(self.inbox.respond(self.argv, {self.t.slots[0]:"chat"}), ["idle"])
        self.model.assert_not_called()
        self.assertEqual(worker.inspect()["goals"][0]["state"], "ready")
        self.t.ask(0)
        self.assertEqual(self.inbox.respond(self.argv, {self.t.slots[0]:"chat"}), ["completed"])
        self.assertEqual(self.model.call_count, 1)
        self.assertEqual(worker.inspect()["goals"][0]["state"], "ready")
        self.assertTrue(goal)

    def test_no_authority_from_an_event(self):
        name = self.t.slots[0]
        self.t.ask(0)
        self.t.workers[0].pause()
        self.assertEqual(self.inbox.respond(self.argv, {name:"all"}), ["idle"])
        self.t.workers[0].resume()
        self.assertEqual(self.inbox.respond([name], {name:"chat"}), [])
        self.model.assert_not_called()
        self.assertEqual(self.inbox.respond(self.argv, {name:"chat"}), ["completed"])
        self.model.assert_called_once()

    def test_name_appearing_on_cli_keeps_its_cli_access(self):
        name = self.t.slots[1]
        self.t.ask(1)
        self.assertEqual(self.inbox.respond([*self.argv, name], {name:"chat"}), [])
        self.model.assert_not_called()
        self.assertEqual(self.inbox.respond([*self.argv, name, "--mail"], {name:"chat"}), ["completed"])
        self.model.assert_called_once()

    def test_idle_reconnect_and_repeated_hint(self):
        name = self.t.slots[0]
        self.inbox.wake(name, "chat")
        self.inbox.wake(name, "work")
        self.assertEqual(self.inbox.take(), {name:"all"})
        self.assertEqual(self.inbox.respond(self.argv, {name:"all"}), ["idle"])
        self.assertEqual(self.inbox.respond(self.argv, {name:"all"}), ["idle"])
        self.model.assert_not_called()

    def test_stop_while_waiting_discards_simultaneous_chat_wake(self):
        stop = threading.Event()
        self.t.ask(0)
        self.t.f.sent.clear()

        def interrupted(timeout):
            stop.set()
            self.inbox.wake(self.t.slots[0], "chat")
            return True

        with (patch.object(online, "Inbox", return_value=self.inbox),
              patch.object(self.inbox.event, "wait", side_effect=interrupted) as wait,
              patch.object(online.agent_stream, "Connections", return_value=nullcontext(None)),
              patch.object(agent_worker, "main", return_value=0), patch.object(Path, "write_text")):
            self.assertEqual(online.serve(self.argv, 3600, stop), 0)
        wait.assert_called_once()
        self.model.assert_not_called()
        self.assertEqual(self.t.f.sent, [])

    def test_chat_result_drains_additional_messages_without_timer(self):
        for index in range(3):
            self.t.ask(index)
        stop = threading.Event()
        names = self.t.slots
        links = Mock()
        def open_links(wake):
            for slot in names:
                wake(slot, "chat")
            return nullcontext(links)
        def answer(*args, **kwargs):
            if self.model.call_count == 3:
                stop.set()
            return "Checked.", (3, 2)
        self.model.side_effect = answer
        with (patch.object(online.agent_stream, "Connections", side_effect=open_links),
              patch.object(agent_worker, "main", return_value=0) as tick,
              patch.object(Path, "write_text") as health, patch("builtins.print")):
            guard = threading.Timer(5, stop.set)
            guard.start()
            try:
                self.assertEqual(online.serve(self.argv, 3600, stop), 0)
            finally:
                guard.cancel()
        self.assertEqual(self.model.call_count, 3)
        tick.assert_called_once()
        self.assertGreaterEqual(health.call_count, 2)


class PaidWake(TestCase):
    def setup_worker(self, case):
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.enterContext(patch.object(agent_cloud, "deployment", side_effect=lambda: nullcontext(case.f.fleet)))
        self.enterContext(patch.object(wire, "https", return_value=case.h.send))
        return online.Inbox()

    def test_work_coalesced_with_resource_request_preserves_last_call_for_owner(self):
        r = resources.Resources()
        inbox = self.setup_worker(r)
        self.assertEqual(r.h.sweep(), "idle")
        agent_cloud.grant_model(r.f.agent, "fixture", hiring.pool.MODEL, value=hiring.pool.VALUES[0],
                                private=True, calls=3, input_rate=10, output_rate=5, budget_micros=50000)
        r.f.agent.prefer(hiring.pool.MODEL)
        r.model.side_effect = lambda *a, **kw: (r.model_answer(*a, **kw)[0], hiring.pool.USAGE)
        argv = [hiring.PARENT, "--mail-tools", "--resources", "owner",
                "--participate", "3", "--allow-paid-participation"]
        r.ask("Can we add one contributor?")
        self.assertEqual(inbox.respond(argv, {hiring.PARENT: "chat"}), ["ready"])
        inbox.wake(hiring.PARENT, "work")
        batch = inbox.take()
        self.assertEqual(batch, {hiring.PARENT: "all"})
        state = inbox.respond(argv, batch)
        self.assertEqual(r.model.call_count, 2)
        self.assertEqual(state, ["waiting"])
        self.assertEqual(r.h.sweep(), "completed")
        self.assertEqual(inbox.respond(argv, batch), ["completed"])
        self.assertEqual(r.model.call_count, 3)
        self.assertIn("receipt", r.calls[-1])
        self.assertEqual(r.answers(), [r.result])

    def test_rejoined_child_cannot_use_previous_paid_placement_on_sync_or_hint(self):
        t = team.Team()
        inbox = self.setup_worker(t)
        t.cohort(2, grants=[hiring.PAID])
        child, other = t.workers
        self.assertEqual(wire.call(child, "leave", {}, t.send)["state"], "left")
        with t.f.db() as db:
            token = hiring.org_arrivals.invite(db, hiring.NOW, batch=t.f.batch,
                                               identity=child.identity, public_key=wire.public_key(child))
        wire.join(child, token, dict(hiring.PROFILE, name=child.name), t.send)
        t.f.place()
        self.assertEqual(wire.call(child, "status", {}, t.send)["state"], "placed")
        t.ask(0)
        t.ask(1)
        t.f.sent.clear()
        argv = [hiring.PARENT, "--serve-resources", str(t.f.root / "team.json")]
        args, slots, _, host = agent_worker.configuration(argv)
        inbox.links = Mock()
        inbox.links.take_mail.return_value = None
        inbox.sync(t.f.fleet, args, slots, host)
        with patch.object(agent_models, "complete", return_value=("Checked.", hiring.pool.USAGE)) as model:
            states = inbox.respond(argv, {name: "chat" for name in t.slots})
            self.assertEqual(model.call_count, 1)
        self.assertEqual(states, ["check slot", "completed"])
        connected = inbox.links.sync.call_args.args[1]
        self.assertIn(t.slots[1], connected)
        self.assertNotIn(t.slots[0], connected)
        self.assertEqual({m["identity"] for m in t.f.sent}, {other.identity})
        with child.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs").fetchone())
