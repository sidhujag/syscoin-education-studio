"""Recover a checked observation, never an expired grant or a second assignment."""
from importlib.util import find_spec
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_local, agent_models, agent_tools, org_store, org_portable_tools
from studio.agent import Agent
from studio.client_connector import WorkspaceOffline
from tests import test_agent_cooperation as cooperation, test_agent_discovery as discovery
from tests import test_agent_reply_recovery as replies


@skipUnless(find_spec("wasmtime"), "Install the optional local tool runtime.")
class Recovery(TestCase):
    def setup_fixture(self, kind):
        fixture = kind()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        return fixture

    def test_owner_can_cancel_an_offline_local_wake_at_every_checkpoint(self):
        for steps, phase in enumerate(("plan", "tool", "summarize")):
            with self.subTest(phase=phase):
                f = self.setup_fixture(replies.Recovery)
                goal, question = f.ask(shared=False)
                f.answer(question)
                f.agent.synthesize(discovery.NAME, discovery.fixture.CASES, objective=discovery.NAME)
                f.agent.sync()
                if steps:
                    self.assertEqual(f.reopen().run(steps=steps)["state"], "ready")
                self.assertEqual(f.record(goal)["phase"], phase)
                self.assertEqual(Agent(f.agent.path).run()["state"], "held")
                local = Agent(f.agent.path)
                self.assertEqual(local.reply_policy(goal, recover=False)["reply_policy"], "manual")
                self.assertRaises(ValueError, local.reply_policy, goal, recover=True)
                f.reopen().sync()
                self.assertEqual(f.reopen().run()["state"], "idle")
                local.replan(goal, tool="auto")
                self.assertTrue(f.record(goal)["local_only"])
                self.assertEqual(local.run(goal=goal, steps=3)["text"], "driver")
                self.assertEqual(len(local.outbox()), 1)
                f.t.h.llama.request.assert_called_once()

    def test_a_committed_local_receipt_needs_recovery_before_replanning(self):
        f = self.setup_fixture(replies.Recovery)
        goal, question = f.ask(shared=False)
        f.answer(question)
        f.agent.synthesize(discovery.NAME, discovery.fixture.CASES, objective=discovery.NAME)
        f.agent.sync()
        f.reopen().run()
        save = agent_local.Personal._save
        def disconnected(driver, *args):
            with patch.object(f.t.reader, "check_reply", side_effect=WorkspaceOffline("offline")):
                return save(driver, *args)
        with patch.object(agent_local.Personal, "_save", disconnected):
            self.assertEqual(f.reopen().run(goal=goal)["state"], "held")
        self.assertRaises(ValueError, Agent(f.agent.path).reply_policy, goal, recover=False)
        with patch.object(agent_tools.wasm, "run", side_effect=AssertionError("Repeated execution")):
            self.assertEqual(f.reopen().run(goal=goal, steps=2)["text"], "driver")

    def test_offline_poll_cannot_erase_an_unconfirmed_studio_write(self):
        f = self.setup_fixture(replies.Recovery)
        goal, _ = f.available()
        original = f.t.reader.use_shared
        def lost(*args, **kwargs):
            original(*args, **kwargs)
            raise TimeoutError
        with patch.object(f.t.reader, "use_shared", side_effect=lost):
            self.assertEqual(f.reopen().run(steps=2)["state"], "held")
        local = Agent(f.agent.path)
        self.assertEqual(local.run(goal=goal)["state"], "held")
        self.assertRaises(ValueError, local.reply_policy, goal, recover=False)
        self.assertRaises(ValueError, local.replan, goal, tool="auto")
        self.assertEqual(f.reopen().run(goal=goal, steps=2)["text"], "driver")
        with org_store.database(f.t.team) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0], 1)

    def test_outage_at_commit_keeps_the_summary_receipt(self):
        f = self.setup_fixture(discovery.Methods)
        f.native()
        goal = f.goal(exact=False)
        self.assertEqual(f.agent.run(goal=goal, steps=2)["state"], "ready")
        finish = agent_local.Personal.finish
        def lose_catalog(driver, *args):
            with patch.object(f.reader, "methods", side_effect=WorkspaceOffline("offline")):
                return finish(driver, *args)
        with patch.object(agent_local.Personal, "finish", lose_catalog):
            self.assertEqual(f.agent.run(goal=goal)["state"], "held")
        with f.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0], 2)
        f.reopen()
        with patch.object(agent_models, "complete", side_effect=AssertionError("Repeated model")), \
                patch.object(f.reader, "use_shared", side_effect=AssertionError("Repeated tool")):
            self.assertEqual(f.agent.run(goal=goal)["text"], "driver")

    def test_offline_summary_does_not_discard_an_explicit_route(self):
        f = self.setup_fixture(discovery.Methods)
        f.native()
        goal = f.goal(exact=False)
        f.agent.run(goal=goal, steps=2)
        with patch.object(f.reader, "methods", side_effect=sqlite3.OperationalError("busy")):
            self.assertEqual(f.agent.run(goal=goal, route="local:extractive")["state"], "held")
        f.reopen()
        self.assertEqual(f.agent.run(goal=goal)["state"], "held")
        self.assertEqual(f.agent.run(goal=goal, route="local:extractive")["text"], "driver")

    def test_after_outage_withdrawal_or_new_grant_does_not_validate_the_old_pin(self):
        for change in ("withdraw", "renew"):
            with self.subTest(change=change):
                f = self.setup_fixture(discovery.Methods)
                tool = f.native()
                goal = f.goal()
                f.agent.run(goal=goal, steps=2)
                with patch.object(f.reader, "methods", side_effect=TimeoutError):
                    self.assertEqual(f.agent.run(goal=goal)["state"], "held")
                if change == "renew":
                    f.link()
                else:
                    with org_store.database(f.team, write=True) as db:
                        org_portable_tools.withdraw(db, "auxpow", tool["id"], tool["version"], now=f.now, reason="Review")
                f.reopen()
                self.assertEqual(f.agent.run(goal=goal)["state"], "help")
                self.assertFalse(f.agent.inspect()["goals"][0]["result"])

    def test_reserved_delivery_waits_on_the_same_observation_without_penalty(self):
        from tests import seeded_roster
        home = Path(self.enterContext(TemporaryDirectory()))
        workspace=seeded_roster.init(self)
        def reopen(create=False):
            return cooperation.charter(home, workspace=workspace, create=create, limit=2, include_update=False)
        trial = reopen(create=True)
        for _ in range(12):
            job = trial.board.inspect()["active"]
            worker = trial.people["protocol"].agent
            if (job and job["method"].startswith("apply:") and job.get("goal") and any(
                    r["id"] == job["goal"] and r["phase"] == "summarize" for r in worker.inspect()["goals"])):
                break
            event = trial.tick()
            if event["state"] == "review":
                cooperation.sign(trial, event)
        else:
            self.fail("Missing shared checkpoint")
        before = worker.inspect()["checkpoints"]
        for error in (WorkspaceOffline("offline"), TimeoutError()):
            with patch.object(worker._studio, "methods", side_effect=error):
                self.assertEqual(trial.tick()["state"], "ready")
            trial = reopen()
            worker = trial.people["protocol"].agent
            self.assertEqual(trial.board.inspect()["active"], job)
            self.assertEqual(worker.inspect()["checkpoints"], before)
            self.assertEqual(Agent(worker.path).run()["state"], "idle")
        with patch.object(agent_models, "complete", side_effect=AssertionError("Repeated model")), \
                patch.object(worker._studio, "use_shared", side_effect=AssertionError("Repeated tool")):
            self.assertEqual(trial.tick()["state"], "verified")
        self.assertEqual(reopen().tick()["state"], "completed")
        self.assertEqual([j["state"] for j in trial.board.inspect()["jobs"]], ["inconclusive", "verified", "verified"])
