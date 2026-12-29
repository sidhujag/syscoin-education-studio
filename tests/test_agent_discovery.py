"""Ordinary and structured worker turns against real personal and disposable Studio stores."""
from importlib.util import find_spec
import json
from unittest import TestCase, skipUnless
from unittest.mock import patch

from tests import portable_history
from tests.tool_signatures import sign_release
from studio import agent_cloud, agent_decisions, agent_local, agent_models, agent_tools, agent_wasm, org_store, org_portable_tools
from studio import source_ref
from studio.agent import Agent
from studio.agent_connector import Unavailable
from tests.portable_history import Studio
from tests import test_agent_decisions as fixture
from tests.test_agent_tools import copy_tool
from tests import seeded_roster


NOW = 1_800_000_000
NAME = "Studio diagnostics"
VALUE = "build crate[driver]!"
BLIND = [dict(input="test crate[file]?", output="file"), dict(input="stage crate[case].", output="case")]


class Connected(TestCase):
    def setUp(self):
        self.h = fixture.Decisions()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.agent = self.h.a
        self.team=seeded_roster.init(self,NOW)
        self.now = NOW
        self.reader = Studio(self.team, "engineering", clock=lambda: self.now)
        self.link()

    def publish_tool(self,actor,*,objective,request_id,proposal=None,name=None,examples=None,purpose=None):
        """One authored, tested local artifact through a saved Studio transfer receipt."""
        if not hasattr(self,"_authors"):
            self._authors={}
        if actor not in self._authors:
            author=Agent.create(self.h.root/("shared-author-"+actor),actor,actor=actor)
            host=Studio(self.team,actor,clock=lambda:self.now)
            host.authorize(author,kinds=["tool"],expires=NOW+60)
            author.connect(host)
            self._authors[actor]=author
        author=self._authors[actor]
        local=(author.author(proposal,objective=objective,request_id=request_id) if proposal is not None else
               author.synthesize(name,examples,purpose=purpose,objective=objective,request_id=request_id))
        self.assertTrue(local["ok"])
        operation=portable_history.select(author, local["id"],version=local["version"])
        tool,=author.sync(only=operation)
        self.assertEqual((tool["state"],tool["review"]),("shared","pending"))
        return tool

    def link(self, kinds=("read", "use", "relay")):
        self.reader.authorize(self.agent, kinds=kinds, expires=NOW + 60,
                              hosted_peers=["coordinator"] if "relay" in kinds else [])
        self.agent.connect(self.reader, reconcile=False)

    def reopen(self):
        self.agent = Agent(self.agent.path)
        self.agent.connect(self.reader, reconcile=False)

    def goal(self, **kw):
        if "args" not in kw:
            kw.update(source_ref.record(VALUE))
        return self.agent.goal(NAME, **dict(dict(tool="auto", shared=True, exact=True), **kw))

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

    def test_help_lists_permitted_roles_and_default_question_contains_no_task_data(self):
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
            Agent(self.agent.path).goal(NAME, tool="auto", shared=True)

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
        self.assertEqual(self.decision(goal)["state"], "failed")
        self.assertFalse(self.agent.inspect()["goals"][0]["result"])
        with self.assertRaises(ValueError):
            self.agent.goal(NAME, exact=True)


@skipUnless(find_spec("wasmtime"), "Install the optional local tool runtime.")
class Methods(Connected):
    def approve(self, tool, reviewer, *, key="approval"):
        with org_store.database(self.team, write=True) as db:
            result = portable_history.evaluate(db, reviewer, tool["id"], tool["version"], BLIND,
                                          objective=NAME, request_id=key, now=self.now)
            self.assertTrue(result["ok"], result)
            sign_release(db, reviewer, tool["id"], tool["version"], now=self.now, reason="Checked.",registry=org_portable_tools)

    def native(self, *, approve=True):
        # There is no central author in the current product. Exercise an
        # independently tested, explicitly selected tool through the trusted
        # current native registry rather than running actor SQL on Studio.
        tool=self.publish_native(request_id="native")
        if approve:
            self.approve(tool,tool["reviewer"])
        return tool

    def publish_native(self, *, request_id):
        return self.publish_tool("auxpow",name=NAME,examples=fixture.CASES,purpose="Read a crate name",
                                 objective=NAME,request_id=request_id)

    def portable(self):
        author = Agent.create(self.h.root / "partner", "Flint")
        host = Studio(self.team, "protocol", clock=lambda: self.now)
        host.authorize(author, kinds=["tool"], expires=NOW + 60)
        author.connect(host)
        tool = author.synthesize("Portable diagnostics", fixture.CASES, objective=NAME)
        portable_history.select(author, tool["id"], version=tool["version"])
        transfer, = author.sync()
        self.approve(transfer, transfer["reviewer"], key="portable")
        return author, host

    def test_distinct_current_authors_share_the_same_discovery_and_use_checks(self):
        self.native()
        author, host = self.portable()
        found = {r["name"]: r for r in self.agent.search("diagnostics")}
        self.assertEqual(set(found), {NAME, "Portable diagnostics"})
        with org_store.database(self.team) as db:
            origins={row["name"]:(row["author"],row["origin"]) for row in db.execute("""SELECT t.name,t.author,v.origin
                FROM agent_tools t JOIN agent_tool_versions v ON v.tool=t.id AND v.version=t.shared""")}
            self.assertEqual(origins,{NAME:("auxpow","transfer"),"Portable diagnostics":("protocol","transfer")})
        for title, card in found.items():
            with self.subTest(title=title):
                self.assertEqual(self.agent.retrieve(card), card)
                self.assertNotIn("manifest", card)
                goal = self.agent.goal(title, tool="auto", **source_ref.record(VALUE), shared=True, exact=True)
                self.assertEqual(self.agent.run(goal=goal, steps=3)["text"], "driver")
                tool = self.agent.inspect()["checkpoints"][-2]["receipt"]["tool"]
                self.assertEqual((tool["operation"], tool["digest"]), (card["operation"], card["digest"]))
        host.revoke(author)
        self.assertEqual(self.agent.search("diagnostics"), [found[NAME]])
        with self.assertRaises(Unavailable):
            self.agent.retrieve(found["Portable diagnostics"])

    def test_personal_default_and_read_only_or_pending_versions_never_invoke(self):
        self.native(approve=False)
        self.assertEqual(self.agent.run(goal=self.goal())["state"], "help")
        self.assertFalse(self.agent.search("diagnostics"))
        with org_store.database(self.team) as db:
            with patch("time.time", return_value=NOW + 59):
                item, = org_portable_tools.versions(db, "auxpow")
            with patch("time.time", return_value=NOW + 60):
                self.assertEqual(org_portable_tools.versions(db, "auxpow"), [])
                self.assertEqual(org_portable_tools.versions(db, "auxpow", now=NOW), [item])
        self.approve(item, item["reviewer"])
        with patch.object(self.reader, "methods", side_effect=AssertionError("Not opted in")):
            self.assertEqual(self.agent.run(goal=self.goal(shared=False))["state"], "help")
        self.link(kinds=["read"])
        self.assertTrue(self.agent.search("diagnostics"))
        self.assertEqual(self.agent.run(goal=self.goal())["state"], "help")
        self.assertEqual([r["phase"] for r in self.agent.inspect()["checkpoints"]], ["input"] * 3)

    def test_selection_precedes_truncation_and_excludes_wrong_type(self):
        tool = self.native()
        for i in range(7):
            self.agent.synthesize(f"diagnostics {i}", fixture.CASES, purpose="other tools", objective=NAME)
        proposal = dict(copy_tool(), name=NAME, contract=dict(input="integer", output="integer"),
                        tests=[dict(input=i, output=i) for i in (1, 2)])
        self.assertTrue(self.agent.author(proposal, objective=NAME)["ok"])
        goal = self.goal()
        with self.agent.store() as db:
            row = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
            choices = agent_decisions._methods(db, self.agent.actor, row, VALUE, self.agent)
            self.assertEqual(len(choices), 6)
            self.assertEqual(choices["use:1"]["id"], tool["id"])
            self.assertTrue(all(card["contract"]["input"] == "string" for card in choices.values()))
        self.h.reply("use:1")
        self.assertEqual(self.decision(goal)["tool"]["id"], tool["id"])
        wire = str(self.h.llama.request.call_args)
        self.assertNotIn("revise:1", wire)
        self.assertIn("revise:2", wire)
        self.assertNotIn(VALUE, wire)
        self.reopen()
        self.assertEqual(self.agent.run(goal=goal, steps=2, decide=True)["text"], "driver")
        self.h.llama.request.assert_called_once()

    def test_personal_seventh_match_and_exact_result_survive_local_restore(self):
        named = self.agent.synthesize(NAME, fixture.CASES, objective=NAME)
        for i in range(6):
            self.agent.synthesize(f"diagnostics {i}", fixture.CASES, objective=NAME)
        goal = self.goal(shared=False)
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
        self.native()
        note = self.agent.remember("Private crate[never].")
        with patch.object(self.reader, "methods", side_effect=AssertionError("Personal material")):
            self.assertEqual(self.agent.run(goal=self.goal(args=None, memories=[note]))["state"], "help")
            key = self.agent.goal(NAME, examples=fixture.CASES, shared=True, **source_ref.record(VALUE), exact=True)
            self.assertEqual(self.agent.run(goal=key)["method"]["decision"], "author")
            self.assertEqual(self.agent.run(goal=key, steps=3)["text"], "driver")
        with patch.object(self.reader, "use_shared", wraps=self.reader.use_shared) as invoke:
            goal = self.agent.goal(NAME + " confidential brief", args=VALUE, tool="auto",
                                   shared=True, exact=True, memories=[note])
            self.assertEqual(self.agent.run(goal=goal, steps=3)["state"], "help")
            invoke.assert_not_called()
            self.agent.replan(goal, tool=NAME, shared=True, selection=source_ref.locate(VALUE, VALUE))
            self.assertEqual(self.agent.run(goal=goal, steps=3)["text"], "driver")
            self.assertEqual(invoke.call_args.args[2], VALUE)
            self.assertNotIn("never", str(invoke.call_args))
            self.assertNotIn("confidential", str(invoke.call_args))
            self.assertRegex(invoke.call_args.kwargs["objective_ref"], r"^goal:[a-f0-9]{32}$")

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

    def test_local_tie_and_unavailable_discovery_continue_without_studio(self):
        self.native()
        local = self.agent.synthesize(NAME, fixture.CASES, purpose="Read a crate name", objective=NAME)
        with patch.object(self.reader, "use_shared", side_effect=AssertionError("Equally relevant local tool")):
            first = self.goal()
            self.assertEqual(self.agent.run(goal=first, steps=3)["text"], "driver")
            self.assertEqual(self.agent.inspect()["checkpoints"][1]["value"]["tool"]["id"], local["id"])
        second = self.goal()
        self.team.pool.close()
        self.assertEqual(self.agent.run(goal=second, steps=3)["text"], "driver")
        self.assertTrue(self.team.pool._connections.closed)

    def test_recovery_after_lost_remote_acknowledgment_executes_once(self):
        self.native()
        goal = self.goal()
        actual = self.reader.use_shared
        attempts = []
        def dropped(*args, **kw):
            attempts.append(actual(*args, **kw))
            raise TimeoutError("Synthetic response loss")
        with patch.object(self.reader, "use_shared", side_effect=dropped):
            self.assertEqual(self.agent.run(goal=goal, steps=3)["state"], "held")
        self.reopen()
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Duplicate execution")):
            result = self.agent.run(goal=goal, steps=2)
        self.assertEqual(result["text"], "driver")
        self.assertEqual(result["receipt"]["usage_ref"], attempts[0]["usage_ref"])
        self.assertEqual(self.agent.inspect()["costs"][NAME]["unknown"], 1)
        with org_store.database(self.team) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0], 1)

    def test_expiry_or_renewal_after_planning_require_fresh_selection(self):
        self.native()
        goal = self.goal()
        self.assertEqual(self.agent.run(goal=goal)["next"], "tool")
        self.now += 60
        self.assertEqual(self.agent.run(goal=goal)["state"], "help")
        self.now = NOW + 1
        self.link()
        self.assertEqual(self.agent.run(goal=goal)["state"], "help")
        self.agent.replan(goal, tool="auto", shared=True)
        result = self.agent.run(goal=goal, steps=3)
        self.assertEqual(result["text"], "driver")
        self.assertEqual(result["receipt"]["delivery"], "exact")

    def test_disconnect_during_final_lookup_blocks_dispatch_until_reconnected(self):
        self.native()
        goal = self.goal()
        self.assertEqual(self.agent.run(goal=goal)["next"], "tool")
        methods = self.reader.methods

        def disconnect(binding):
            cards = methods(binding)
            self.agent.disconnect()
            return cards

        with patch.object(self.reader, "methods", side_effect=disconnect), \
                patch.object(self.reader, "use_shared", side_effect=AssertionError("Disconnected tool")):
            self.assertEqual(self.agent.run(goal=goal)["state"], "help")
        self.reopen()
        self.assertEqual(self.agent.run(goal=goal, steps=2)["text"], "driver")

    def test_fleet_resumes_only_personal_work_when_workspace_is_missing(self):
        self.native()
        local = self.agent.synthesize("Personal parser", fixture.CASES, objective=NAME)
        self.assertTrue(local["ok"])
        shared = self.goal()
        private = self.agent.goal("Personal parser", tool="auto", **source_ref.record(VALUE), shared=True, exact=True)
        self.agent.message("coordinator", "Keep this in the outbox.")
        fleet = agent_cloud.Fleet(None, None)
        fleet.slot = lambda name: self.agent.path

        def tick(steps):
            return fleet.tick(["builder"], steps=steps, studios={"builder": self.reader})["builder"]

        self.assertEqual(tick(1), "ready")
        from tests.native_pg_fixture import reopen_workspace
        replacement=reopen_workspace(self,self.team)
        self.team.pool.close()
        self.assertEqual(tick(2), "help")
        self.assertEqual(tick(3), "completed")
        states = {g["id"]: g["state"] for g in self.agent.inspect()["goals"]}
        self.assertEqual(states, {private: "completed", shared: "help"})
        self.assertTrue(self.team.pool._connections.closed)
        self.team=replacement
        self.reader.workspace=replacement
        self.assertEqual(tick(3), "idle")
        self.assertEqual(self.agent.outbox()[0]["state"], "queued")
        self.reopen()
        self.assertEqual(self.agent.run(goal=shared, steps=2)["text"], "driver")
        self.assertEqual(len(self.agent.sync()), 1)
        self.assertFalse(self.agent.sync())

    def test_new_approved_version_still_requires_explicit_reselection(self):
        original = self.native()
        goal = self.goal()
        self.assertEqual(self.agent.run(goal=goal)["next"], "tool")
        revision=self.publish_native(request_id="revision")
        self.assertEqual((revision["id"], revision["version"]), (original["id"],2))
        reviewer=revision["reviewer"]
        with org_store.database(self.team, write=True) as db:
            cases = [dict(case, input="fresh-" + case["input"]) for case in BLIND]
            review = portable_history.evaluate(db, reviewer, revision["id"], 2, cases,
                                          objective=NAME, request_id="second", now=self.now)
            self.assertTrue(review["ok"], review)
            sign_release(db, reviewer, revision["id"], 2, now=self.now, reason="Reviewed again.",registry=org_portable_tools)
        self.reopen()
        with patch.object(self.reader, "use_shared", side_effect=AssertionError("Silent upgrade")):
            self.assertEqual(self.agent.run(goal=goal, steps=2)["state"], "help")
        self.agent.replan(goal, tool="auto", shared=True)
        self.assertEqual(self.agent.run(goal=goal, steps=3)["text"], "driver")
        self.assertEqual(self.agent.inspect()["checkpoints"][-2]["receipt"]["tool"]["version"], 2)

    def test_restore_retains_no_shared_authority_until_explicit_reselection(self):
        self.native()
        goal = self.goal(contacts={"coordinator": "No archive of this question."})
        self.agent.run(goal=goal)
        target = self.h.root / "portable"
        self.agent.export(target)
        self.assertNotIn("No archive", target.read_text())
        self.agent = Agent.restore(self.h.root / "restored", target)
        self.reopen()
        with patch.object(agent_models, "complete", side_effect=AssertionError("Unexpected inference")), \
                patch.object(self.reader, "use_shared", side_effect=AssertionError("Transfer conferred authority")):
            self.assertEqual(self.agent.run(goal=goal, steps=3)["state"], "help")
        self.agent.replan(goal, tool="auto", shared=True)
        self.assertEqual(self.agent.run(goal=goal, steps=3)["receipt"]["delivery"], "exact")

    def test_review_withdrawn_before_use_or_exact_delivery(self):
        method = self.native()
        waiting = self.goal()
        observed = self.goal()
        self.agent.run(goal=waiting)
        self.agent.run(goal=observed, steps=2)
        with org_store.database(self.team, write=True) as db:
            org_portable_tools.withdraw(db, "auxpow", method["id"], 1, now=NOW, reason="New evidence.")
        self.reopen()
        for key in (waiting, observed):
            self.assertEqual(self.agent.run(goal=key, steps=3)["state"], "help")
        self.assertFalse(any(g["result"] for g in self.agent.inspect()["goals"]))

    def test_approval_rechecked_at_exact_commit_and_later_summary(self):
        self.native()
        exact = self.goal()
        summary = self.goal(exact=False)
        for goal in (exact, summary):
            self.agent.run(goal=goal, steps=2)
        finish = agent_local.Personal.finish
        def revoke(driver, *args):
            self.reader.revoke(self.agent)
            return finish(driver, *args)
        with patch.object(agent_local.Personal, "finish", revoke), \
                patch.object(agent_models, "complete", side_effect=AssertionError("Unexpected inference")):
            for goal in (exact, summary):
                self.assertEqual(self.agent.run(goal=goal)["state"], "help")
        self.assertFalse(any(g["result"] for g in self.agent.inspect()["goals"]))

    def test_tool_failure_is_visible_and_never_triggers_local_substitution(self):
        self.native()
        self.agent.synthesize("diagnostics", fixture.CASES, objective=NAME)
        with patch.object(agent_wasm, "run", wraps=agent_wasm.run) as invoke:
            held = self.agent.run(goal=self.goal(args="missing"), steps=3)
            self.assertEqual(held["state"], "help")
            invoke.assert_not_called()
            value = "crate[" + "x" * (agent_wasm.LIMITS["output_bytes"] + 1) + "] @3"
            failed = self.agent.run(goal=self.goal(**source_ref.record(value)), steps=3)
        self.assertEqual(failed["state"], "failed")
        self.assertTrue(failed["tool_receipt"]["tool"]["shared"])
        self.assertIn("coordinator", failed["contacts"])
        invoke.assert_called_once()
        self.assertEqual(self.agent.inspect()["costs"][NAME]["failed"], 1)
