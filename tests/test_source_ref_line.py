"""Literal source lines preserve exact offsets without duplicating the brief."""
from hashlib import sha256
import os
from pathlib import Path
import random
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_models, source_ref
from studio.agent import Agent
from tests.test_agent_tools import TRAIN


class LineSelection(TestCase):
    def test_all_splitlines_boundaries_and_original_offsets(self):
        separators = ["\n", "\r", "\r\n", "\v", "\f", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"]
        examples = ["", " ", "\n", "\r\n", "x", "x\n", "\nx", "x\n\n", "x\r\n\r\n"]
        for separator in separators:
            examples.extend((separator, "A"+separator, separator+"B", "A"+separator+separator+"B", "A"+separator+" "+separator+"B"))
        rng = random.Random(57)
        for _ in range(180):
            parts = rng.choices(["", " ", "\t", "Café", "Cafe\u0301", "例", "🔧 source", "Repeated"], k=rng.randrange(1, 16))
            examples.append("".join(part + (rng.choice(separators) if i<len(parts)-1 or rng.randrange(2) else "")
                                    for i, part in enumerate(parts)))
        for text in examples:
            values = text.splitlines()
            ends = text.splitlines(keepends=True)
            start = 0
            digest = sha256(text.encode()).hexdigest()
            for number, (value, full) in enumerate(zip(values, ends), 1):
                if not value.strip():
                    with self.assertRaisesRegex(ValueError, "Choose a nonempty line"):
                        source_ref.line(text, number)
                else:
                    span = source_ref.line(text, number)
                    self.assertEqual(span, dict(source=digest, start=start, end=start+len(value)), repr(text))
                    self.assertEqual(source_ref.read(text, span), value)
                start += len(full)
            for invalid in (0, -1, len(values)+1, True, 1.0, "1"):
                with self.assertRaisesRegex(ValueError, "Choose an existing input line"):
                    source_ref.line(text, invalid)

    def test_exact_quote_and_within_checks_keep_original_source(self):
        text = "intro\r\n🔧 left token; right token\u2028end"
        with self.assertRaisesRegex(ValueError, "Quote a unique passage"):
            source_ref.line(text, 2, "token")
        with self.assertRaisesRegex(ValueError, "Supply the quote"):
            source_ref.line(text, 2, within="right token")
        with self.assertRaisesRegex(ValueError, "Quote a unique passage"):
            source_ref.line(text, 2, "absent")
        span = source_ref.line(text, 2, "token", within="right token")
        self.assertEqual(span, dict(source=sha256(text.encode()).hexdigest(), start=text.rindex("token"),
                                   end=text.rindex("token")+5))
        self.assertEqual(source_ref.read(text, span), "token")
        with self.assertRaisesRegex(ValueError, "Choose a text source"):
            source_ref.line(None, 1)

    def _dense(self, postgres=False):
        root = Path(self.enterContext(TemporaryDirectory()))
        if postgres:
            from studio.agent_postgres import Postgres
            from tests.pg_fixture import pg_pool
            path = Postgres(self.enterContext(pg_pool()), "worker", os.urandom(32))
        else:
            path = root / "worker"
        agent = Agent.create(path, "Local source worker")
        for transport in ("HTTPConnection", "HTTPSConnection"):
            self.enterContext(patch.object(agent_models, transport, side_effect=AssertionError("Offline only.")))
        method = agent.synthesize("first field", TRAIN, objective="Extract first field")
        self.assertTrue(method["ok"], method)
        endings = ("\n", "\r\n", "\r", "\u0085", "\u2028", "\u2029")
        prefix = "".join(f"OK {i%100:02}" + endings[i%len(endings)] for i in range(8000))
        text = prefix + "Build first{delta} done\nPackaging pending"
        self.assertLessEqual(len(text), 59000)
        record = agent.goal("Observe the log", text=text, local_only=True)
        with agent.store() as db:
            db.execute("PRAGMA query_only=ON")
            material = db.execute("SELECT brief FROM goals WHERE id=?", (record,)).fetchone()[0]
        self.assertEqual(material, text)
        splits = []

        class Observed(str):
            def splitlines(self, keepends=False):
                splits.append(keepends)
                return super().splitlines(keepends=keepends)

        span = source_ref.line(Observed(material), 8001)
        expected = dict(source=sha256(text.encode()).hexdigest(), start=len(prefix),
                        end=len(prefix)+len("Build first{delta} done"))
        self.assertEqual(span, expected)
        self.assertEqual(source_ref.read(material, span), "Build first{delta} done")
        goal = agent.goal("Extract first field", text=material, tool=method["id"], selection=span,
                          exact=True, local_only=True)
        result = Agent(path).run(goal=goal, steps=3)
        self.assertEqual((result["state"], result["text"]), ("completed", "delta"))
        with patch.object(agent_models, "complete", side_effect=AssertionError("No repeat read.")):
            self.assertEqual(Agent(path).run(goal=goal), result)
        self.assertEqual(splits, [True])

    def test_dense_literal_line(self):
        self._dense()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable PostgreSQL")
    def test_dense_literal_line_postgres(self):
        self._dense(postgres=True)
