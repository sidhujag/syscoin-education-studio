"""Personal worker overlap with named slots and simulated model receipts."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from threading import Barrier, Event
from unittest import TestCase
from unittest.mock import patch

from tests.agent_fixture import operator_directory
from studio import agent_cloud, agent_inference as ai, agent_local, agent_models
from studio import agent_parallel, agent_store, agent_worker, cloud_usage
from studio.agent import Agent


A, B = "openai:gpt-6.3-astra", "anthropic:claude-sonnet-5-5"
PRIVATE = "Private release evidence"


class PersonalParallel(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("Stay offline.")))
        self.enterContext(patch.dict(os.environ, TEST_MODEL="synthetic-provider-receipt-only"))
        directory = operator_directory(self)
        self.fleet = agent_cloud.Fleet(directory, os.urandom(32))
        self.enterContext(patch.object(agent_cloud, "deployment", side_effect=lambda: nullcontext(self.fleet)))
        self.a = Agent.create(self.fleet.slot("one"), "Maker")
        self.send = self.enterContext(patch.object(agent_models, "complete", wraps=agent_models.complete))

    def invoke(self, *args, code=0):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(agent_worker.main(args), code)
        self.assertEqual(err.getvalue(), "")
        self.assertNotIn(PRIVATE, out.getvalue())
        return json.loads(out.getvalue())

    def grant(self, route, payer):
        with self.a.store(write=True) as db:
            ai.grant(db, self.a.actor, route=route, payer=payer, private=True, key_env="TEST_MODEL",
                     calls=10, budget_micros=100000, input_rate=1000, output_rate=2000)

    def states(self):
        return [g["state"] for g in Agent(self.fleet.slot("one")).inspect()["goals"]]

    def test_default_and_decision_limit_one_goal_and_invalid_capacity_opens_nothing(self):
        for value in ("0", "17", PRIVATE):
            self.assertEqual(self.invoke("--parallel", value, "one", code=2), {"error": "invalid arguments"})
        agent_cloud.deployment.assert_not_called()
        for i in range(3):
            self.a.goal(f"Question {i}", text=PRIVATE)
        self.assertEqual(self.invoke("one", "one"), {"states": ["completed"]})
        self.assertEqual(self.states(), ["completed", "ready", "ready"])
        self.assertEqual(self.invoke("--parallel", "3", "--decide", "one"), {"states": ["completed"]})
        self.assertEqual(self.states(), ["completed", "completed", "ready"])

    def test_same_slot_two_calls_in_flight_with_a_reserved_pilot_and_a_call_limit(self):
        pilot = self.a.goal("Pilot", text=PRIVATE)
        with self.a.store(write=True) as db:
            agent_store.reserve_goal(db, pilot)
            ai.grant(db, self.a.actor, calls=2)
        for i in range(4):
            self.a.goal(f"Question {i}", text=PRIVATE)
        gate = Barrier(2, timeout=5)

        def complete(route, text, **kw):
            gate.wait()
            return text.splitlines()[0], (4, 2)

        self.send.side_effect = complete
        with patch("studio.agent_peer_work.advance") as peer:
            self.assertEqual(self.invoke("--parallel", "4", "one", "one"), {"states": ["completed"]})
            peer.assert_not_called()
        self.assertEqual(self.states(), ["ready", "completed", "completed", "ready", "ready"])
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual(len({c.args[1] for c in self.send.call_args_list}), 2)

    def test_slow_actor_receipt_does_not_block_other_actor_or_duplicate_maintenance(self):
        other=Agent.create(self.fleet.slot("two"),"Reviewer")
        for i in range(2):
            self.a.goal(f"Maker {i}",text=PRIVATE)
            other.goal(f"Sibling {i}",text=PRIVATE)
        sibling=Event()
        sibling_done=Event()
        main_done=Event()
        def reconcile(agent, *args, **kw):
            if agent.identity==self.a.identity:
                self.assertTrue(sibling.wait(5))
                self.assertTrue(sibling_done.wait(5))
        def complete(route,prompt,**kw):
            if prompt.startswith("Sibling"):
                sibling.set()
            else:
                self.assertTrue(sibling_done.is_set())
                main_done.set()
            return "Checked.",(3,1)
        def capture(agent,*args,**kw):
            if agent.identity==other.identity:
                self.assertFalse(main_done.is_set())
                sibling_done.set()
        self.send.side_effect=complete
        with patch.object(agent_cloud,"_reconcile_receipts",side_effect=reconcile) as before, \
                patch.object(agent_cloud,"_between_turns",side_effect=capture) as after:
            self.assertEqual(self.invoke("one","two","--parallel","4"),
                             {"states":["completed","completed"]})
        self.assertEqual(self.send.call_count,4)
        for hook in (before,after):
            self.assertCountEqual([c.args[0].identity for c in hook.call_args_list],
                                  [self.a.identity,other.identity])

    def test_receipt_recheck_can_retire_preselected_route_without_dispatch(self):
        self.grant(A,"other")
        for i in range(2):
            self.a.goal(f"Check {i}",text=PRIVATE)
        def changed(agent,*args,**kw):
            agent.prefer(A)
        with patch.object(agent_cloud,"_reconcile_receipts",side_effect=changed) as before:
            self.assertEqual(self.invoke("one","--parallel","2"),{"states":["ready"]})
        before.assert_called_once()
        self.assertEqual(self.states(),["ready","ready"])
        self.send.assert_not_called()

    def test_slots_overlap_in_input_order_and_pause_only_fences_one(self):
        other = Agent.create(self.fleet.slot("two"), "Reviewer")
        paused = Agent.create(self.fleet.slot("three"), "Paused")
        paused.pause()
        self.a.goal("Maker", text=PRIVATE)
        other.goal("Review", text=PRIVATE)
        gate = Barrier(2, timeout=5)

        def complete(route, text, **kw):
            gate.wait()
            if text.startswith("Maker"):
                self.a.pause()
            return "Done", (2, 1)

        self.send.side_effect = complete
        self.assertEqual(self.invoke("one", "two", "one", "missing", "three", "--parallel", "2", code=1),
                         {"states": ["interrupted", "completed", "check slot", "paused"]})
        self.assertEqual(self.invoke("one", "--parallel", "2"), {"states": ["paused"]})
        self.a.resume()
        self.assertEqual(self.invoke("one", "--parallel", "2"), {"states": ["completed"]})
        self.assertEqual(self.send.call_count, 2)

    def test_no_extra_poll_for_a_peer_or_unfinished_tool(self):
        with patch("studio.agent_peer_work.advance", return_value="ready") as peer:
            self.assertEqual(self.invoke("--parallel", "16", "one"), {"states": ["ready"]})
            self.a.goal("Use a method", tool="Unavailable", text=PRIVATE)
            self.a.goal("Independent question", text=PRIVATE)
            self.assertEqual(self.invoke("--parallel", "16", "one", code=1), {"states": ["help"]})
            self.assertEqual(self.states(), ["help", "ready"])
            peer.assert_called_once()
            self.send.assert_not_called()

    def test_concurrent_calls_respect_the_tighter_grant_on_one_payer(self):
        with self.a.store(write=True) as db:
            ai.grant(db, self.a.actor, route=agent_models.LOCAL[1], calls=1)
        self.a.prefer(agent_models.LOCAL[1], objective="Second")
        self.a.goal("First", text=PRIVATE)
        self.a.goal("Second", text=PRIVATE)
        self.assertEqual(self.invoke("--parallel", "2", "one"), {"states": ["completed"]})
        self.assertEqual(self.states(), ["completed", "ready"])
        self.send.assert_called_once()

    def test_one_host_limit_includes_other_requested_slots(self):
        other = Agent.create(self.fleet.slot("two"), "Reviewer")
        for i in range(3):
            self.a.goal(f"Question {i}", text=PRIVATE)
        other.goal("Fourth", text=PRIVATE)
        gate = Barrier(3, timeout=5)

        def complete(route, text, **kw):
            gate.wait()
            return "Done", (2, 1)

        self.send.side_effect = complete
        self.assertEqual(self.invoke("one", "two", "--parallel", "3", "--steps", "4"),
                         {"states": ["completed", "completed"]})
        self.assertEqual(self.states(), ["completed", "completed", "ready"])
        self.assertEqual(self.send.call_count, 3)

    def test_unknown_charge_stays_reserved_but_an_independent_payer_finishes(self):
        self.grant(A, "first")
        self.grant(B, "second")
        self.a.prefer(A)
        self.a.prefer(B, objective="Separate")
        for title in ("One", "Two", "Separate"):
            self.a.goal(title, text=PRIVATE)
        gate = Barrier(2, timeout=5)

        def complete(route, text, **kw):
            gate.wait()
            if route == A:
                raise TimeoutError(PRIVATE)
            return agent_models.NativeTurn("Done"), cloud_usage.Usage((10, 2), {}, cost_micros=9)

        self.send.side_effect = complete
        self.assertEqual(self.invoke("one", "--parallel", "3", code=1), {"states": ["unknown"]})
        self.assertEqual(self.states(), ["unknown", "ready", "completed"])
        self.assertEqual(self.invoke("--parallel", "3", "one", code=1), {"states": ["held"]})
        self.assertEqual(self.send.call_count, 2)
        with self.a.store() as db:
            self.assertEqual(tuple(ai._window(db, "second", agent_local.now())), (1, 9, 0))
            key, reserved = db.execute("SELECT request_id,reserve FROM agent_model_runs WHERE payer='first'").fetchone()
            self.assertGreater(reserved, 0)
            self.assertEqual(tuple(ai._window(db, "first", agent_local.now() + 86401)), (1, reserved, 1))
            self.assertFalse(db.execute("SELECT 1 FROM goals WHERE lease!=''").fetchone())
        with self.a.store(write=True) as db:
            ai.reconcile(db, self.a.actor, key, now=agent_local.now(), evidence="invoice", spent_micros=12,
                         text="Confirmed")
        first = self.a.inspect()["goals"][0]["id"]
        self.assertEqual(self.a.run(goal=first)["text"], "Confirmed")
        self.assertEqual(self.send.call_count, 2)

    def test_stale_same_goal_during_lease_expiry_and_after_timeout(self):
        self.grant(A, "first")
        self.a.prefer(A)
        self.a.goal("Question", text=PRIVATE)
        first, = agent_parallel.choose(self.a, 2)
        stale, = agent_parallel.choose(Agent(self.fleet.slot("one")), 2)
        sending, release = Event(), Event()

        def timeout(*args, **kw):
            sending.set()
            release.wait(timeout=5)
            raise TimeoutError(PRIVATE)

        self.send.side_effect = timeout
        with ThreadPoolExecutor(1) as pool:
            job = pool.submit(first.run)
            try:
                self.assertTrue(sending.wait(timeout=5))
                self.assertEqual(stale.run(), "busy")
                with patch.object(agent_local, "now", return_value=agent_local.now() + 301):
                    self.assertEqual(stale.run(), "ready")
            finally:
                release.set()
            self.assertEqual(job.result(), "unknown")
        self.assertEqual(stale.run(), "unknown")
        self.assertEqual(self.send.call_count, 1)

    def test_pause_resume_and_reservation_invalidate_a_queued_choice(self):
        goal = self.a.goal("Question", text=PRIVATE)
        first, = agent_parallel.choose(self.a, 2)
        self.a.pause()
        self.a.resume()
        self.assertEqual(first.run(), "ready")
        second, = agent_parallel.choose(self.a, 2)
        with self.a.store(write=True) as db:
            agent_store.reserve_goal(db, goal)
        self.assertEqual(second.run(), "ready")
        self.send.assert_not_called()

    def test_paid_substitution_between_lease_and_dispatch_is_held(self):
        self.grant(A, "first")
        self.a.goal("Question", text=PRIVATE)
        infer = ai.infer

        def switch(*args, **kw):
            self.a.prefer(A)
            return infer(*args, **kw)

        with patch.object(ai, "infer", switch):
            self.assertEqual(self.invoke("one", "--parallel", "2", code=1), {"states": ["held"]})
        self.send.assert_not_called()
