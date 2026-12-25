"""Built-in routes retain non-precomposable marks in ordinary word tokens."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_models, agent_local, text_rules
from studio.agent import Agent
from tests.test_agent_local_unicode import CanonicalRanking

# Dictionary lines for distinct words, not translation or semantic aliases.
CASES = (("दिन", "दीन : poor.", "दिन : day."),
         ("कुल", "काल : time.", "कुल : total."),
         ("عَلَم", "عِلْم : knowledge.", "عَلَم : flag."))


class Marks:
    def setUp(self):
        CanonicalRanking.setUp(self)

    def receipts(self, agent):
        return CanonicalRanking.receipts(self, agent)

    def test_local_ranking_distinguishes_words_with_different_marks(self):
        a = self.agent
        for route in agent_models.LOCAL:
            for query, distractor, evidence in CASES:
                with self.subTest(route=route, query=query):
                    goal = a.goal(query, text=distractor + "\n" + evidence, local_only=True)
                    result = Agent(a.path).run(goal=goal, route=route, effort="low")
                    self.assertEqual((result["state"], result["text"]), ("completed", evidence))
                    before = self.receipts(a)
                    self.assertEqual(before[-1][1:], (route, "completed", evidence, 1, 0))
                    with patch.object(agent_models, "complete", side_effect=AssertionError("No duplicate local ranking")):
                        self.assertEqual(Agent(a.path).run(goal=goal), result)
                    self.assertEqual(self.receipts(a), before)

    def test_old_wrong_receipt_stays_auditable_and_new_goal_uses_current_words(self):
        a = self.agent
        query, distractor, evidence = CASES[0]
        for i, route in enumerate(agent_models.LOCAL):
            with self.subTest(route=route):
                old = a.goal(query, text=distractor + "\n" + evidence, local_only=True)
                with patch.object(agent_models, "_words", lambda s: agent_models._WORD.findall(text_rules.canonical_casefold(s))):
                    # Simulate the old local result committing before its checkpoint.
                    with patch.object(agent_local.Personal, "_save", side_effect=RuntimeError("Lost checkpoint")):
                        with self.assertRaisesRegex(RuntimeError, "Lost checkpoint"):
                            a.run(goal=old, route=route, effort="low")
                before = self.receipts(a)
                self.assertEqual(before[-1][1:], (route, "completed", distractor, 1, 0))
                archive = self.root / f"legacy-{i}.json"
                a.export(archive)
                restored = Agent.restore(self.path(f"archive-{i}"), archive)
                with patch.object(agent_models, "complete", side_effect=AssertionError("No duplicate local ranking")):
                    for agent in (a, restored):
                        recovered = Agent(agent.path).run(goal=old)
                        self.assertEqual((recovered["state"], recovered["text"]), ("completed", distractor))
                        self.assertEqual(recovered["receipt"]["usage_ref"], before[-1][0])
                        self.assertEqual(self.receipts(agent), before)
                fresh = a.goal(query, text=distractor + "\n" + evidence, local_only=True)
                self.assertEqual(a.run(goal=fresh, route=route, effort="low")["text"], evidence)
                self.assertEqual(self.receipts(a)[:-1], before)


class Local(Marks, TestCase):
    postgres = False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable loopback PostgreSQL")
class Postgres(Marks, TestCase):
    postgres = True


class TokenShape(TestCase):
    def test_unmarked_and_unattached_marks_keep_previous_word_boundaries(self):
        for sample in ("A.B foo-bar A__B 123_456", "café Cafe\u0301 版本2", "🧪 sample—item", "العلم", "\u0301 mark . \u0300 space", "a\u0301", "alpha..beta -- delta."):
            with self.subTest(sample=sample):
                self.assertEqual(agent_models._words(sample), agent_models._WORD.findall(text_rules.canonical_casefold(sample)))

    def test_attached_marks_stay_inside_their_word_and_joined_identifiers(self):
        for word in ("दिन", "दीन", "कुल", "काल", "عَلَم", "عِلْم", "कुल-परीक्षा.v2"):
            with self.subTest(word=word):
                self.assertEqual(agent_models._words(word), [text_rules.canonical_casefold(word)])
        # The casefold of dotted capital I is an attached combining dot.
        self.assertEqual(agent_models._words("İ"), ["i\u0307"])
