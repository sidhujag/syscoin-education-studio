"""Recover a checked observation, never an expired grant or a second assignment."""
from importlib.util import find_spec
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_local, agent_tools
from studio.agent import Agent
from studio.client_connector import WorkspaceOffline
from tests import test_agent_discovery as discovery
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
                goal, question = f.ask()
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
        goal, question = f.ask()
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
