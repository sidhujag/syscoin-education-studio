"""Built-in offline ranking matches canonical text without rewriting evidence."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_inference, agent_local, agent_models, agent_store, source_ref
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

    def test_logical_source_lines_keep_the_original_excerpt(self):
        a = self.agent
        evidence = "🔧 Linking failure in Cafe\u0301"
        for route in agent_models.LOCAL:
            for separator in ("\n", "\r\n", "\r", "\u0085", "\u2028", "\u2029"):
                with self.subTest(route=route, separator=repr(separator)):
                    brief = separator.join(("Compilation passed", evidence, "Packaging pending"))
                    # The same accepted source already has three literal lines.
                    self.assertEqual(source_ref.read(brief, source_ref.line(brief,2)), evidence)
                    goal = a.goal("Where is the linking failure?", text=brief, local_only=True)
                    answer = Agent(self.path("worker")).run(goal=goal, route=route, effort="low")
                    self.assertEqual((answer["state"], answer["text"]), ("completed", evidence))
                    with patch.object(agent_models,"complete",side_effect=AssertionError("No replay.")):
                        self.assertEqual(Agent(self.path("worker")).run(goal=goal),answer)

    def test_direct_query_breadth_and_serialized_observation_keep_logical_boundaries(self):
        a = self.agent
        for route in agent_models.LOCAL:
            def infer(prompt, key, effort="low"):
                with agent_store.database(self.path("worker"),detached=True) as db:
                    return agent_inference.infer(db,a.actor,prompt,objective="logical-lines",
                        request_id=route+":"+key,now=agent_local.now(),route=route,effort=effort)
            for i, separator in enumerate(("\n","\r\n","\r","\u0085","\u2028","\u2029")):
                with self.subTest(route=route,separator=repr(separator)):
                    evidence = "Linking failure in Cafe\u0301"
                    prompt = separator.join(("Where is the linking failure?","Compilation passed",evidence))
                    key = f"query-{i}"
                    answer = infer(prompt,key)
                    self.assertEqual((answer["state"],answer["text"]),("completed",evidence))
                    with patch.object(agent_models,"complete",side_effect=AssertionError("No replay.")):
                        self.assertEqual(infer(prompt,key),answer)
            lines = ["check Alpha","check Beta","check Gamma","check Delta"]
            prompt = "\u2028".join(["check",*lines])
            for effort,count in (("low",1),("medium",2),("high",4)):
                self.assertEqual(infer(prompt,"breadth-"+effort,effort)["text"],"\n".join(lines[:count]))
            # Serialized lists remain one observation. A separator in a string
            # value must not split that value or reform the original JSON.
            body = json.dumps(["Compilation passed. Linking failed.","Note\u2028continued"],ensure_ascii=False)
            self.assertEqual(infer("Linking failure\r"+body,"observation")["text"],body)
            sentences = "Linking\rCompilation passed. Linking failed.\rPackaging pending."
            self.assertEqual(infer(sentences,"sentence")["text"],
                "Linking failed." if route=="local:extractive" else "Compilation passed. Linking failed.")

    def test_logical_line_result_recovers_without_ranking_again(self):
        a = self.agent
        evidence = "Linking failure in Cafe\u0301"
        brief = "Compilation passed\r"+evidence+"\rPackaging pending"
        for route in agent_models.LOCAL:
            old = a.goal("Where is the linking failure?",text=brief,local_only=True)
            # An earlier runtime could deliver the whole record. Keep that
            # already committed outcome instead of silently re-ranking it.
            with patch.object(agent_models,"complete",return_value=(brief,(12,9))):
                legacy = a.run(goal=old,route=route)
            saved = self.receipts(a)
            with patch.object(agent_models,"complete",side_effect=AssertionError("No replay.")):
                self.assertEqual(Agent(self.path("worker")).run(goal=old),legacy)
            self.assertEqual(self.receipts(a),saved)
            fresh = a.goal("Where is the linking failure?",text=brief,local_only=True)
            with patch.object(agent_local.Personal,"_save",side_effect=RuntimeError("Lost checkpoint")):
                with self.assertRaisesRegex(RuntimeError,"Lost checkpoint"):
                    Agent(self.path("worker")).run(goal=fresh,route=route)
            sure = self.receipts(a)[-1]
            self.assertEqual(sure[1:],(route,"completed",evidence,1,0))
            with patch.object(agent_models,"complete",side_effect=AssertionError("No replay.")):
                answer = Agent(self.path("worker")).run(goal=fresh)
                self.assertEqual((answer["text"],answer["receipt"]["usage_ref"]),(evidence,sure[0]))
                self.assertEqual(Agent(self.path("worker")).run(goal=fresh),answer)
            self.assertEqual(self.receipts(a),[*saved,sure])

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
