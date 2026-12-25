"""Offline BM25 scores keep identical evidence without repeated corpus weights."""
from collections import Counter
import math
import os
from pathlib import Path
import random
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_local, agent_models
from studio.agent import Agent


class BM25Weights(TestCase):
    def test_same_arithmetic_and_stable_order(self):
        rng = random.Random(55)
        words = ["Café", "Cafe\u0301", "Cafe", "Atlas", "delta", "orchard", "label", "例", "e\u0301", "🚀", "A.7"]
        for _ in range(120):
            query = " ".join(rng.choices(words, k=rng.randrange(1, 10)))
            lines = [" ".join(rng.choices(words, k=rng.randrange(1, 14))) for _ in range(rng.randrange(1, 20))]
            vectors = [Counter(agent_models._words(line)) for line in lines]
            df = Counter(word for vector in vectors for word in vector)
            n = len(vectors)
            mean = max(1, sum(map(Counter.total, vectors))/n)
            question = Counter(agent_models._words(query))
            # Original per-passage formula, using the same term order and
            # operations rather than an algebraically reformulated score.
            scores = []
            for v in vectors:
                length = 1.2 * (0.25 + 0.75 * v.total()/mean)
                scores.append(sum(math.log1p((n - df[w] + 0.5)/(df[w] + 0.5)) * 2.2*v[w]/(v[w]+length)
                                  for w in v.keys() & question.keys()))
            ranked = sorted(range(n), key=scores.__getitem__, reverse=True)
            keep = [i for i in ranked if scores[i]] or ranked
            prompt = "\n".join([query, *lines])
            for effort, breadth in (("low", 1), ("medium", 2), ("high", 4)):
                selected = "\n".join(lines[i] for i in sorted(keep[:breadth]))
                self.assertEqual(agent_models.complete("bm25:passages", prompt, effort=effort),
                    (selected, (len(agent_models._words(prompt)), len(agent_models._words(selected)))))

    def _dense(self, postgres=False):
        root = Path(self.enterContext(TemporaryDirectory()))
        if postgres:
            from studio.agent_postgres import Postgres
            from tests.pg_fixture import pg_pool
            path = Postgres(self.enterContext(pg_pool()), "worker", os.urandom(32))
        else:
            path = root / "worker"
        a = Agent.create(path, "Local evidence worker")
        for transport in ("HTTPConnection", "HTTPSConnection"):
            self.enterContext(patch.object(agent_models, transport, side_effect=AssertionError("Offline only.")))
        query = "Atlas delta Café label orchard check"
        lines = [f"Atlas delta Café label orchard check sample {i%7}." for i in range(1000)]
        calls = []

        def observed(value):
            calls.append(value)
            return math.log1p(value)

        local_math = SimpleNamespace(log1p=observed, log=math.log, sqrt=math.sqrt)
        for effort, breadth in (("low", 1), ("medium", 2), ("high", 4)):
            goal = a.goal(query, text="\n".join(lines), local_only=True)
            with a.store() as db:
                prompt = agent_local._prompt(db, db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone())
            calls.clear()
            with patch.object(agent_models, "math", local_math):
                result = Agent(path).run(goal=goal, route="bm25:passages", effort=effort)
            expected = "\n".join(lines[:breadth])
            self.assertEqual((result["state"], result["text"]), ("completed", expected))
            self.assertEqual(result["receipt"]["tokens"],
                             dict(input_tokens=len(agent_models._words(prompt)), output_tokens=len(agent_models._words(expected))))
            self.assertEqual(len(calls), 6)
            with patch.object(agent_models, "complete", side_effect=AssertionError("No repeat ranking.")):
                self.assertEqual(Agent(path).run(goal=goal), result)

        for material, expected in (("Other passage.\nNext passage.", "Other passage.\nNext passage."),
                                   ('["Atlas delta","Other"]', '["Atlas delta","Other"]')):
            calls.clear()
            with patch.object(agent_models, "math", local_math):
                result = agent_models.complete("bm25:passages", query + "\n" + material, effort="high")
            self.assertEqual(result[0], expected)
            self.assertEqual(calls, [])

    def test_dense_offline_bm25(self):
        self._dense()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable PostgreSQL")
    def test_dense_offline_bm25_postgres(self):
        self._dense(postgres=True)
