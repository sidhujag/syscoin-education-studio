"""Portable local receipt projections preserve the exact original package."""
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tests.agent_fixture import operator_directory
from studio import agent_inference as inference, agent_models, agent_outcomes, agent_store
from studio.agent import Agent


class ExportProjection(TestCase):
    @staticmethod
    def reference(db, actor):
        tables = inference._PORTABLE + (agent_outcomes.TABLES if agent_outcomes.installed(db) else ())
        if agent_outcomes.has_awards(db):
            tables += (agent_outcomes.AWARDS,)
        # Private local observation ordering is not part of the portable receipt.
        return {table: [{k: row[k] for k in row.keys() if k != "id"
                        and (table!="agent_model_runs" or k!="position")} for row in db.execute(
            f"SELECT * FROM {table} WHERE actor=? ORDER BY rowid", (actor,))] for table in tables}

    def _portable(self, hosted=False, *, minimal=False):
        root = Path(self.enterContext(TemporaryDirectory()))
        path = root / "worker"
        if hosted:
            from studio.agent_store import Slot
            directory = operator_directory(self)
            path = Slot(directory, "worker", os.urandom(32))
        agent = Agent.create(path, "Synthetic portable worker")
        for transport in ("HTTPConnection", "HTTPSConnection"):
            self.enterContext(patch.object(agent_models, transport, side_effect=AssertionError("Offline only")))
        agent.prefer("local:extractive", objective="Check the package.")
        goal = agent.goal("Check the package.", text="Build Café completed.", local_only=True)
        agent.evaluate(goal, reviewer="synthetic-reviewer", check_id="check:one", expected="Build Café completed.")
        result = agent.run(goal=goal, route="local:extractive", steps=3)
        self.assertEqual(result["state"], "completed")
        if not minimal:
            with agent_store.database(path, detached=True) as db:
                for i in range(64):
                    receipt = inference.infer(db, agent.actor, f"Which build passed?\nBuild Café-{i} passed.",
                        objective=f"archive:{i//8}", request_id=f"archive:{i}", now=1_800_000_000+i*3600,
                        route="local:extractive", allow_external=False, context="private")
                    self.assertEqual(receipt["state"], "completed")
        with agent.store() as db:
            db.execute("PRAGMA query_only=ON")
            expected = self.reference(db, agent.actor)
            self.assertTrue(expected["agent_model_checks"])
            self.assertTrue(expected["agent_model_steps"])
            self.assertNotIn("id", expected["agent_model_preferences"][0])
            self.assertTrue({"dispatches","plan_digest","peer_reply"} <= expected["agent_model_runs"][0].keys())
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
        target = Slot(directory, "restored", os.urandom(32)) if hosted else root / "restored"
        restored = Agent.restore(target, after)
        # A partial account record must not silently turn two dispatches
        # into one or invent a peer allowance on import.
        if minimal:
            for missing in ("dispatches","peer_reply","plan_digest"):
                with self.subTest(missing=missing):
                    incomplete=json.loads(json.dumps(expected))
                    del incomplete["agent_model_runs"][0][missing]
                    fresh=Agent.create(Slot(directory, missing, os.urandom(32)) if hosted else root/missing, "Receiver")
                    with self.assertRaisesRegex(ValueError,"Invalid model history"):
                        with fresh.store(write=True) as db:
                            inference.restore_state(db, agent.actor, incomplete)
                    with fresh.store() as db:
                        self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0], 0)
        with restored.store() as db:
            self.assertEqual(inference.export_state(db, restored.actor), expected)
        with patch.object(agent_models, "complete", side_effect=AssertionError("No repeated local inference")):
            self.assertEqual(restored.run(goal=goal), result)

    def test_portable_history(self):
        self._portable()

    def test_portable_history_hosted(self):
        self._portable(hosted=True)

    def test_minimal_portable_history(self):
        self._portable(minimal=True)

    def test_minimal_portable_history_hosted(self):
        self._portable(hosted=True, minimal=True)
