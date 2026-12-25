"""Never choose a parser by name alone or send private demonstrations as prompts."""
from contextlib import redirect_stdout
from importlib.util import find_spec
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import source_ref
from studio.agent import Agent, main


@skipUnless(find_spec("wasmtime"), "Install the standalone tools extra")
class Practice(TestCase):
    objective = "Which package failed?"
    first = [dict(input="a crate[zip] @1", output="zip"), dict(input="b crate[second]!2", output="second")]
    changed = [dict(input="b item[x]/3", output="x"), dict(input="d part[file]!5", output="file")]

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.agent = Agent.create(self.root / "author", "Builder")
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("no network")))

    def task(self, examples=None, text="Failed package crate[stdio]."):
        return self.agent.goal(self.objective, text=text, selection=source_ref.records(text, by_format=True), examples=examples or self.first)

    def test_learns_reuses_and_preserves_exact_method_after_restart_and_restore(self):
        goal = self.task()
        self.assertEqual(self.agent.inspect()["tools"], [])
        trial = self.agent.run(goal=goal)["method"]
        self.assertEqual((trial["decision"], trial["passed"]), ("author", 3))
        self.agent.export(self.root / "saved")
        for a in (Agent(self.agent.path), Agent.restore(self.root / "copy", self.root / "saved")):
            self.assertEqual(a.run(goal=goal, steps=3)["text"], "stdio")
            self.assertEqual(len(a.recall("package")), 1)
            snapshots = a.inspect()["checkpoints"]
            self.assertEqual([c["phase"] for c in snapshots], ["input", "learn", "plan", "tool", "summarize"])
            self.assertEqual(snapshots[3]["receipt"]["tool"]["digest"], trial["digest"])
        other = self.task(text="Failed package crate[other].")
        self.assertEqual(self.agent.run(goal=other)["method"]["decision"], "reuse")
        self.assertEqual(self.agent.run(goal=other, steps=3)["text"], "other")
        self.assertEqual(len(self.agent.inspect()["tools"]), 1)

    def test_a_method_that_passes_the_examples_must_keep_the_demonstrated_selector(self):
        # A variable label and a fixed label happen to agree on both inputs.
        prior = self.agent.synthesize("Slices", self.changed, objective=self.objective, purpose=self.objective)
        self.assertTrue(prior["ok"])
        goal = self.task(text="item[other]")
        learned = self.agent.run(goal=goal)["method"]
        self.assertNotEqual(learned["id"], prior["id"])
        self.assertEqual(Agent(self.agent.path).run(goal=goal, steps=3)["state"], "help")
        for text in ("crate[current] item[other]", "item[other] crate[current]"):
            next_goal = self.task(text=text)
            actual = Agent(self.agent.path)
            self.assertEqual(actual.run(goal=next_goal)["method"]["decision"], "reuse")
            self.assertEqual(actual.run(goal=next_goal, steps=3)["text"], "current")

    def test_an_inconclusive_lesson_cannot_borrow_a_broader_reader(self):
        old = self.agent.synthesize("Slots", self.changed, objective=self.objective, purpose=self.objective)
        self.assertTrue(old["ok"])
        uncertain = [dict(self.first[0], input=self.first[0]["input"]+" zip"), self.first[1]]
        goals = [self.task(uncertain, text) for text in ("item[other]", "item[other] crate[right]")]
        for task in goals:
            self.assertEqual(self.agent.run(goal=task, steps=4)["state"], "help")
        narrow = self.agent.synthesize("Named", self.first, objective=self.objective, purpose=self.objective)
        self.assertTrue(narrow["ok"])
        for task, expected in zip(goals, (None, "right")):
            self.agent.replan(task, tool=narrow["id"])
            result = Agent(self.agent.path).run(goal=task, steps=4)
            self.assertEqual(result.get("text"), expected)
            self.assertEqual(result["state"], "help" if expected is None else "completed")

    def test_passing_the_examples_is_insufficient_for_an_unverified_method(self):
        from studio import agent_synthesis, agent_tools
        # The old reader can replay both examples but implements only a suffix.
        legacy = agent_synthesis.proposal("Parcel", self.first, purpose=self.objective)
        legacy["source"] = agent_synthesis._compile([("rate[", "]")])
        with patch.object(agent_synthesis, "proposal", return_value=legacy):
            old = self.agent.synthesize("Parcel", self.first, objective=self.objective)
        self.assertTrue(old["ok"])
        with self.agent.store() as db:
            card, = agent_tools.discover(db, self.agent.actor, self.objective)
        self.assertTrue(card["manual_only"])
        goal = self.task()
        current = self.agent.run(goal=goal)["method"]
        self.assertEqual(current["decision"], "author")
        self.assertNotEqual(current["id"], old["id"])
        self.assertEqual(Agent(self.agent.path).run(goal=goal, steps=3)["text"], "stdio")

    def test_disagreement_causes_revision_and_superseded_trial_cannot_silently_run_it(self):
        prior = self.task()
        a = self.agent
        old = a.run(goal=prior)["method"]
        goal = self.task(self.changed, "Failed package item[test]/99")
        new = a.run(goal=goal)["method"]
        self.assertEqual((new["id"], new["version"]), (old["id"], 2))
        self.assertEqual(new["checked"][0]["result"], "mismatch")
        self.assertEqual(a.run(goal=prior, steps=3)["state"], "help")
        self.assertEqual(a.run(goal=goal, steps=3)["text"], "test")

    def test_incompatible_examples_hold_the_new_task_and_preserve_the_old_parser(self):
        prior = self.task()
        self.assertTrue(self.agent.run(goal=prior)["method"]["ok"])
        changed = [dict(input="b item<x>/3", output="x"), dict(input="d item<file>/5", output="file")]
        goal = self.task(changed, "Failed package item<test>/99")
        held = self.agent.run(goal=goal)
        self.assertEqual(held["state"], "help")
        self.assertIn("0/3 previous cases", held["reason"])
        reopened = Agent(self.agent.path)
        failed, current = reopened.inspect()["tools"]
        self.assertEqual((failed["state"], failed["regression"]["passed"]), ("failed", 0))
        self.assertTrue(current["personal"])
        self.assertEqual(reopened.run(goal=prior, steps=3)["text"], "stdio")

    def test_underconstrained_problem_can_ask_for_help_then_other_goals_advance(self):
        ambiguous = self.task([dict(input="x", output="abc"), dict(input="y", output="abc")])
        self.assertEqual(self.agent.run()["state"], "help")
        self.assertEqual(self.agent.inspect()["tools"], [])
        self.task()
        self.assertEqual(self.agent.run(steps=4)["text"], "stdio")
        self.agent.replan(ambiguous, tool=self.agent.inspect()["tools"][0]["id"])
        self.assertEqual(self.agent.run(steps=3)["text"], "stdio")

    def test_cli_no_extra_grants_and_pause_before_learning(self):
        file = self.root / "labels.json"
        file.write_text(json.dumps(self.first))
        args = ["--db", str(self.agent.path), "goal", self.objective, "--examples", str(file),
                "--args", json.dumps("Failed package crate[core]."),
                "--selection", json.dumps(source_ref.record("Failed package crate[core].")["selection"])]
        with redirect_stdout(StringIO()):
            self.assertEqual(main(args), 0)
        self.agent.pause()
        self.assertEqual(self.agent.run()["state"], "paused")
        self.assertEqual(self.agent.inspect()["tools"], [])
        self.agent.resume()
        self.assertEqual(self.agent.run(steps=4)["text"], "core")
        self.assertEqual(self.agent.inspect()["tools"][0]["capabilities"], [])
        self.assertFalse(self.agent.inspect()["selected"])

    def test_validation_does_not_create_a_goal_or_cross_a_boundary(self):
        for examples in [[], [self.first[0]]*2, self.first*3, [{"bad": 1}, {"bad": 2}]]:
            with self.assertRaises(ValueError):
                self.agent.goal(self.objective, examples=examples)
        with self.assertRaises(ValueError):
            self.agent.goal(self.objective, examples=self.first, tool="unrelated")
        self.task()
        with self.assertRaises(ValueError):
            self.agent.run(steps=0)
        self.assertEqual(self.agent.inspect()["tools"], [])


@skipUnless(find_spec("wasmtime"), "Install the standalone tools extra")
class CanonicalPractice(TestCase):
    def check(self, location):
        from studio import agent_models, agent_tools
        agent = Agent.create(location, "Builder")
        cases = (("Café", "Cafe\u0301", "Cafe"),
                 ("Re\u0301sume\u0301", "Résumé", "Resume"))
        originals = {}
        for name, query, _ in cases:
            tool = agent.synthesize(name, Practice.first, objective=name, purpose=name)
            self.assertTrue(tool["ok"], tool)
            originals[query] = tool

        with patch.object(agent_models, "HTTPConnection", side_effect=AssertionError("Offline only")) as http:
            for name, query, unaccented in cases:
                with self.subTest(name=name, query=query):
                    original = originals[query]
                    source = "Failed package crate[stdio]."
                    goal = agent.goal(query, examples=Practice.first, text=source, exact=True,
                                      selection=source_ref.records(source, by_format=True))
                    current = Agent(agent.path)
                    method = current.run(goal=goal)["method"]
                    self.assertEqual((method["decision"], method["id"], method["version"], method["digest"]),
                                     ("reuse", original["id"], original["version"], original["digest"]))
                    result = current.run(goal=goal, steps=3)
                    self.assertEqual((result["state"], result["text"], result["receipt"]["delivery"]),
                                     ("completed", "stdio", "exact"))
                    with current.store() as db:
                        observed = db.execute("SELECT receipt FROM checkpoints WHERE goal=? AND phase='tool'",
                                              (goal,)).fetchone()
                        pin = json.loads(observed["receipt"])["tool"]
                        self.assertEqual((pin["id"], pin["version"], pin["digest"]),
                                         (original["id"], original["version"], original["digest"]))
                        for term in (name, query, f"({query.upper()})"):
                            cards = agent_tools.discover(db, current.actor, term)
                            self.assertEqual([card["id"] for card in cards], [original["id"]])
                        self.assertEqual(agent_tools.discover(db, current.actor, unaccented), [])
                        self.assertEqual(agent_tools.discover(db, current.actor, query, shared_only=True), [])
            http.assert_not_called()
        self.assertEqual({(v["id"], v["version"], v["digest"]) for v in agent.inspect()["tools"]},
                         {(v["id"], v["version"], v["digest"]) for v in originals.values()})

    def test_local_canonical_equivalent_practice_reuses_current_method(self):
        self.check(Path(self.enterContext(TemporaryDirectory()))/"personal")

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable PostgreSQL")
    def test_postgres_canonical_equivalent_practice_reuses_current_method(self):
        from studio import agent_cloud
        from tests.pg_fixture import pg_pool
        self.check(agent_cloud.Fleet(self.enterContext(pg_pool()), os.urandom(32)).slot("personal"))
