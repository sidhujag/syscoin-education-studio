"""Personal inspection should not reread ready plans for a discarded display branch."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_local, agent_models, agent_store
from studio.agent import Agent
from tests.test_agent_session_skills import echo


class ReadyInspection(TestCase):
    def _ready(self, postgres=False):
        root = Path(self.enterContext(TemporaryDirectory()))
        if postgres:
            from studio.agent_postgres import Postgres
            from tests.pg_fixture import pg_pool
            path = Postgres(self.enterContext(pg_pool()), "worker", os.urandom(32))
        else:
            path = root / "worker"
        a = Agent.create(path, "Local plan worker")
        for transport in ("HTTPConnection", "HTTPSConnection"):
            self.enterContext(patch.object(agent_models, transport, side_effect=AssertionError("Offline only.")))
        tool = a.author(echo(name="Label check", sample="sample"), objective="Check the label")
        self.assertTrue(tool["ok"], tool)

        ready = []
        for _ in range(32):
            goal = a.goal("Check the label", tool=tool["id"], args="sample", local_only=True)
            self.assertEqual(Agent(path).run(goal=goal, steps=1)["state"], "ready")
            ready.append(goal)
        fresh = a.goal("Check another label", text="The label is present.", local_only=True)
        completed = a.goal("Check another label", text="The label is present.", local_only=True)
        self.assertEqual(a.run(goal=completed, route="local:extractive")["state"], "completed")
        held = a.goal("Choose a label", tool="missing local method", args="sample", local_only=True)
        self.assertEqual(a.run(goal=held, steps=1)["state"], "help")
        replanned = a.goal("Choose a label", tool="missing local method", args="sample", local_only=True)
        self.assertEqual(a.run(goal=replanned, steps=1)["state"], "help")
        a.replan(replanned, tool=tool["id"])

        expected = Agent(path).inspect()
        by_id = {row["id"]: row for row in expected["goals"]}
        with a.store() as db:
            for goal in ready+[replanned, fresh]:
                row = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
                self.assertEqual(by_id[goal]["state"], "ready")
                self.assertEqual(by_id[goal]["request_id"], agent_local._step(a.identity, row).key)
            self.assertEqual(by_id[held]["state"], "help")
            self.assertNotIn("request_id", by_id[completed])

        # The same current checkpoint and retry projection still appears.
        # Only the not-ready branch needs the additional initial-plan check.
        with patch.object(agent_local, "initial_plan", wraps=agent_local.initial_plan) as initial:
            actual = Agent(path).inspect()
        self.assertEqual(agent_store.encode(actual), agent_store.encode(expected))
        self.assertEqual(initial.call_count, 1)
        self.assertEqual([call.args[1]["id"] for call in initial.call_args_list], [held])

    def test_ready_previous_steps_use_existing_display_request(self):
        self._ready()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable PostgreSQL")
    def test_ready_previous_steps_use_existing_display_request_postgres(self):
        self._ready(postgres=True)
