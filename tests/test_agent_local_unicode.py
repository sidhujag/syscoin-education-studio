"""Built-in offline ranking matches canonical text without rewriting evidence."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_local, agent_models
from studio.agent import Agent


class CanonicalRanking:
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        if self.postgres:
            from secrets import token_bytes
            from studio.agent_postgres import Postgres
            from tests.pg_fixture import pg_pool
            pool = self.enterContext(pg_pool())
            key = token_bytes(32)
            self.path = lambda name: Postgres(pool, name, key)
        else:
            self.path = lambda name: self.root / name
        self.agent = Agent.create(self.path("worker"), "Builder")
        for transport in ("HTTPConnection", "HTTPSConnection"):
            self.enterContext(patch.object(agent_models, transport, side_effect=AssertionError("Local inference only.")))

    def receipts(self, agent):
        with agent.store() as db:
            return list(map(tuple, db.execute("""SELECT usage_ref,route,state,text,dispatches,cost
                FROM agent_model_runs ORDER BY rowid""")))

    def test_local_canonical_tokens_do_not_conflate_unaccented_words(self):
        a = self.agent
        cases = (("Café", "Cafe\u0301 is open.", "Cafe is closed."),
                 ("Cafe\u0301", "Café is open.", "Cafe is closed."),
                 ("Cafe", "Cafe is open.", "Café is closed."))
        expected = []
        for route in agent_models.LOCAL:
            for query, evidence, distractor in cases:
                with self.subTest(route=route, query=query):
                    goal = a.goal(query, text=distractor+"\n"+evidence, local_only=True)
                    cold = Agent(self.path("worker"))
                    result = cold.run(goal=goal, route=route)
                    self.assertEqual((result["state"], result["text"]), ("completed", evidence))
                    ref = result["receipt"]["usage_ref"]
                    expected.append((ref, route, "completed", evidence, 1, 0))
                    with patch.object(agent_models, "complete", side_effect=AssertionError("No replay.")):
                        self.assertEqual(Agent(self.path("worker")).run(goal=goal), result)
        self.assertEqual(self.receipts(a), expected)

    def test_cold_receipt_preserves_selected_memory_evidence_verbatim(self):
        a = self.agent
        for index, route in enumerate(agent_models.LOCAL):
            evidence = "Cafe\u0301 is open."
            note = a.remember("Cafe is closed.\n"+evidence)
            goal = a.goal("Café", memories=[note], local_only=True)
            with patch.object(agent_local.Personal, "_save", side_effect=RuntimeError("Lost checkpoint")):
                with self.assertRaisesRegex(RuntimeError, "Lost checkpoint"):
                    Agent(self.path("worker")).run(goal=goal, route=route)
            saved = self.receipts(a)
            self.assertEqual(saved[-1][1:], (route, "completed", evidence, 1, 0))
            archive = self.root / f"archive-{index}"
            a.export(archive)
            restored = Agent.restore(self.path(f"restored-{index}"), archive)
            with patch.object(agent_models, "complete", side_effect=AssertionError("No replay.")):
                result = restored.run(goal=goal)
                self.assertEqual((result["state"], result["text"]), ("completed", evidence))
                self.assertEqual(result["receipt"]["usage_ref"], saved[-1][0])
                self.assertEqual(Agent(self.path(f"restored-{index}")).run(goal=goal), result)
            self.assertEqual(self.receipts(restored), saved)
            # Settle the original local checkpoint before the next archive.
            with patch.object(agent_models, "complete", side_effect=AssertionError("No replay.")):
                self.assertEqual(a.run(goal=goal), result)
            self.assertEqual(self.receipts(a), saved)

    def test_legacy_answer_is_a_receipt_not_a_new_ranking_request(self):
        a = self.agent
        evidence = "Cafe\u0301 is open."
        brief = "Cafe is closed.\n" + evidence
        for route in agent_models.LOCAL:
            old = a.goal("Café", text=brief, local_only=True)
            with patch.object(agent_models, "_words", lambda line: agent_models._WORD.findall(line.casefold())):
                first = a.run(goal=old, route=route)
            saved = self.receipts(a)
            self.assertEqual(first["text"], "Cafe is closed.")
            with patch.object(agent_models, "complete", side_effect=AssertionError("No replay.")):
                self.assertEqual(Agent(self.path("worker")).run(goal=old), first)
            self.assertEqual(self.receipts(a), saved)
            fresh = a.goal("Café", text=brief, local_only=True)
            corrected = Agent(self.path("worker")).run(goal=fresh, route=route)
            self.assertEqual(corrected["text"], evidence)
            self.assertEqual(self.receipts(a)[:-1], saved)


class Local(CanonicalRanking, TestCase):
    postgres = False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
class Postgres(CanonicalRanking, TestCase):
    postgres = True
