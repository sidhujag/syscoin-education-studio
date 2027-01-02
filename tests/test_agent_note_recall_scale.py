"""Bounded ordinary local recall keeps exactly the original note order and fields."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tests.agent_fixture import operator_directory
from studio import agent_store
from studio.agent import Agent
from studio.client_terms import _terms


class NoteRecallScale(TestCase):
    @staticmethod
    def reference(agent, query):
        terms = set(_terms(agent_store.text(query, 2000)))
        with agent.store() as db:
            profile = agent_store.preference_profile(db.execute("SELECT preferences FROM person").fetchone()[0])
            matches = []
            for row in db.execute("SELECT * FROM memories ORDER BY rowid DESC"):
                score = len(terms.intersection(_terms(row["text"])))
                if score:
                    # Preserve every original public field; private ordering is not output.
                    matches.append((score, {k:row[k] for k in row.keys() if k!="position"}))
            matches.sort(key=lambda pair: -pair[0])
            return [item for _, item in matches[:profile.get("recall", 6)]]

    def _exercise(self, hosted=False):
        root = Path(self.enterContext(TemporaryDirectory()))
        path = root / "worker"
        if hosted:
            from studio.agent_store import Slot
            path = Slot(operator_directory(self), "worker", os.urandom(32))
        agent = Agent.create(path, "Synthetic passive recall")
        for i in range(64):
            label = ("Ceramic tile release" if i % 3 == 0 else
                     "Ceramic tile" if i % 3 == 1 else "Ceramic")
            suffix = "Café" if i % 2 else "Cafe\u0301"
            agent.remember(f"{label} fictional sample {i}. {suffix}")
        real = agent.store
        for preference in (None, 3, 6, 3.0, 6.0):
            if preference is not None:
                agent.preferences(recall=preference, voice="calm")
            with real() as db:
                raw = db.execute("SELECT preferences FROM person").fetchone()[0]
            for query in ("ceramic", "ceramic tile release", "Café", "missing-word"):
                with self.subTest(preference=preference, query=query):
                    expected = self.reference(agent, query)
                    conversions = []

                    class Metered:
                        def __init__(self, row):
                            self.row = row

                        def __getitem__(self, key):
                            return self.row[key]

                        def __iter__(self):
                            return iter(self.row)

                        def keys(self):
                            conversions.append(1)
                            return self.row.keys()

                    def factory(cursor, values):
                        row = sqlite3.Row(cursor, values)
                        return Metered(row) if {"id", "text", "provenance", "created"} <= set(row.keys()) else row

                    @contextmanager
                    def measured(*args, **kwargs):
                        self.assertFalse(kwargs.get("write"))
                        with real(*args, **kwargs) as db:
                            previous = db.row_factory
                            db.row_factory = factory
                            try:
                                yield db
                            finally:
                                db.row_factory = previous

                    with patch.object(agent, "store", measured):
                        result = agent.recall(query)
                    self.assertEqual(json.dumps(result, ensure_ascii=False),
                                     json.dumps(expected, ensure_ascii=False))
                    self.assertEqual(len(conversions), len(expected))
            with real() as db:
                self.assertEqual(db.execute("SELECT preferences FROM person").fetchone()[0], raw)

        # Invalid saved sizes cannot request an unbounded recall.
        for value in (0, -1, True, 2, 3.1, "3", None):
            with self.subTest(invalid=value):
                with real(write=True) as db:
                    raw = agent_store.encode(dict(recall=value))
                    db.execute("UPDATE person SET preferences=?", (raw,))
                with self.assertRaisesRegex(ValueError, r"Set recall \(3 or 6\)"):
                    agent.recall("ceramic")
                with real() as db:
                    self.assertEqual(db.execute("SELECT preferences FROM person").fetchone()[0], raw)

    def test_bounded_note_projection(self):
        self._exercise()

    def test_bounded_note_projection_hosted(self):
        self._exercise(hosted=True)
