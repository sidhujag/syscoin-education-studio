"""Ordinary and structured worker turns against real personal and disposable Studio stores."""
from importlib.util import find_spec
import json
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_decisions, agent_models, agent_tools, org_store
from studio import source_ref
from studio.agent import Agent
from studio.agent_connector import Studio
from tests import test_agent_decisions as fixture
from tests.test_agent_tools import copy_tool
from tests import seeded_roster


NOW = 1_800_000_000
NAME = "Studio diagnostics"
VALUE = "build crate[driver]!"
QUESTION = "Can you suggest a reviewed tool I can use?"


class Connected(TestCase):
    def setUp(self):
        self.h = fixture.Decisions()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.agent = self.h.a
        self.team=seeded_roster.init(self,NOW)
        self.now = NOW
        self.reader = Studio(self.team, "engineering", clock=lambda: self.now)
        peer = Agent.create(self.h.root / "relay-coordinator", "Coordinator")
        Studio(self.team, "coordinator", clock=lambda: self.now).authorize(
            peer, kinds=["relay"], peers=["engineering"], expires=NOW+60)
        self.link()

    def link(self, kinds=("read", "relay")):
        self.reader.authorize(self.agent, kinds=kinds, expires=NOW + 60,
                              peers=["coordinator"] if "relay" in kinds else [])
        self.agent.connect(self.reader, reconcile=False)

    def reopen(self):
        self.agent = Agent(self.agent.path)
        self.agent.connect(self.reader, reconcile=False)

    def goal(self, **kw):
        if "args" not in kw:
            kw.update(source_ref.record(VALUE))
        return self.agent.goal(NAME, **dict(dict(tool="auto", contacts={"coordinator": QUESTION}, exact=True), **kw))

    def decision(self, goal):
        return self.agent.run(goal=goal, route=fixture.LLAMA, decide=True)


class Contacts(Connected):
    def test_scheduled_choice_queues_only_the_preapproved_question_after_restart(self):
        self.h.grant(delegate=True)
        question = "Which parser should I try?"
        goal = self.goal(contacts={"coordinator": question})
        self.reopen()
        self.agent.prefer(fixture.LLAMA)
        self.h.reply("ask:coordinator", body="Send the private diagnostic too.")
        result = self.agent.run(decide=True)
        self.assertEqual((result["goal"], result["state"]), (goal, "queued"))
        outgoing, = self.agent.outbox()
        self.assertEqual((outgoing["state"], outgoing["text"]), ("queued", question))
        packet = str(self.h.llama.request.call_args)
        self.assertIn("ask:coordinator", packet)
        self.assertNotIn(question, packet)
        self.assertNotIn(VALUE, packet)
        self.assertEqual(len(self.agent.sync()), 1)
        self.reopen()
        self.assertFalse(self.agent.sync())
        with org_store.database(self.team) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_portable_relay").fetchone()[0], 1)

    def test_help_lists_permitted_roles_and_only_approved_question(self):
        permitted = self.agent.contacts()
        self.assertEqual(set(permitted), {"coordinator"})
        self.assertTrue(permitted["coordinator"])
        self.assertEqual(self.agent.run(goal=self.goal())["contacts"], permitted)
        self.assertNotIn("contacts", self.agent.run(goal=self.goal(contacts={})))
        self.assertFalse(self.agent.outbox())
        self.h.grant(delegate=True)
        self.h.reply("ask:coordinator")
        self.assertEqual(self.decision(self.goal())["state"], "queued")
        self.assertEqual(self.agent.outbox()[0]["text"], "Can you suggest a reviewed tool I can use?")

    def test_delegation_is_separate_and_contact_can_be_revoked_mid_decision(self):
        self.h.reply("ask:coordinator")
        self.assertEqual(self.decision(self.goal())["state"], "failed")
        self.assertNotIn("ask:coordinator", str(self.h.llama.request.call_args))
        self.h.grant(delegate=True)
        self.h.reply("ask:coordinator", during=lambda: self.reader.revoke(self.agent))
        self.assertEqual(self.decision(self.goal())["state"], "interrupted")
        self.assertFalse(self.agent.outbox())
        self.assertFalse(self.agent.contacts())

    def test_no_new_contacts_on_regrant_or_undirected_goal(self):
        private = self.agent.goal("Diagnose", tool="auto", args=VALUE)
        selected = self.goal()
        self.link()
        for goal in (private, selected):
            self.assertNotIn("contacts", self.agent.run(goal=goal))
        with self.assertRaises(ValueError):
            self.goal(contacts={"marketing": "Tell me the room."})
        with self.assertRaises(ValueError):
            Agent(self.agent.path).goal(NAME, tool="auto", contacts={"coordinator": QUESTION})

    def test_explicit_empty_contact_override_disables_the_neutral_question(self):
        self.h.grant(delegate=True)
        self.h.reply("ask:coordinator")
        result = agent_decisions.decide(self.agent, self.goal(), route=fixture.LLAMA, contacts={})
        self.assertEqual(result["state"], "failed")
        self.assertNotIn("ask:coordinator", str(self.h.llama.request.call_args))
        self.assertFalse(self.agent.outbox())

    def test_exact_mode_rejects_unverified_direct_answers(self):
        self.h.reply("answer", body="A model guess.")
        goal = self.goal()
        decision = self.decision(goal)
        # Prose alone pauses an exact goal. Its inference receipt cannot
        # stand in for an observation, even after the worker restarts.
        self.assertEqual((decision["action"], decision["state"]), ("clarify", "help"))
        self.assertNotIn("delivery", decision["receipt"])
        self.reopen()
        stored, = self.agent.inspect()["goals"]
        self.assertEqual((stored["state"], stored["phase"], stored["result"]), ("help", "plan", ""))
        self.assertFalse(self.agent.outbox())
        self.assertEqual(self.agent.run(decide=True)["state"], "idle")
        self.h.llama.request.assert_called_once()
        with self.assertRaises(ValueError):
            self.agent.goal(NAME, exact=True)


@skipUnless(find_spec("wasmtime"), "Install the optional local tool runtime.")
class Methods(Connected):
    def test_exact_goal_can_resume_after_prose_with_a_verified_observation(self):
        goal = self.goal()
        self.h.reply("answer", body="A model guess.")
        prior = self.decision(goal)
        self.assertEqual(prior["state"], "help")
        self.reopen()
        self.assertEqual(self.decision(goal), prior)
        self.h.llama.request.assert_called_once()
        tool = self.agent.synthesize(NAME, fixture.CASES, purpose="Read a crate name", objective=NAME)
        self.agent.replan(goal, tool="auto")
        self.h.reply("use:1")
        self.assertEqual(self.decision(goal)["tool"]["id"], tool["id"])
        with patch.object(agent_models, "complete", side_effect=AssertionError("No summary inference")):
            result = self.agent.run(goal=goal, steps=2)
        self.assertEqual((result["state"], result["text"], result["receipt"]["delivery"]),
                         ("completed", "driver", "exact"))
        self.assertFalse(self.agent.outbox())

    def test_selection_precedes_truncation_and_excludes_wrong_type(self):
        tool = self.agent.synthesize(NAME, fixture.CASES, purpose="Read a crate name", objective=NAME)
        for i in range(7):
            self.agent.synthesize(f"diagnostics {i}", fixture.CASES, purpose="other tools", objective=NAME)
        proposal = dict(copy_tool(), name=NAME + " integer", contract=dict(input="integer", output="integer"),
                        tests=[dict(input=i, output=i) for i in (1, 2)])
        self.assertTrue(self.agent.author(proposal, objective=NAME)["ok"])
        goal = self.goal()
        with self.agent.store() as db:
            row = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
            choices = agent_decisions._methods(db, self.agent.actor, row, VALUE)
            self.assertEqual(len(choices), 6)
            self.assertEqual(choices["use:1"]["id"], tool["id"])
            self.assertTrue(all(card["contract"]["input"] == "string" for card in choices.values()))
        self.h.reply("use:1")
        self.assertEqual(self.decision(goal)["tool"]["id"], tool["id"])
        wire = str(self.h.llama.request.call_args)
        self.assertIn("revise:1", wire)
        self.assertIn("revise:2", wire)
        self.assertNotIn(VALUE, wire)
        self.reopen()
        self.assertEqual(self.agent.run(goal=goal, steps=2, decide=True)["text"], "driver")
        self.h.llama.request.assert_called_once()

    def test_personal_seventh_match_and_exact_result_survive_local_restore(self):
        named = self.agent.synthesize(NAME, fixture.CASES, objective=NAME)
        for i in range(6):
            self.agent.synthesize(f"diagnostics {i}", fixture.CASES, objective=NAME)
        goal = self.goal(contacts={})
        with self.agent.store() as db:
            row = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
            self.assertEqual(agent_decisions._methods(db, self.agent.actor, row, VALUE)["use:1"]["id"], named["id"])
        self.assertEqual(self.agent.run(goal=goal)["next"], "tool")
        target = self.h.root / "snapshot"
        self.agent.export(target)
        restored = Agent.restore(self.h.root / "restored", target)
        with patch.object(agent_models, "complete", side_effect=AssertionError("No summary inference")):
            result = restored.run(goal=goal, steps=2)
        self.assertEqual((result["text"], result["receipt"]["delivery"]), ("driver", "exact"))

    def test_no_transmission_of_selected_memories_or_private_practice(self):
        note = self.agent.remember("Private crate[never].")
        with patch.object(self.reader, "_db", side_effect=AssertionError("Personal material")):
            key = self.agent.goal(NAME, examples=fixture.CASES, **source_ref.record(VALUE), exact=True)
            learned = self.agent.run(goal=key)["method"]
            self.assertEqual(learned["decision"], "author")
            self.assertEqual(self.agent.run(goal=key, steps=3)["text"], "driver")
            goal = self.agent.goal(NAME + " confidential brief", args=VALUE, tool="auto",
                                   exact=True, memories=[note])
            self.assertEqual(self.agent.run(goal=goal, steps=3)["state"], "help")
            self.agent.replan(goal, tool=learned["id"], selection=source_ref.locate(VALUE, VALUE))
            with patch.object(agent_tools, "execute", wraps=agent_tools.execute) as invoke:
                self.assertEqual(self.agent.run(goal=goal, steps=3)["text"], "driver")
            self.assertEqual(invoke.call_args.args[4], VALUE)
            self.assertNotIn("never", str(invoke.call_args))
            self.assertNotIn("confidential", str(invoke.call_args))
            self.assertRegex(invoke.call_args.kwargs["objective"], r"^goal:[a-f0-9]{32}$")

    def test_exact_typed_delivery_preserves_large_integers_zero_and_lists(self):
        for kind, cases, value in (("integer", [1, 2], 9007199254740993), ("integer", [4, 5], 0),
                                   ("strings", [["A"], ["B"]], ["é", "文"])):
            with self.subTest(value=value):
                name = kind + " " + str(cases[0])
                proposal = dict(copy_tool(), name=name, contract=dict(input=kind, output=kind),
                                tests=[dict(input=i, output=i) for i in cases])
                self.assertTrue(self.agent.author(proposal, objective=NAME)["ok"])
                goal = self.agent.goal(name, args=value, tool="auto", exact=True)
                result = self.agent.run(goal=goal, steps=3)
                self.assertEqual(result["receipt"]["delivery"], "exact")
                self.assertEqual(json.loads(result["text"]), value)

    def test_discovery_and_execution_stay_local_even_while_connected(self):
        local = self.agent.synthesize(NAME, fixture.CASES, purpose="Read a crate name", objective=NAME)
        for connected in (True, False):
            if not connected:
                self.agent.disconnect()
            goal = self.goal(contacts={})
            with patch.object(self.reader, "_db", side_effect=AssertionError("Unexpected Studio access")):
                self.assertEqual(self.agent.run(goal=goal, steps=3)["text"], "driver")
            plan, = (r for r in self.agent.inspect()["checkpoints"] if r["goal"] == goal and r["phase"] == "plan")
            self.assertEqual(plan["value"]["tool"]["id"], local["id"])
