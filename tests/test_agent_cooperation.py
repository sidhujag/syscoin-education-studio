"""The evaluator supplies work, labels and allowances, never the worker's next action."""
from dataclasses import replace
from importlib.util import find_spec
import json
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory
import time
from unittest import TestCase, skipUnless
from unittest.mock import patch

from tests.tool_signatures import sign_release
from studio import agent_inference, org_expenses, org_store, org_portable_tools
from studio.agent import Agent
from tests.portable_history import Studio
from tests import portable_review as agent_review
from tests.portable_challenge import Challenge, Problem
from studio.agent_store import digest
from studio.agent_volunteer import Volunteer
from tests import seeded_roster


OBJECTIVE = "Which dependency failed?"
PEOPLE = ("auxpow", "protocol")


def example(label, index, suffix="release"):
    return dict(input=f"Failure {index}: dependency failed for {label}-{suffix}", output=label)


def charter(root, *, workspace, create=False, slots=None, grants=None,
            limit=10, caps=(6, 4), include_update=True, witness=None):
    if create:
        with Studio(workspace, "protocol")._db(write=True) as db:
            db.execute("UPDATE org_control SET goal=%s", (OBJECTIVE,))
    agents = {}
    for member in (*PEOPLE, "coordinator"):
        path = slots.slot(member) if slots else root / (member + ".db")
        agents[member] = Agent.create(path, member, actor=member) if create else Agent(path)
    for member in PEOPLE:
        other, = set(PEOPLE) - {member}
        if create:
            Studio(workspace, member).authorize(agents[member], peers=[other],
                         kinds=(grants or {}).get(member, ["relay", "read", "use", "review", "tool"]),
                         expires=int(time.time()) + 3600)
    for member in PEOPLE:
        agents[member].connect(Studio(workspace, member), reconcile=False)
    examples = {"initial": [example("first", "a"), example("second", "b")]}
    from studio import source_ref
    def trial(label, index, holdouts):
        brief = example(label, index)["input"]
        return Problem(brief, label, holdouts, selection=source_ref.records(brief, by_format=True))

    problems = {"initial": trial("trial", "c",
                    [example("new-api", "d"), example("another", "e")])}
    if include_update:
        examples["update"] = [example("test", "f", "debug"), example("extra", "g", "special")]
        problems["update"] = trial("build-header", "h",
                                     [example("west", "i", "debug"), example("east", "j", "custom")])
    return Challenge(agents["coordinator"], "joint", objective=OBJECTIVE, problems=problems,
                     volunteers=[Volunteer(agents["auxpow"], caps[0], examples),
                                 Volunteer(agents["protocol"], caps[1])], limit=limit, witness=witness)


def sign(study, event):
    studio = study.people[event["awaiting"]].agent._studio
    with studio._db(write=True) as db:
        sign_release(db, event["awaiting"], event["tool"], event["version"],
                     now=studio._now(), reason="Independent tests passed.",registry=org_portable_tools)


def advance(open_again, *, stop="completed"):
    for _ in range(60):
        study = open_again()
        event = study.tick()
        if event["state"] == stop:
            return study.board.inspect()
        if event["state"] == "review":
            sign(study, event)
        if event["state"] in ("paused", "held", "completed"):
            raise AssertionError(event)
    raise AssertionError("No terminal event within the agreed call ceiling.")


class _NativeCharter:
    """Only tests requesting shared cooperation lease a native Studio schema."""
    def charter(self, **options):
        if not hasattr(self,"workspace"):
            self.workspace=seeded_roster.init(self)
        return charter(self.home,workspace=self.workspace,**options)


class Request(_NativeCharter,TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.agent = Agent.create(self.home / "one.db", "Reader", actor="reader")

    def test_same_operation_survives_lost_reply_but_cannot_change_the_approved_check(self):
        trial = dict(operation="same", text="Task 7 succeeded.", evaluation=dict(
            reviewer="judge", check_id="sample", expected="Task 7 succeeded."))
        key = self.agent.goal("What succeeded?", **trial)
        reopened = Agent(self.agent.path)
        self.assertEqual(reopened.goal("What succeeded?", **trial), key)
        self.assertEqual(reopened.run()["state"], "completed")
        self.assertEqual(self.agent.goal("What succeeded?", **trial), key)
        with self.assertRaises(ValueError):
            self.agent.goal("What succeeded?", **dict(trial, evaluation=None))
        with self.assertRaises(ValueError):
            self.agent.goal("Another question?", **trial)
        self.assertEqual(self.agent.run()["state"], "idle")
        self.assertEqual(len(self.agent.inspect()["goals"]), 1)
        with self.agent.store() as db:
            self.assertTrue(agent_inference.deliveries(db, self.agent.actor, key)[0]["passed"])

    def test_bad_registration_is_atomic(self):
        for check in ({}, dict(reviewer="reader", expected="answer", check_id="id")):
            with self.assertRaises(ValueError):
                self.agent.goal("Which one?", text="One.", operation="same", evaluation=check)
        self.assertEqual(self.agent.inspect()["goals"], [])
        self.assertTrue(self.agent.goal("Which one?", text="One.", operation="same"))

    def test_reserved_work_cannot_run_on_a_polling_workers_default(self):
        task = self.agent.goal("Which one?", text="The first one.", operation="trial", require_route=True)
        for decide in (False, True):
            self.assertEqual(Agent(self.agent.path).run(decide=decide)["state"], "idle")
        self.assertEqual(self.agent.run(goal=task, route="bm25:passages")["state"], "completed")
        self.assertEqual(self.agent.inspect()["checkpoints"][-1]["receipt"]["route"], "bm25:passages")

    def test_scoped_synchronization_neither_sends_nor_reads_unrelated_work(self):
        c = self.charter(create=True)
        author, reader = (c.people[p].agent for p in PEOPLE)
        waiting = author.message(reader.actor, "Independent note.")
        author.sync(only=waiting)
        queued = author.message(reader.actor, "Separate delivery.")
        private = author.remember("Separate private note.")
        question = reader.message(author.actor, "Can you help?", kind="question")
        reader.sync(only=question)
        author.sync(only=question)
        self.assertEqual(reader.inbox(), [])
        self.assertEqual([q["operation"] for q in author.inbox()], [question])
        self.assertEqual({d["operation"]: d["state"] for d in author.outbox()},
                         {waiting: "delivered", queued: "queued"})
        reader.sync(only=waiting)
        self.assertEqual([q["operation"] for q in reader.inbox()], [waiting])
        self.assertTrue(private)
        self.assertFalse(author.inspect()["selected"])

    def test_bound_criteria_and_resources_cannot_change(self):
        c = self.charter(create=True)
        with self.assertRaises(ValueError):
            self.charter(caps=(7, 4))
        c.problems["initial"] = replace(c.problems["initial"], expected="made up")
        with self.assertRaises(ValueError):
            c.tick()
        c = self.charter()
        p = c.people["protocol"].agent
        p._studio.bump(p)
        with self.assertRaises(ValueError):
            self.charter()
        self.assertEqual(c.tick()["state"], "held")
        self.assertFalse(p.outbox())

    def test_reopen_while_paused_cannot_dispatch_or_register_more_work(self):
        c = self.charter(create=True)
        c.board.coordinator.pause()
        cold = self.charter()
        self.assertEqual(cold.tick()["state"], "paused")
        self.assertFalse(cold.board.inspect()["jobs"])
        with self.assertRaises(ValueError):
            Challenge(cold.board.coordinator, "new", objective=OBJECTIVE, problems=cold.problems,
                      volunteers=list(cold.people.values()), limit=2)
        cold.board.coordinator.resume()
        self.assertEqual(self.charter().tick()["state"], "inconclusive")

    def test_holdouts_must_be_unseen_across_all_cases_and_people(self):
        c = self.charter(create=True)
        public = c.people["auxpow"].examples
        fresh = example("a-different-input", 88)
        for old in (public["initial"][0], c.problems["initial"].holdouts[0], example("trial", "c")):
            problems = dict(c.problems, update=replace(c.problems["update"], holdouts=[old, fresh]))
            with self.assertRaises(ValueError):
                Challenge(c.board.coordinator, "invalid", objective=OBJECTIVE, problems=problems,
                          volunteers=list(c.people.values()), limit=2)


@skipUnless(find_spec("wasmtime"), "Install the tools extra")
class Cooperation(_NativeCharter,TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))

    def test_exact_method_name_counts_even_when_purpose_uses_other_words(self):
        c = self.charter(create=True, include_update=False)
        person = c.people["protocol"]
        author = c.people["auxpow"]
        person.agent.synthesize(OBJECTIVE, author.examples["initial"], objective=OBJECTIVE,
                                purpose="Parse synthetic log.")
        first = person.volunteer(objective=OBJECTIVE, case="initial", need="initial:protocol",
                          jobs=[], teachers={"auxpow"}, brief=c.problems["initial"].brief,
                          selection=c.problems["initial"].selection)
        self.assertTrue(first.method.startswith("apply:"))
        self.assertFalse(first.fallback)
        study = advance(lambda: self.charter(include_update=False))
        task, = (j for j in study["jobs"] if j["member"] == "protocol")
        self.assertEqual(task["trace"]["answer"], "trial")
        self.assertFalse(task["trace"]["tool"]["tool"].get("shared"))

    def test_personal_polls_cannot_take_a_reserved_tool_or_summary_checkpoint(self):
        c = self.charter(create=True, include_update=False)
        self.assertEqual(c.tick()["state"], "inconclusive")
        for phase in ("tool", "summarize"):
            self.assertEqual(c.tick()["state"], "ready")
            bound = c.board.inspect()["active"]
            agent = c.people[bound["member"]].agent
            def snapshot(person):
                with person.store() as db:
                    step = tuple(db.execute("SELECT phase,step,state FROM goals WHERE id=?",
                                            (bound["goal"],)).fetchone())
                    return step, agent_inference.deliveries(db, person.actor, bound["goal"])
            before = snapshot(agent)
            self.assertEqual(before[0][0], phase)
            self.assertFalse(any(r["delivered"] or r["passed"] for r in before[1]))
            for decide in (False, True):
                poll = Agent(agent.path)
                job = poll.goal("Which task succeeded?", text="Task 73 succeeded.")
                self.assertEqual(poll.run(decide=decide)["goal"], job)
                self.assertEqual(poll.run(decide=decide)["state"], "idle")
                self.assertEqual(snapshot(poll), before)
            archive = self.home / (phase + ".json")
            agent.export(archive)
            replacement = Agent.restore(self.home / (phase + ".db"), archive)
            for decide in (False, True):
                self.assertEqual(replacement.run(decide=decide)["state"], "idle")
            self.assertEqual(snapshot(replacement), before)
            c = self.charter(include_update=False)
        pending = c.tick()
        self.assertEqual(pending["state"], "review")
        cold = self.charter(include_update=False)
        self.assertEqual(cold.tick(), pending)
        sign(cold, pending)
        self.assertEqual(c.tick()["state"], "verified")

    def test_a_reused_private_implementation_is_never_transferred(self):
        c = self.charter(create=True, include_update=False)
        teacher = c.people["auxpow"]
        teacher.agent.synthesize(OBJECTIVE, teacher.examples["initial"], objective=OBJECTIVE)
        plan = advance(lambda: self.charter(include_update=False), stop="held")
        self.assertIn("initial:protocol", plan["missing"])
        self.assertFalse(teacher.agent.inspect()["selected"])
        with org_store.database(self.workspace) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_portable_operations WHERE kind='tool'").fetchone())
        reply, = self.charter(include_update=False).people["protocol"].agent.inbox()
        self.assertIn("no new reviewed method", reply["text"])

    def test_cold_tick_reconciles_a_withdrawal_after_lost_private_commit(self):
        c = self.charter(create=True, include_update=False)
        plan = advance(lambda: self.charter(include_update=False))
        job = next(j for j in plan["jobs"] if j["state"] == "verified")
        actor = c.people[job["member"]].agent
        with patch.object(actor, "withdraw_evaluation", side_effect=OSError("slot offline")):
            with self.assertRaises(OSError):
                c.withdraw(job["operation"], "Test withdrawn")
        charges = actor.inspect()["costs"]
        recovered = self.charter(include_update=False)
        self.assertEqual(recovered.tick()["state"], "held")
        with actor.store() as db:
            receipt, = agent_inference.deliveries(db, actor.actor, job["goal"])
            self.assertFalse(receipt["checked"])
        self.assertEqual(actor.inspect()["costs"], charges)

    def test_cold_participants_recover_rejected_revision_and_withdraw_one_check(self):
        self.charter(create=True)
        report = advance(lambda: self.charter())
        self.assertEqual(len([r for r in report["jobs"] if r["state"] == "verified"]), 4)
        self.assertEqual([r["method"] for r in report["jobs"] if not r["calls"]], ["ask:auxpow"])
        reviews = [j["trace"]["review"] for j in report["jobs"] if "review" in j["trace"]]
        self.assertEqual([(r["version"], r["passed"]) for r in reviews], [(1, True), (2, False)])
        self.assertEqual(reviews[1]["fresh"], [2, 2])
        passed, count = reviews[1]["retained"]
        self.assertLess(passed, count)
        self.assertGreaterEqual(count, 4)
        for j in report["jobs"]:
            self.assertEqual(digest(j["trace"]), j["evidence"])
            if j["state"] == "verified":
                tool = j["trace"]["tool"]["tool"]
                self.assertEqual(bool(tool.get("shared")), j["member"] == "protocol")
                self.assertEqual(tool["version"], 1)
        study = self.charter()
        first = next(j for j in report["jobs"] if j["state"] == "verified")
        author = study.people[first["member"]].agent
        costs = author.inspect()["costs"]
        with author.store() as db:
            self.assertTrue(agent_inference.deliveries(db, author.actor, first["trace"]["goal"])[0]["passed"])
        for _ in range(2):
            study.withdraw(first["operation"], "Independent evidence withdrawn.")
        restored = self.charter()
        self.assertEqual(restored.tick()["state"], "held")
        after = restored.board.inspect()
        self.assertEqual(after["peak_bound"], report["peak_bound"])
        self.assertEqual(after["missing"], [first["need"]])
        self.assertEqual(len(after["jobs"]), len(report["jobs"]))
        self.assertEqual(costs, author.inspect()["costs"])
        with author.store() as db:
            self.assertFalse(agent_inference.deliveries(db, author.actor, first["trace"]["goal"])[0]["checked"])

    def test_changing_the_objective_at_upload_prevents_sharing(self):
        c = self.charter(create=True, include_update=False)
        for state in ("inconclusive", "ready", "ready"):
            self.assertEqual(c.tick()["state"], state)
        send = Studio.send

        def change(studio, binding, item, payload):
            with studio._db(write=True) as db:
                db.execute("UPDATE org_control SET goal=%s", ("A different objective",))
            return send(studio, binding, item, payload)

        with patch.object(Studio, "send", change):
            self.assertEqual(c.tick()["state"], "held")
        author = c.people[PEOPLE[0]].agent
        author.sync()
        with author._studio._db() as db:
            self.assertNotEqual(org_expenses.current(db), org_expenses.objective_id(OBJECTIVE))
            self.assertIsNone(db.execute("SELECT 1 FROM org_portable_operations WHERE kind='tool'").fetchone())

    def test_delivered_comparison_survives_a_private_draft_but_not_as_current_guidance(self):
        c = self.charter(create=True, include_update=False)
        for _ in range(6):
            event = c.tick()
            if event["state"] == "review":
                break
        sign(c, event)
        author = c.people["auxpow"].agent
        relay = Studio.relay_send

        def draft(studio, binding, item):
            tool, = author.inspect()["tools"]
            next_tool = author.synthesize(tool["name"], [example("new", "r"), example("two", "s")],
                                          objective=OBJECTIVE, purpose=OBJECTIVE)
            self.assertEqual(next_tool["version"], 2)
            return relay(studio, binding, item)

        with patch.object(Studio, "relay_send", draft):
            result = c.tick()
        self.assertEqual(result["state"], "verified")
        self.assertEqual(result["trace"]["attempts"][0]["personal_check"], "passed")
        with author.store() as db:
            from studio import agent_outcomes
            record, = agent_outcomes.deliveries(db, author.actor, result["goal"])
            self.assertFalse(record["eligible"])
            self.assertEqual(record["personal_check"], "passed")

    def test_ready_work_gets_the_last_call_across_the_whole_objective(self):
        from studio.agent_mission import Offer
        study = self.charter(create=True, limit=1)
        def offer(worker, *, need, **kwargs):
            return Offer(worker.member, need, "local", 1, "Ready.", fallback=need != "update:protocol")
        plan = study.board.inspect()
        with patch.object(Volunteer, "volunteer", offer):
            offers = study._offers(plan)
        self.assertEqual({o.need for o in offers}, set(study.tasks))
        job = study.board.select(offers, version=plan["version"])
        self.assertEqual(job["need"], "update:protocol")
        self.assertEqual(study.board.inspect()["available"], 0)

    def test_unassisted_offer_is_a_fallback_without_examples_or_a_compatible_method(self):
        study = self.charter(create=True, include_update=False)
        for member in PEOPLE:
            person = study.people[member]
            offer = person.volunteer(objective=OBJECTIVE, case="initial", need="initial:"+member,
                                     jobs=[], teachers=set(), brief=study.problems["initial"].brief)
            self.assertEqual(offer.fallback, "initial" not in person.examples)

    def test_authorized_reviewer_without_execution_access_gets_no_unusable_offer(self):
        c = self.charter(create=True, include_update=False, grants={"protocol":["relay","review"]})
        plan = advance(lambda: c, stop="held")
        reader = c.people["protocol"].agent
        self.assertFalse(reader.inbox())
        self.assertIn("read and use", c.tick()["reason"])
        self.assertEqual([j["calls"] for j in plan["jobs"] if j["member"]=="protocol"], [0])

    def test_wait_for_an_already_contacted_teacher_only_on_their_work(self):
        c = self.charter(create=True, grants={"protocol":["relay","read"]})
        worker = c.people["protocol"]
        prior = dict(member="protocol", need="initial:protocol", method="ask:auxpow",
                     peak=0, state="verified", trace={"peer":"auxpow"})
        request = dict(objective=OBJECTIVE, case="update", need="update:protocol",
                       teachers=set(), jobs=[prior])
        self.assertIsNone(worker.volunteer(**request, practiced_by={"auxpow"}))
        self.assertTrue(worker.volunteer(**request, practiced_by=set()).method.startswith("answer:"))

    def test_retiring_the_tool_at_reply_prevents_the_announcement(self):
        c = self.charter(create=True, include_update=False)
        for _ in range(6):
            event = c.tick()
            if event["state"] == "review":
                break
        self.assertEqual(event["state"], "review")
        sign(c, event)
        author, reader = (c.people[name].agent for name in PEOPLE)
        with author._studio._db() as db:
            row, = db.execute("SELECT operation FROM org_portable_operations WHERE kind='tool'")
        relay = Studio.relay_send

        def retire(studio, binding, item):
            self.assertTrue(studio.withdraw(binding, row["operation"]))
            return relay(studio, binding, item)

        with patch.object(Studio, "relay_send", retire):
            self.assertEqual(c.tick()["state"], "held")
        author.sync()
        reader.sync()
        self.assertFalse(reader.inbox())

    def test_withdrawn_assignment_cannot_restart_a_pending_transfer(self):
        c = self.charter(create=True, include_update=False)
        for state in ("inconclusive", "ready", "ready"):
            self.assertEqual(c.tick()["state"], state)
        with patch.object(Studio, "send", side_effect=TimeoutError("Offline")) as send:
            self.assertEqual(c.tick()["state"], "held")
            send.assert_called_once()
        active = c.board.inspect()["active"]
        c.board.withdraw(active["operation"], "Test cancelled.")
        with patch.object(Studio, "send", side_effect=AssertionError("Cancelled delivery")):
            cold = self.charter(include_update=False)
            self.assertIn(cold.tick()["state"], ("withdrawn", "held"))
            cold.people[active["member"]].agent.sync()

    def test_reconnecting_a_worker_does_not_send_an_interrupted_assignment_reply(self):
        c = self.charter(create=True, include_update=False)
        for _ in range(6):
            event = c.tick()
            if event["state"] == "review":
                break
        self.assertEqual(event["state"], "review")
        sign(c, event)
        with patch("studio.agent_relay.send", side_effect=OSError("Connection dropped")) as send:
            self.assertEqual(c.tick()["state"], "held")
            send.assert_called_once()
        c.board.withdraw(c.board.inspect()["active"]["operation"], "Test cancelled.")
        c = self.charter(include_update=False)
        c.tick()
        author, reader = (c.people[name].agent for name in PEOPLE)
        blocked, = author.outbox()
        note = author.message(reader.actor, "Unrelated note.")
        author.sync()
        author.sync(only=blocked["operation"])
        reader.sync()
        self.assertEqual([row["operation"] for row in reader.inbox()], [note])
        self.assertEqual({row["operation"]: row["state"] for row in author.outbox()},
                         {note: "delivered", blocked["operation"]: "unknown"})

    def test_cancelled_question_no_longer_accepts_an_assignment_reply(self):
        challenge = self.charter(create=True, include_update=False)
        for _ in range(6):
            event = challenge.tick()
            if event["state"] == "review":
                break
        sign(challenge, event)
        question, author = challenge.board.inspect()["jobs"]
        self.assertNotEqual(question["member"], author["member"])
        challenge.board.withdraw(question["operation"], "Question withdrawn.")
        cold = self.charter(include_update=False)
        with patch("studio.agent_relay.send", side_effect=AssertionError("Answer after withdrawal")):
            self.assertEqual(cold.tick()["state"], "verified")
            self.assertEqual(cold.people[author["member"]].agent.outbox(), [])

    def test_lost_assignment_upload_can_be_confirmed_without_authorizing_a_new_send(self):
        challenge = self.charter(create=True, include_update=False)
        for state in ("inconclusive", "ready", "ready"):
            self.assertEqual(challenge.tick()["state"], state)
        job = challenge.board.inspect()["active"]
        send = Studio.send
        def interrupt(*args):
            send(*args)
            raise TimeoutError("Reply lost after the write")
        with patch.object(Studio, "send", interrupt):
            # The independent review can read the committed copy while
            # the author's outgoing queue still lacks the acknowledgement.
            self.assertEqual(challenge.tick()["state"], "review")
        challenge.board.withdraw(job["operation"], "No further work.")
        author = self.charter(include_update=False).people[job["member"]].agent
        with patch.object(Studio, "send", side_effect=AssertionError("Transfer repeated")):
            self.assertIn("shared", [receipt["state"] for receipt in author.sync()])

    def test_withdrawal_after_upload_stops_the_queued_evaluation(self):
        c = self.charter(create=True, include_update=False)
        for state in ("inconclusive", "ready", "ready"):
            self.assertEqual(c.tick()["state"], state)
        active = c.board.inspect()["active"]
        send = Studio.send

        def delivered(*args, **kwargs):
            result = send(*args, **kwargs)
            c.board.withdraw(active["operation"], "Cancelled after delivery.")
            return result

        with patch.object(Studio, "send", delivered), patch.object(agent_review.agent_tools, "evaluate") as run:
            self.assertEqual(c.tick()["state"], "held")
            cold = self.charter(include_update=False)
            self.assertIn(cold.tick()["state"], ("withdrawn", "held"))
            run.assert_not_called()
    def test_only_authorized_reviewer_can_switch_shared_version(self):
        self.charter(create=True, grants={"protocol": ["read", "use", "relay"]})
        report = advance(lambda: self.charter(), stop="held")
        self.assertIsNotNone(report["active"])
        current = self.charter()
        self.assertEqual(current.tick()["state"], "held")
        self.assertEqual(current.board.inspect()["jobs"], report["jobs"])
        with org_store.database(self.workspace) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tools WHERE shared>0").fetchone()[0], 0)

    def test_a_contributor_can_offer_a_method_without_using_the_shared_catalog(self):
        self.charter(create=True, include_update=False, grants={"auxpow": ["tool", "relay"]})
        reopen = lambda: self.charter(include_update=False)
        result = advance(reopen)
        self.assertEqual(len([j for j in result["jobs"] if j["state"] == "verified"]), 2)
        author = reopen().people["auxpow"].agent
        with self.assertRaises(ValueError):
            author._studio.methods(author._binding)

    def test_lost_review_and_final_receipts_do_not_repeat_calls_or_tools(self):
        self.charter(create=True, include_update=False)
        reopen = lambda: self.charter(include_update=False)
        def lose(*args, **kwargs):
            review(*args, **kwargs)
            raise OSError("lost")
        review = agent_review.inspect_candidate
        with patch.object(agent_review, "inspect_candidate", lose):
            advance(reopen, stop="held")
        c = reopen()
        waiting = c.tick()
        self.assertEqual(waiting["state"], "review")
        sign(c, waiting)
        real = c.board.finish
        def finish(*args, **kwargs):
            real(*args, **kwargs)
            raise OSError("lost")
        with patch.object(c.board, "finish", finish):
            self.assertEqual(c.tick()["state"], "held")
        plan = advance(reopen)
        self.assertEqual(sum(r["calls"] for r in plan["jobs"]), 2)
        with org_store.database(self.workspace) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_versions").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_decisions WHERE decision='approve'").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_portable_relay").fetchone()[0], 2)

    def test_shared_allowance_suppresses_next_call_after_restart(self):
        self.charter(create=True, limit=1)
        report = advance(lambda: self.charter(limit=1), stop="held")
        self.assertTrue(report["missing"])
        self.assertEqual(report["available"], 0)
        self.assertEqual(sum(j["calls"] for j in report["jobs"]), 1)
        self.assertEqual(self.charter(limit=1).tick()["state"], "held")

    def test_failing_external_witness_cannot_move_credit(self):
        class Reject:
            version = "dry-v1"
            def verify(self, case, answer, *, operation):
                return {"passed": False}
        self.charter(create=True, witness=Reject(), include_update=False)
        report = advance(lambda: self.charter(witness=Reject(), include_update=False), stop="held")
        self.assertEqual(len(report["missing"]), 2)
        self.assertFalse(any(r["state"] == "verified" for r in report["jobs"]))

    @skipUnless(which("make") and which("cc"), "Requires GNU make and C")
    def test_unseen_headers_really_compile_after_reopening(self):
        from scripts import autonomous_build as pilot
        # Run the exact scenario with new private handles on each wake. The
        # CLI also creates a fresh OS process each time.
        workspace=seeded_roster.init(self)
        pilot.prepare(self.home / "pilot",workspace)
        root = self.home / "pilot"
        report = advance(lambda: pilot.workshop(root,workspace))
        passes = [j for j in report["jobs"] if j["state"] == "verified"]
        self.assertEqual(len(passes), 4)
        self.assertTrue(all(json.loads((root / f'verify-{j["operation"]}.json').read_text())["passed"]
                            for j in passes))
        self.assertTrue(any(r["state"] == "rejected" for r in report["jobs"]))
        self.assertEqual(sum(j["interventions"] for j in report["jobs"]), 0)
        self.assertLessEqual(sum(j["calls"] for j in report["jobs"]), pilot.CAP)
        ledger = pilot._ledger(root,workspace)
        self.assertEqual(ledger["combined"]["kinds"]["ordinary"], sum(j["calls"] for j in report["jobs"]))
        self.assertLess(ledger["combined"]["charges"], sum(r["charges"] for r in ledger["stores"].values()))
        self.assertGreater(ledger["combined"]["unknown"], 0)
