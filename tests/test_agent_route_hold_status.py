"""A stale selection reports the newer ordinary routing hold, including CLI status."""
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_cli, agent_cloud, agent_local, agent_models, agent_worker
from studio.agent import Agent


class RouteHold(TestCase):
    postgres = False

    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        if self.postgres:
            from tests.pg_fixture import pg_pool
            from studio.agent_postgres import Postgres
            from studio.pg_store import Pool
            pool = self.enterContext(pg_pool())
            with pool.connection() as db:
                schema = db.execute("SELECT current_schema()").fetchone()[0]
            seed = os.urandom(32)
            self.fleet = agent_cloud.Fleet(pool, seed)
            def cold():
                other = Pool(pool.fixture_dsn, schema=schema)
                self.addCleanup(other.close)
                return Agent(Postgres(other, "worker", seed))
            self.cold = cold
            self.backend = ["--cloud", "worker"]
        else:
            self.fleet = agent_cloud.Fleet(None, None)
            self.fleet.slot = lambda name: home / name
            self.cold = lambda: Agent(self.fleet.slot("worker"))
            self.backend = ["--db", str(self.fleet.slot("worker"))]
        self.agent = Agent.create(self.fleet.slot("worker"), "Builder")
        self.agent.prefer("local:extractive")
        self.enterContext(patch.object(agent_cloud, "deployment", side_effect=lambda: nullcontext(self.fleet)))
        for transport in ("HTTPConnection", "HTTPSConnection"):
            self.enterContext(patch.object(agent_models, transport, side_effect=AssertionError("Offline only.")))

    def row(self, goal):
        with self.agent.store() as db:
            return tuple(db.execute("SELECT state,reason,lease,deadline FROM goals WHERE id=?", (goal,)).fetchone())

    def exercise(self, worker):
        goal = self.agent.goal("Which step failed?", text="Compile passed. Linking failed.")
        ordinary = agent_local.run
        later, stale = [], []
        def overlap(*args, **kwargs):
            self.assertEqual(self.row(goal)[2:], (kwargs["preclaim"], 0))
            self.assertTrue(kwargs["preclaim"])
            self.assertEqual(self.row(goal)[0], "routing")
            # An ordinary separate cold poll marks this unspent route held.
            later.append(self.cold().run(decide=True))
            self.assertEqual(later[-1]["state"], "held")
            before = self.row(goal)
            result = ordinary(*args, **kwargs)
            self.assertEqual(self.row(goal), before)
            stale.append(result)
            return result

        out, err = StringIO(), StringIO()
        with patch.object(agent_local, "run", side_effect=overlap), \
                patch.object(agent_models, "complete", wraps=agent_models.complete) as model, \
                redirect_stdout(out), redirect_stderr(err):
            code = (agent_worker.main(["worker", "--decide"]) if worker else
                    agent_cli.main(Agent, [*self.backend, "run", "--decide"]))
            model.assert_not_called()
        self.assertEqual(code, 1)
        self.assertEqual(stale, later)
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(json.loads(out.getvalue()), {"states": ["held"]} if worker else later[-1])
        self.assertEqual(self.row(goal), ("route_check", later[-1]["reason"], "", 0))
        self.assertEqual(self.cold().inspect()["goals"][0]["state"], "held")
        with self.agent.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs").fetchone())
        self.assertEqual(self.cold().run(decide=True)["state"], "idle")
        with patch.object(agent_models, "complete", wraps=agent_models.complete) as model:
            result = self.cold().run(goal=goal, route="local:extractive")
            self.assertEqual((result["state"], result["text"]), ("completed", "Linking failed."))
            self.assertEqual(self.cold().run(goal=goal), result)
            model.assert_called_once()

    def test_personal_cli_reports_newer_route_hold(self):
        self.exercise(worker=False)

    def test_worker_reports_newer_route_hold(self):
        self.exercise(worker=True)


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
class PostgresRouteHold(RouteHold):
    postgres = True
