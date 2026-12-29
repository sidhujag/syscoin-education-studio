"""Plain explicit Find and hosted ambient hints have different selection goals."""
from unittest import TestCase

from studio import org_guides as guides


class GuideMatching(TestCase):
    def match(self, query, *, hosted=False, limit=6, cards=None):
        cards = list(guides._official(1_800_000_000)) if cards is None else cards
        return guides._matches(cards, query.casefold(), "reader", limit, hosted=hosted)

    def test_explicit_find_searches_public_details_without_prefix(self):
        expected = "OpenAI GPT Live 1.2 voice and video"
        for query in ("WebRTC", "@guides:WebRTC"):
            self.assertIn(expected, [card["title"] for card in self.match(query)])
        novel = dict(kind="official link", title="Connection diagnostics",
                     summary="IT handles the current connection.", example="Inspect QuetzalMesh and ñandú.",
                     url="https://example.org/transport-method", version="1", checked="unknown")
        for query in ("IT", "QuetzalMesh", "ñandú", "transport-method"):
            with self.subTest(query=query):
                self.assertEqual(self.match(query, cards=[novel]), [novel])
        self.assertEqual(self.match("UnrelatedZebra", cards=[novel]), [])

    def test_explicit_ranking_and_ambient_selection_are_separate(self):
        expected = (("Antigravity", "Antigravity"), ("/swarm", "/swarm"),
                    ("Gemini search", "Gemini search"), ("Claude Code", "Claude Code"),
                    ("llama.cpp", "llama.cpp"), ("OpenAI SDK", "OpenAI SDK"),
                    ("previous_interaction_id", "Gemini Interactions"), ("video_read", "Astra"),
                    ("function_call_output", "Function calling"), ("set_outcome", "Outcome evaluation"))
        for term, title in expected:
            with self.subTest(term=term):
                card, = self.match(f"How can I use {term} for this task?", limit=1)
                self.assertIn(title, card["title"])
        for query in ("WebRTC", "message", "Please delegate a task to two agents.", "Check both results.",
                      "What did our swarm do today?", "Show me the tool results.", "/s"):
            with self.subTest(ambient=query):
                self.assertEqual(self.match(query, hosted=True), [])
        self.assertEqual(self.match("/s"), [])
        self.assertEqual(self.match("UnrelatedZebra"), [])

    def test_named_chapter_navigation_is_unchanged(self):
        for topic, prefix in (("startup", "Startup"), ("memory", "AiDA memory")):
            wanted = [f"{prefix} {i}" for i in range(1, 6)]
            for query in (topic, "@guides:" + topic):
                self.assertEqual([card["title"].split(".")[0] for card in self.match(query)], wanted)
