"""Portable local receipt projections preserve the exact original package."""
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_inference as inference, agent_models, agent_outcomes, agent_store
from studio.agent import Agent


class ExportProjection(TestCase):
    @staticmethod
    def reference(db, actor):
        tables = inference._PORTABLE + (agent_outcomes.TABLES if agent_outcomes.installed(db) else ())
        if agent_outcomes.has_awards(db):
            tables += (agent_outcomes.AWARDS,)
        return {table: [{k: row[k] for k in row.keys() if k != "id"} for row in db.execute(
            f"SELECT * FROM {table} WHERE actor=? ORDER BY rowid", (actor,))] for table in tables}

    def _portable(self, postgres=False, *, legacy=False):
        root = Path(self.enterContext(TemporaryDirectory()))
        path = root / "worker"
        if postgres:
            from studio.agent_postgres import Postgres
            from tests.pg_fixture import pg_pool
            pool = self.enterContext(pg_pool())
            path = Postgres(pool, "worker", os.urandom(32))
        agent = Agent.create(path, "Synthetic portable worker")
        for transport in ("HTTPConnection", "HTTPSConnection"):
            self.enterContext(patch.object(agent_models, transport, side_effect=AssertionError("Offline only")))
        agent.prefer("local:extractive", objective="Check the package.")
        goal = agent.goal("Check the package.", text="Build Café completed.", local_only=True)
        agent.evaluate(goal, reviewer="synthetic-reviewer", check_id="check:one", expected="Build Café completed.")
        result = agent.run(goal=goal, route="local:extractive", steps=3)
        self.assertEqual(result["state"], "completed")
        if not legacy:
            with agent_store.database(path, detached=True) as db:
                for i in range(64):
                    receipt = inference.infer(db, agent.actor, f"Which build passed?\nBuild Café-{i} passed.",
                        objective=f"archive:{i//8}", request_id=f"archive:{i}", now=1_800_000_000+i*3600,
                        route="local:extractive", allow_external=False, context="private")
                    self.assertEqual(receipt["state"], "completed")
        else:
            # Optional additive columns did not exist in a portable older
            # store. A read must project precisely the columns it has.
            with agent.store(write=True) as db:
                db.execute("ALTER TABLE agent_model_runs DROP COLUMN plan_digest")
                db.execute("ALTER TABLE agent_model_runs DROP COLUMN dispatches")
        with agent.store() as db:
            db.execute("PRAGMA query_only=ON")
            expected = self.reference(db, agent.actor)
            self.assertTrue(expected["agent_model_checks"])
            self.assertTrue(expected["agent_model_steps"])
            self.assertNotIn("id", expected["agent_model_preferences"][0])
            if legacy:
                self.assertNotIn("dispatches", expected["agent_model_runs"][0])
                self.assertNotIn("plan_digest", expected["agent_model_runs"][0])
            named, keys, positional = [], [], []

            class Metered:
                def __init__(self, row):
                    self.row = row

                def __getitem__(self, key):
                    if isinstance(key, str):
                        named.append(key)
                    return self.row[key]

                def __iter__(self):
                    positional.append(1)
                    return iter(self.row)

                def keys(self):
                    keys.append(1)
                    return self.row.keys()

            def factory(cursor, values):
                row = sqlite3.Row(cursor, values)
                return Metered(row) if {"actor", "request_id", "usage_ref"} <= set(row.keys()) else row

            previous = db.row_factory
            db.row_factory = factory
            try:
                current = inference.export_state(db, agent.actor)
            finally:
                db.row_factory = previous
            self.assertEqual(json.dumps(current, ensure_ascii=False), json.dumps(expected, ensure_ascii=False))
            self.assertEqual(len(named), 0)
            self.assertEqual(len(keys), 0)
            self.assertEqual(len(positional), len(expected["agent_model_runs"]))
        before = root / "reference.json"
        after = root / "current.json"
        with patch.object(inference, "export_state", self.reference):
            reference = agent.export(before)
        current = agent.export(after)
        self.assertEqual(reference["sha256"], current["sha256"])
        self.assertEqual(before.read_bytes(), after.read_bytes())
        target = Postgres(pool, "restored", os.urandom(32)) if postgres else root / "restored"
        restored = Agent.restore(target, after)
        if legacy:
            expected["agent_model_runs"] = [dict(row, plan_digest=None, dispatches=1)
                                            for row in expected["agent_model_runs"]]
        with restored.store() as db:
            self.assertEqual(inference.export_state(db, restored.actor), expected)
        with patch.object(agent_models, "complete", side_effect=AssertionError("No repeated local inference")):
            self.assertEqual(restored.run(goal=goal), result)

    def test_portable_history(self):
        self._portable()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable PostgreSQL")
    def test_portable_history_postgres(self):
        self._portable(postgres=True)

    def test_legacy_portable_history(self):
        self._portable(legacy=True)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable PostgreSQL")
    def test_legacy_portable_history_postgres(self):
        self._portable(postgres=True, legacy=True)
