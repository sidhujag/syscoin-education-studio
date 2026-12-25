"""Direct personal fleet calls isolate one slot's local SQLite write failure."""
from contextlib import contextmanager, nullcontext, redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
import sqlite3
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_cloud, agent_local, agent_models, agent_worker
from studio.agent import Agent
from tests.test_agent_cli_person import PersonChecks


class Local(TestCase):
    postgres = False

    def setUp(self):
        PersonChecks.setUp(self)
        if self.fleet is None:
            self.fleet = agent_cloud.Fleet(None, None)
            self.fleet.slot = lambda name: self.root / name
            for target in ("socket.socket.connect", "socket.getaddrinfo"):
                self.enterContext(patch(target, side_effect=AssertionError("Offline only")))
        for target in ("HTTPConnection", "HTTPSConnection"):
            guard = self.enterContext(patch.object(agent_models, target, side_effect=AssertionError("Local only")))
            self.addCleanup(guard.assert_not_called)
        self.agents = {name: Agent.create(self.fleet.slot(name), name.capitalize())
                       for name in ("first", "hold", "paused", "last")}

    def goal(self, name, label):
        return self.agents[name].goal("Which item finished?", text=f"{label} finished.", local_only=True)

    def states(self, name):
        return [g["state"] for g in Agent(self.fleet.slot(name)).inspect()["goals"]]

    def check_receipts(self, name, count):
        agent = Agent(self.fleet.slot(name))
        with agent.store() as db:
            rows = list(db.execute("SELECT route,state,dispatches,cost FROM agent_model_runs ORDER BY rowid"))
        self.assertEqual(len(rows), count)
        self.assertTrue(all(tuple(row) == ("local:extractive", "completed", 1, 0) for row in rows))

    def run_batch(self, names):
        if self.postgres:
            return list(self.fleet.tick(names, steps=1).values())
        out, err = StringIO(), StringIO()
        with patch.object(agent_cloud, "deployment", return_value=nullcontext(self.fleet)), \
                redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(agent_worker.main(["--steps", "1", *names]), 1)
        self.assertEqual(err.getvalue(), "")
        return json.loads(out.getvalue())["states"]

    def storage_failure(self, *, full):
        first = self.agents["first"]
        text = "First item finished." + (" tile" * 800 if full else "")
        first.goal("Which item finished?", text=text, local_only=True)
        self.goal("last", "Last")
        save = agent_local.Personal._save
        errors = []

        def limited(driver, *args, **kwargs):
            if driver.agent.actor != first.actor:
                return save(driver, *args, **kwargs)
            original = driver.agent.store

            @contextmanager
            def constrained(write=False):
                with original(write=write) as db:
                    if write:
                        if full:
                            count = db.execute("PRAGMA page_count").fetchone()[0]
                            db.execute(f"PRAGMA max_page_count={count}")
                        else:
                            db.execute("PRAGMA query_only=ON")
                    try:
                        yield db
                    except sqlite3.OperationalError as error:
                        errors.append(str(error))
                        raise

            # A real local answer receipt has already committed. Only its next
            # checkpoint writer is temporarily unable to write/grow SQLite.
            with patch.object(driver.agent, "store", side_effect=constrained):
                return save(driver, *args, **kwargs)

        with patch.object(agent_local.Personal, "_save", limited):
            try:
                result = self.fleet.tick(["first", "last"], steps=1)
            except sqlite3.OperationalError as error:
                self.fail(f"Slot error escaped before sibling: {error}; {self.states('first')}, {self.states('last')}")
        self.assertEqual(errors, ["database or disk is full" if full else "attempt to write a readonly database"])
        self.assertEqual(result, {"first": "check slot", "last": "completed"})
        self.assertEqual(self.states("first"), ["ready"])
        self.assertEqual(self.states("last"), ["completed"])
        self.check_receipts("first", 1)
        self.check_receipts("last", 1)
        with patch.object(agent_models, "complete", side_effect=AssertionError("No duplicate local answer")):
            self.assertEqual(self.fleet.tick(["first", "last"], steps=1), {"first": "completed", "last": "idle"})
        self.assertEqual(self.states("first"), ["completed"])
        self.check_receipts("first", 1)
        self.check_receipts("last", 1)

    def test_direct_fleet_readonly_checkpoint_failure_isolated(self):
        self.storage_failure(full=False)

    def test_direct_fleet_page_limit_failure_isolated(self):
        self.storage_failure(full=True)

    def test_missing_paused_help_and_duplicate_do_not_starve_other_slots(self):
        self.goal("first", "First")
        self.goal("first", "Second")
        need = self.agents["hold"].goal("Which item finished?", local_only=True)
        self.goal("hold", "Later supplied item")
        self.goal("paused", "Paused item")
        self.agents["paused"].pause()
        self.goal("last", "Last")
        order = ["first", "missing", "hold", "paused", "first", "last"]
        self.assertEqual(self.run_batch(order), ["completed", "check slot", "help", "paused", "completed"])
        self.assertEqual(self.states("first"), ["completed", "ready"])
        self.assertEqual(self.states("hold"), ["help", "ready"])
        self.assertEqual(self.states("paused"), ["ready"])
        self.assertEqual(self.states("last"), ["completed"])
        for name, count in (("first", 1), ("hold", 0), ("paused", 0), ("last", 1)):
            self.check_receipts(name, count)
        self.agents["paused"].resume()
        self.assertEqual(self.run_batch(order), ["completed", "check slot", "completed", "completed", "idle"])
        self.assertEqual(self.states("first"), ["completed", "completed"])
        self.assertEqual(self.states("hold"), ["help", "completed"])
        self.assertEqual(self.states("paused"), ["completed"])
        self.assertEqual(self.states("last"), ["completed"])
        self.agents["hold"].provide(need, "Recovered item finished.")
        self.assertEqual(self.run_batch(order), ["idle", "check slot", "completed", "idle", "idle"])
        for name, count in (("first", 2), ("hold", 2), ("paused", 1), ("last", 1)):
            self.check_receipts(name, count)
        if self.postgres:
            with self.assertRaises(FileNotFoundError):
                Agent(self.fleet.slot("missing"))
        else:
            self.assertFalse(self.fleet.slot("missing").exists())


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable loopback PostgreSQL")
class Postgres(Local):
    postgres = True
