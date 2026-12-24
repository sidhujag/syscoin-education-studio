"""Independent encrypted slots under the real worker and signed in-process Studio."""
from concurrent.futures import ThreadPoolExecutor
import json
import re
from threading import Barrier, Event, Lock
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_arrival_mail as mail, agent_cloud, agent_hiring as hiring
from studio import agent_models, org_roster
from studio.agent import Agent
from tests import test_agent_hiring as fixture, test_agent_host as host


class Team(TestCase):
    def setUp(self):
        self.h = h = host.Host()
        self.addCleanup(h.doCleanups)
        h.setUp()
        self.f = h.f
        self.send = h.send

    def cohort(self, count, *, grants=(fixture.LOCAL,), service=False, **options):
        self.h.cfg = self.cfg = self.f.load(max_agents=count, grants=list(grants), **options)
        self.assertEqual(self.h.sweep(), "idle")
        names = ["Analyst " + str(i) for i in range(count)]
        request = self.h.request(args=dict(people=[dict(fixture.PROFILE, name=name) for name in names]))
        self.assertEqual(self.h.sweep(), "completed")
        result = self.h.result(request)
        self.assertEqual([r["name"] for r in result["response"]["people"]], names)
        self.f.place()
        self.slots = [r["slot"] for r in hiring.summary(self.f.agent, self.cfg)["slots"]]
        self.workers = [Agent(self.f.fleet.slot(name)) for name in self.slots]
        if service:
            self.h.client.resource(dict(action="host_offer", label="Trial desk", version="e"*64,
                audience=[wire.public_key(self.workers[0])],
                methods=[dict(name="check_build", description="Check a public project version.")]))
        state = "ready" if options.get("participate") else "idle" if grants else "placed"
        self.assertEqual(self.sweep(parallel=count), [state] * count)
        self.f.sent.clear()

    def sweep(self, *, parallel=2, exclude=(), send=None):
        fleet = agent_cloud.Fleet(self.f.personal, self.f.key)
        return hiring.run_team(fleet, self.cfg, transport=send or self.send, parallel=parallel, exclude=exclude)

    def ask(self, index):
        member = wire.receipt(self.workers[index])["member"]
        mail.post(self.f.agent, member, "Please check specimen-%02d." % index, self.send,
                  operation="probe-" + str(index), needs_reply=True)

    def test_parallel_extra_lanes_preserve_one_signed_input_catchup_per_actor(self):
        from contextlib import nullcontext,redirect_stdout
        from io import StringIO
        from studio import agent_worker,agent_messages
        self.cohort(2,memory=True)
        for n,actor in enumerate(self.workers):
            actor.prefer(agent_models.LOCAL[0])
            for i in range(2):
                actor.goal(f"Actor {n} check {i}",text="Local evidence.")
            self.ask(n)
        self.f.sent.clear()
        with patch.object(agent_cloud,"deployment",side_effect=lambda:nullcontext(self.f.fleet)), \
                patch.object(wire,"https",return_value=self.send), \
                patch.object(agent_models,"complete",wraps=agent_models.complete) as model, \
                redirect_stdout(StringIO()) as out:
            self.assertEqual(agent_worker.main([*self.slots,"--parallel","4"]),0,out.getvalue())
        self.assertEqual(model.call_count,4)
        for n,actor in enumerate(self.workers):
            self.assertEqual([g["state"] for g in actor.inspect()["goals"]],["completed","completed"])
            items=agent_messages.observations(actor)["items"]
            self.assertIn("specimen-%02d"%n,str(items))
            self.assertNotIn("specimen-%02d"%(1-n),str(items))
        self.assertCountEqual([m["identity"] for m in self.f.sent if m["action"]=="events"],
                              [a.identity for a in self.workers])
        self.assertFalse([m for m in self.f.sent if m["action"]=="deliver"])

    def test_sixteen_workers_use_distinct_slots_without_studio_or_extra_turns(self):
        self.cohort(16, memory=True)
        self.assertEqual(len({wire.public_key(a) for a in self.workers}), 16)
        self.assertEqual(len({a.identity for a in self.workers}), 16)
        goals = [agent.goal("Which measurement?", text="Specimen-%02d" % n)
                 for n, agent in enumerate(self.workers)]
        barrier = Barrier(16, timeout=15)

        def answer(route, prompt, **options):
            [item] = re.findall("Specimen-[0-9]+", prompt)
            # Every local model enters before any worker asks Studio for its
            # optional feed. The barrier holds all local completions here.
            self.assertFalse(any(m["action"] == "events" for m in self.f.sent))
            barrier.wait()
            return json.dumps(dict(action="answer", text=item, next="keep")), (12, 4)

        self.f.agent.pause()
        with patch.object(agent_models, "complete", side_effect=answer) as requests:
            self.assertEqual(self.sweep(parallel=16), ["completed"] * 16)
            self.assertTrue(all(m["action"] in ("presence", "events") for m in self.f.sent))
            self.assertTrue(all(set(m["data"]) == {"state", "at"} for m in self.f.sent
                                if m["action"] == "presence"))
            self.assertCountEqual([m["identity"] for m in self.f.sent if m["action"] == "events"],
                                  [a.identity for a in self.workers])
            self.assertEqual(self.sweep(parallel=4), ["idle"] * 16)
            self.assertEqual(requests.call_count, 16)
        for agent in self.workers:
            self.assertEqual([m["action"] for m in self.f.sent
                              if m["identity"] == agent.identity and m["action"] != "presence"],
                             ["events", "events", "poll"])
        for n, agent in enumerate(self.workers):
            self.assertEqual(agent.run(goal=goals[n])["text"], "Specimen-%02d" % n)
            with agent.store() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0], 1)

    def test_bound_across_distinct_signed_requests_and_no_duplicate_on_reopen(self):
        self.cohort(6)
        for n in range(6):
            self.ask(n)
        lock, barrier = Lock(), Barrier(3, timeout=12)
        active = peak = 0

        def answer(route, prompt, **options):
            nonlocal active, peak
            item, = set(re.findall("specimen-[0-9]+", prompt))
            with lock:
                active += 1
                peak = max(active, peak)
            try:
                barrier.wait()
                return "Checked " + item, (13, 4)
            finally:
                with lock:
                    active -= 1

        with patch.object(agent_models, "complete", side_effect=answer) as requests:
            self.assertEqual(self.sweep(parallel=3), ["completed"] * 6)
            self.assertEqual(self.sweep(parallel=3), ["idle"] * 6)
        self.assertEqual((requests.call_count, peak), (6, 3))
        replies = [(m["identity"], m["data"]["body"]) for m in self.f.sent if m["action"] == "deliver"]
        self.assertCountEqual(replies, [(a.identity, "Checked specimen-%02d" % i) for i,a in enumerate(self.workers)])
        self.assertFalse(any(m["action"] == "status" for m in self.f.sent))

    def test_parent_held_suspended_damaged_excluded_and_healthy_slots_in_original_order(self):
        self.cohort(5)
        self.f.agent.pause()
        self.workers[0].pause()
        with self.workers[2].store(write=True) as db:
            db.execute("UPDATE arrival_link SET signer=?", (b"x" * 32,))
        wire.call(self.workers[3], "leave", {}, self.send)
        self.f.sent.clear()
        self.assertEqual(self.sweep(parallel=4, exclude=[self.slots[1], self.slots[1]]),
                         ["paused", "check slot", "left", "idle"])
        self.assertEqual([(m["identity"], m["action"]) for m in self.f.sent if m["action"] != "presence"],
                         [(self.workers[4].identity, "events"), (self.workers[4].identity, "poll")])
        self.assertEqual(self.sweep(parallel=1), ["paused", "idle", "check slot", "idle"])

    def test_admin_retirement_rejected_at_poll_then_removed(self):
        self.cohort(2)
        self.ask(0)
        member = wire.receipt(self.workers[0])["member"]
        with self.f.db() as db:
            org_roster.retire(db, member, "Coordinator ended this assignment.", fixture.NOW + 1)
        self.f.sent.clear()
        with patch.object(agent_models, "complete") as model:
            self.assertEqual(self.sweep(), ["left", "idle"])
            self.assertEqual(self.sweep(), ["idle"])
            model.assert_not_called()
        self.assertEqual([m["action"] for m in self.f.sent
                          if m["identity"] == self.workers[0].identity and m["action"]!="presence"],
                         ["events", "poll", "status"])
        self.assertEqual(wire.receipt(self.workers[0])["state"], "left")

    def test_unavailable_slot_is_held_without_disclosing_or_resending(self):
        self.cohort(2)
        self.ask(0)
        self.ask(1)

        def blocked(message):
            if message["identity"] == self.workers[0].identity:
                raise OSError("Internal operator diagnostic")
            return self.send(message)

        blocked.studio_origin = self.cfg.origin
        with patch.object(agent_models, "complete", return_value=("Yes.", (7, 1))) as model:
            self.assertEqual(self.sweep(send=blocked), ["check slot", "completed"])
            self.assertEqual(self.sweep(), ["completed", "idle"])
            self.assertEqual(model.call_count, 2)
        self.assertCountEqual([m["identity"] for m in self.f.sent if m["action"] == "deliver"],
                              [a.identity for a in self.workers])

    def test_bad_bound_or_exclusions_rejected_before_any_signed_action(self):
        self.cfg = self.f.load()
        self.f.sent.clear()
        for bad in (0, False, True, -4, 17, "1", None):
            with self.assertRaises(ValueError):
                self.sweep(parallel=bad)
        for bad in (None, "named-slot", ["bad slot"]):
            with self.assertRaises(ValueError):
                self.sweep(exclude=bad)
        self.assertFalse(self.f.sent)

    def test_overlapping_sweeps_cannot_reissue_a_pending_request(self):
        self.cohort(2)
        self.ask(0)
        busy, resume = Event(), Event()

        def answer(*args, **options):
            busy.set()
            self.assertTrue(resume.wait(10))
            return "First checked.", (12, 4)

        with patch.object(agent_models, "complete", side_effect=answer) as model, ThreadPoolExecutor() as pool:
            # Keep slot 0 in flight while the second sweep polls both slots.
            # Otherwise two valid idle polls for slot 1 can supersede each other.
            first = pool.submit(self.sweep, parallel=1)
            try:
                self.assertTrue(busy.wait(8))
                second = self.sweep()
                self.assertEqual(second[1], "idle")
            finally:
                resume.set()
            self.assertEqual(first.result(), ["completed", "idle"])
            self.assertEqual(self.sweep(), ["idle", "idle"])
            self.assertEqual(model.call_count, 1)
        self.assertEqual([m["data"]["body"] for m in self.f.sent if m["action"] == "deliver"],
                         ["First checked."])

    def test_ambiguous_paid_receipt_preserves_charge_hold_only_for_that_slot(self):
        from studio.model import StepError
        self.cohort(2, grants=[fixture.PAID])
        self.ask(0)
        self.ask(1)

        def answer(route, prompt, **options):
            if "specimen-00" in prompt:
                raise StepError("Uncertain provider result", uncertain=True)
            return "Checked second.", fixture.pool.USAGE

        with patch.object(agent_models, "complete", side_effect=answer) as model:
            self.assertEqual(self.sweep(), ["unknown", "completed"])
            self.assertEqual(self.sweep()[1], "idle")
            self.assertEqual(model.call_count, 2)
        self.assertEqual([m["identity"] for m in self.f.sent if m["action"] == "deliver"],
                         [self.workers[1].identity])
        states = []
        for agent in self.workers:
            with agent.store() as db:
                [r] = db.execute("SELECT state,dispatches,cost FROM agent_model_runs")
                states.append(tuple(r))
        self.assertEqual(states, [("unknown", 1, None), ("completed", 1, 7)])

    def test_command_bound_and_main_slot_exclusion(self):
        from contextlib import nullcontext, redirect_stdout
        from io import StringIO
        from studio import agent_worker

        self.cohort(3)
        args = [fixture.PARENT, self.slots[0], "--parallel", "2", "--serve-resources",
                str(self.f.root / "team.json")]
        result = StringIO()
        with (patch.object(agent_cloud, "deployment", return_value=nullcontext(self.f.fleet)),
              patch.object(wire, "https", return_value=self.send),
              patch.object(hiring, "run_team", wraps=hiring.run_team) as sweep,
              redirect_stdout(result)):
            code = agent_worker.main(args)
        self.assertEqual(code, 0)
        self.assertEqual(sweep.call_args.kwargs, dict(parallel=2, exclude=args[:2]))
        output = json.loads(result.getvalue())
        self.assertEqual(output["states"], ["idle", "idle"])
        self.assertEqual(output["workers"], ["idle", "idle"])
        self.assertCountEqual([m["identity"] for m in self.f.sent if m["action"] == "poll"],
                              [a.identity for a in self.workers[1:]])
        for slot in self.slots:
            self.assertNotIn(slot, result.getvalue())

    def _participate(self, **options):
        from tests.test_agent_initiative_revisit import choice
        value = json.dumps(choice()), (12, 3)
        with patch.object(agent_models, "complete", return_value=value) as model:
            self.cohort(2, participate=3, service=True, **options)
            self.assertEqual(self.sweep(), ["waiting", "waiting"])
            self.assertEqual(self.sweep(), ["waiting", "waiting"])
            self.assertEqual(model.call_count, 2)
        self.assertFalse(any(m["action"] in ("resource", "status") for m in self.f.sent))
        return [json.loads(call.args[1]).get("services", []) for call in model.call_args_list]

    def test_public_resources_respect_individual_grants_and_wait_for_changes(self):
        offered = self._participate(resources=True)
        self.assertCountEqual([[r["method"] for r in menu] for menu in offered],
                              [["check_build","reference_guides"], ["reference_guides"]])

    def test_owner_only_configuration_omits_resources_on_the_same_public_decision(self):
        offered = self._participate(owner_resources=True)
        self.assertEqual(offered, [[], []])
