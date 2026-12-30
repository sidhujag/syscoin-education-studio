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

    def test_explicit_queries_and_fields_share_inflections_without_broadening_symbols(self):
        for single,plural in (("garden","gardens"),("orchid","orchids"),("map","maps"),
                              ("comet","comets"),("test","tests"),("note","notes"),
                              ("drive","drives"),("reserve","reserves"),("curve","curves"),
                              ("valve","valves"),("class","classes"),("library","libraries"),
                              ("brush","brushes"),("base","bases"),("movie","movies"),
                              ("person","people"),("focus","foci"),("nursery","nurseries")):
            for written,query in ((single,plural),(plural,single)):
                card=dict(kind="official link",title=written+" planning",summary="Reference",example="",url="")
                for text in (query,"@guides:"+query,"Please show me "+query):
                    with self.subTest(written=written,text=text):
                        self.assertEqual(self.match(text,cards=[card]),[card])
        literal=dict(kind="official link",title="Data export",summary="Run /crops",example="",url="")
        other=dict(literal,title="Crop reports",summary="Handling crops")
        for prefix in ("","@guides:"):
            self.assertEqual(self.match(prefix+"/crops",cards=[other,literal]),[literal])
            self.assertEqual(self.match(prefix+"/crop",cards=[other,literal]),[])

    def test_explicit_symbols_are_literal_inside_prose_and_punctuation(self):
        def ref(title, summary=""):
            return dict(kind="official link", title=title, summary=summary, example="", url="")
        topic = ref("Orchids")
        for symbol in ("/crops", "farm.crops", "farm_crops"):
            exact = ref("Fieldwork", "Execute " + symbol)
            related = [ref("Crop reports"), ref("Farming", "Handling crop"), ref("Farm crops")]
            for prefix in ("", "@guides:"):
                for phrase in (symbol + "?", "Please show me " + symbol, "(" + symbol + ")."):
                    with self.subTest(query=prefix+phrase):
                        self.assertEqual(self.match(prefix+phrase, cards=related + [exact]), [exact])
                        self.assertEqual(self.match(prefix+phrase, cards=related), [])
                self.assertEqual(self.match(prefix+"orchid "+symbol, cards=related+[topic, exact]),
                                 [exact, topic])

    def test_ordinary_plurals_do_not_merge_invariant_nouns_with_unrelated_words(self):
        for word, other in (("news", "new"), ("series", "sery"), ("species", "specy")):
            item = dict(kind="official link", title=word, summary="", example="", url="")
            unrelated = dict(item, title=other+" calendar")
            for prefix in ("", "@guides:"):
                with self.subTest(query=prefix+word):
                    self.assertEqual(self.match(prefix+word, cards=[unrelated, item]), [item])
                    self.assertEqual(self.match(prefix+other, cards=[item]), [])

    def test_distinct_nouns_and_ambiguous_plurals(self):
        def ref(label):
            return dict(kind="official link", title="Planning", summary=label, example="", url="")
        species, specie, axis, axes, axi, axe = map(ref, (
            "Population species", "Metallic specie", "Coordinate axis",
            "Two axes", "Axi", "Axe"))
        rows = [species, specie, axis, axes, axi, axe]
        for prefix in ("", "@guides:"):
            for text, results in (("species", [species]), ("specie", [specie]),
                                  ("axis", [axis, axes]), ("axes", [axis, axes, axe]),
                                  ("axi", [axi]), ("axe", [axes, axe])):
                with self.subTest(query=prefix+text):
                    self.assertEqual(self.match(prefix+text, cards=rows), results)
            # A single ambiguous word cannot outweigh two separate topics.
            both = ref("Coordinate axis on a map")
            for query in ("axes map", "axis axes map", "axes axis map"):
                self.assertEqual(self.match(prefix+query, cards=[axes, both]), [both, axes])

    def test_protocol_names_are_literal_and_link_schemes_are_not_topics(self):
        http = dict(kind="official link", title="HTTP", summary="", example="", url="https://example.org/a")
        https = dict(http, title="HTTPS")
        other = dict(http, title="Garden planning")
        for prefix in ("", "@guides:"):
            for query, expected in (("Http", http), ("https", https)):
                with self.subTest(prefix=prefix, query=query):
                    self.assertEqual(self.match(prefix+query, cards=[other, https, http]), [expected])
        self.assertEqual(self.match("clas", cards=[dict(other, title="Class")]), [])

    def test_named_chapter_navigation_is_unchanged(self):
        for topic, prefix in (("startup", "Startup"), ("memory", "AiDA memory")):
            wanted = [f"{prefix} {i}" for i in range(1, 6)]
            for query in (topic, "@guides:" + topic):
                self.assertEqual([card["title"].split(".")[0] for card in self.match(query)], wanted)

    def test_symbol_only_search_skips_lexical_field_tokenization(self):
        from unittest.mock import patch
        from studio import client_terms

        def card(title, summary=""):
            return dict(kind="official link", title=title, summary=summary, example="", url="")

        other = [card(f"Crop reports {i}", "Handling ordinary crop reports.") for i in range(120)]
        orchid = card("Orchid planning")
        for symbol in ("/crops", "farm.crops", "farm_crops"):
            exact = card("Fieldwork", "Execute " + symbol)
            rows = other + [orchid, exact]
            for prefix in ("", "@guides:"):
                for query in (prefix + symbol, prefix + "Please show me " + symbol):
                    with self.subTest(query=query):
                        with patch.object(client_terms, "_words", wraps=client_terms._words) as words:
                            self.assertEqual(self.match(query, cards=rows), [exact])
                        # Only the query is tokenized, not each of the three
                        # projected fields of every non-exact-title card.
                        self.assertEqual(words.call_count, 3)
                self.assertEqual(self.match(prefix + "orchids " + symbol, cards=rows), [exact, orchid])
