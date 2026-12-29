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

from studio import agent_inference, org_expenses, org_store
from studio.agent import Agent
from studio.agent_connector import Studio
from tests.portable_challenge import Challenge, Problem
from studio.agent_store import digest
from studio.agent_volunteer import Volunteer
from tests import seeded_roster


OBJECTIVE = "Which dependency failed?"
PEOPLE = ("auxpow", "protocol")


def example(label, index, suffix="release"):
    return dict(input=f"Failure {index}: dependency failed for {label}-{suffix}", output=label)


def charter(root, *, workspace, create=False, slots=None, grants=None,
            limit=10, caps=(6, 4), include_update=True, witness=None, independent=False, initial=None):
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
                         kinds=(grants or {}).get(member, ["relay"]),
                         expires=int(time.time()) + 3600)
    for member in PEOPLE:
        agents[member].connect(Studio(workspace, member), reconcile=False)
    # Each worker learns separately. A previously seen compound value checks
    # whether the next revision still preserves that complete field.
    examples = {"initial": initial if initial is not None else
                [example("first-stable" if independent else "first", "a"), example("second", "b")]}
    from studio import source_ref
    def trial(label, index):
        brief = example(label, index)["input"]
        return Problem(brief, label, selection=source_ref.records(brief, by_format=True))

    problems = {"initial": trial("trial", "c")}
    second = {"initial": [example("new-api", "d"), example("another", "e")]}
    if include_update:
        examples["update"] = [example("test", "f", "debug"), example("extra", "g", "special")]
        second["update"] = [example("west", "i", "debug"), example("east", "j", "custom")]
        problems["update"] = trial("build-header", "h")
    return Challenge(agents["coordinator"], "joint", objective=OBJECTIVE, problems=problems,
                     volunteers=[Volunteer(agents["auxpow"], caps[0], examples),
                                 Volunteer(agents["protocol"], caps[1], second if independent else {})], limit=limit, witness=witness)


def advance(open_again, *, stop="completed"):
    for _ in range(60):
        study = open_again()
        event = study.tick()
        if event["state"] == stop:
            return study.board.inspect()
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

    def test_trial_must_be_unseen_across_all_cases_and_people(self):
        c = self.charter(create=True, independent=True)
        for person in c.people.values():
            for row in person.examples["initial"]:
                for brief in (row["input"], "Different heading.\n" + row["input"]):
                    problems = dict(c.problems, update=Problem(brief, row["output"]))
                    with self.assertRaisesRegex(ValueError, "separate"):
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
        self.assertEqual(c.tick()["state"], "verified")
        self.assertEqual(self.charter(include_update=False).tick()["state"], "held")

    def test_a_reused_private_implementation_is_never_transferred(self):
        c = self.charter(create=True, include_update=False)
        teacher = c.people["auxpow"]
        teacher.agent.synthesize(OBJECTIVE, teacher.examples["initial"], objective=OBJECTIVE)
        plan = advance(lambda: self.charter(include_update=False), stop="held")
        self.assertIn("initial:protocol", plan["missing"])
        self.assertFalse(teacher.agent.inspect()["selected"])
        self.assertFalse(c.people["protocol"].agent.inspect()["tools"])
        reply, = self.charter(include_update=False).people["protocol"].agent.inbox()
        self.assertIn("practice is private", reply["text"])

    def test_cold_tick_reconciles_a_withdrawal_after_lost_private_commit(self):
        c = self.charter(create=True, include_update=False, independent=True)
        plan = advance(lambda: self.charter(include_update=False, independent=True))
        job = next(j for j in plan["jobs"] if j["state"] == "verified")
        actor = c.people[job["member"]].agent
        with patch.object(actor, "withdraw_evaluation", side_effect=OSError("slot offline")):
            with self.assertRaises(OSError):
                c.withdraw(job["operation"], "Test withdrawn")
        charges = actor.inspect()["costs"]
        recovered = self.charter(include_update=False, independent=True)
        self.assertEqual(recovered.tick()["state"], "held")
        with actor.store() as db:
            receipt, = agent_inference.deliveries(db, actor.actor, job["goal"])
            self.assertFalse(receipt["checked"])
        self.assertEqual(actor.inspect()["costs"], charges)

    def test_unseen_compound_value_cannot_earn_credit_for_a_partial_match(self):
        options = dict(independent=True, initial=[example("first", "a"), example("second", "b")])
        self.charter(create=True, **options)
        report = advance(lambda: self.charter(**options), stop="held")
        self.assertEqual(report["missing"], ["update:auxpow"])
        rejected = [r for r in report["jobs"] if r["need"] == "update:auxpow"]
        self.assertTrue(rejected)
        for job in rejected:
            self.assertEqual(job["state"], "rejected")
            self.assertEqual(job["trace"]["answer"], "build")
            self.assertFalse(any(x["passed"] for x in job["trace"]["attempts"]))

    def test_cold_participants_recover_private_work_and_withdraw_one_check(self):
        self.charter(create=True, independent=True)
        report = advance(lambda: self.charter(independent=True))
        self.assertEqual(len([r for r in report["jobs"] if r["state"] == "verified"]), 4)
        # A failed local regression precedes the model reservation.
        self.assertEqual(len(report["jobs"]), 6)
        self.assertEqual([j["calls"] for j in report["jobs"] if j["state"] == "verified"], [1] * 4)
        self.assertEqual([j["calls"] for j in report["jobs"] if j["state"] == "rejected"], [0] * 2)
        study = self.charter(independent=True)
        rejected = [j for j in report["jobs"] if j["state"] == "rejected"]
        self.assertEqual({j["need"] for j in rejected}, {"update:auxpow", "update:protocol"})
        for person in study.people.values():
            with person.agent.store() as db:
                version, state, validation = db.execute(
                    "SELECT version,state,validation FROM agent_tool_versions ORDER BY version DESC LIMIT 1").fetchone()
                self.assertEqual((version, state), (2, "failed"))
                regression = json.loads(validation)["regression"]
                self.assertFalse(regression["ok"])
                self.assertLess(regression["passed"], regression["total"])
        owners = {}
        for j in report["jobs"]:
            self.assertEqual(digest(j["trace"]), j["evidence"])
            if j["state"] == "verified":
                tool = j["trace"]["tool"]["tool"]
                self.assertNotIn("operation", tool)
                self.assertEqual(tool["version"], 1)
                self.assertEqual(owners.setdefault(tool["id"], j["member"]), j["member"])
                with study.people[j["member"]].agent.store() as db:
                    row = db.execute("SELECT author FROM agent_tools WHERE id=?", (tool["id"],)).fetchone()
                    self.assertEqual(row[0], j["member"])
        self.assertEqual(set(owners.values()), set(PEOPLE))
        first = next(j for j in report["jobs"] if j["state"] == "verified")
        author = study.people[first["member"]].agent
        costs = author.inspect()["costs"]
        with author.store() as db:
            self.assertTrue(agent_inference.deliveries(db, author.actor, first["trace"]["goal"])[0]["passed"])
        for _ in range(2):
            study.withdraw(first["operation"], "Independent evidence withdrawn.")
        restored = self.charter(independent=True)
        self.assertEqual(restored.tick()["state"], "held")
        after = restored.board.inspect()
        self.assertEqual(after["peak_bound"], report["peak_bound"])
        self.assertEqual(after["missing"], [first["need"]])
        self.assertEqual(len(after["jobs"]), len(report["jobs"]))
        self.assertEqual(costs, author.inspect()["costs"])
        with author.store() as db:
            self.assertFalse(agent_inference.deliveries(db, author.actor, first["trace"]["goal"])[0]["checked"])

    def test_changing_the_objective_prevents_an_assignment_reply(self):
        c = self.charter(create=True, include_update=False)
        for state in ("inconclusive", "ready", "ready"):
            self.assertEqual(c.tick()["state"], state)
        send = Studio.relay_send

        def change(studio, binding, item):
            with studio._db(write=True) as db:
                db.execute("UPDATE org_control SET goal=%s", ("A different objective",))
            return send(studio, binding, item)

        with patch.object(Studio, "relay_send", change):
            self.assertEqual(c.tick()["state"], "held")
        author = c.people[PEOPLE[0]].agent
        author.sync()
        with author._studio._db() as db:
            self.assertNotEqual(org_expenses.current(db), org_expenses.objective_id(OBJECTIVE))
            self.assertIsNone(db.execute("SELECT 1 FROM org_portable_relay WHERE kind='reply'").fetchone())

    def test_delivered_comparison_survives_a_private_draft_but_not_as_current_guidance(self):
        c = self.charter(create=True, include_update=False)
        for state in ("inconclusive", "ready", "ready"):
            self.assertEqual(c.tick()["state"], state)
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

    def test_independent_private_practice_needs_only_relay_permission(self):
        study = self.charter(create=True, include_update=False, independent=True)
        plan = advance(lambda: study)
        self.assertEqual(len(plan["jobs"]), 2)
        for person in study.people.values():
            self.assertFalse(person.agent.inbox())
            self.assertFalse(person.agent.outbox())
            self.assertFalse(person.agent.inspect()["selected"])
            self.assertTrue(person.agent.inspect()["tools"])

    def test_wait_for_an_already_contacted_teacher_only_on_their_work(self):
        c = self.charter(create=True, grants={"protocol":["relay","read"]})
        worker = c.people["protocol"]
        prior = dict(member="protocol", need="initial:protocol", method="ask:auxpow",
                     peak=0, state="verified", trace={"peer":"auxpow"})
        request = dict(objective=OBJECTIVE, case="update", need="update:protocol",
                       teachers=set(), jobs=[prior])
        self.assertIsNone(worker.volunteer(**request, practiced_by={"auxpow"}))
        self.assertTrue(worker.volunteer(**request, practiced_by=set()).method.startswith("answer:"))

    def test_reconnecting_a_worker_does_not_send_an_interrupted_assignment_reply(self):
        c = self.charter(create=True, include_update=False)
        for state in ("inconclusive", "ready", "ready"):
            self.assertEqual(c.tick()["state"], state)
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
        for state in ("inconclusive", "ready", "ready"):
            self.assertEqual(challenge.tick()["state"], state)
        question, author = challenge.board.inspect()["jobs"]
        self.assertNotEqual(question["member"], author["member"])
        challenge.board.withdraw(question["operation"], "Question withdrawn.")
        cold = self.charter(include_update=False)
        with patch("studio.agent_relay.send", side_effect=AssertionError("Answer after withdrawal")):
            self.assertEqual(cold.tick()["state"], "verified")
            self.assertEqual(cold.people[author["member"]].agent.outbox(), [])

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
        self.assertEqual(ledger["stores"]["studio"]["charges"], 0)
        self.assertEqual(ledger["combined"]["charges"], sum(r["charges"] for r in ledger["stores"].values()))
        self.assertGreater(ledger["combined"]["unknown"], 0)
