"""Canonical title matching without any workspace or provider access."""
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch
import unicodedata

from studio import org_activity as activity, org_agent_library as library
from studio import org_store as store


# The two combining marks have different canonical combining classes.
# Folding ypogegrammeni before canonical ordering changes the accent's base.
FIRST = "Release α\u0345\u0301 check"
SECOND = "Release α\u0301\u0345 check"


class _TitleStream:
    @contextmanager
    def stream(self, *_args):
        yield [("project:1", 5, FIRST), ("project:2", 4, "Unrelated")]


class CanonicalTitleSearch(TestCase):
    def test_exact_title_and_visible_search_equivalence(self):
        self.assertEqual(unicodedata.normalize("NFD", FIRST),
                         unicodedata.normalize("NFD", SECOND))
        for title, query in ((FIRST, SECOND), (SECOND, FIRST)):
            self.assertEqual(store.clean(title, 100, "task title"), title)
            self.assertEqual(library.title_key(title), library.title_key(query))
            self.assertTrue(activity.title_matches({"title": title}, library.title_key(query)))

    def test_activity_prefilter_and_visible_projection_recheck(self):
        with patch.object(activity, "_sources", return_value=["SELECT fixture"]):
            with patch.object(activity, "card", return_value={"key": "project:1", "title": FIRST}) as opened:
                result = activity.cards(_TitleStream(), 0, search=library.title_key(SECOND))
                self.assertEqual([card["key"] for card in result], ["project:1"])
                self.assertEqual(opened.call_count, 1)
            # A raw-title match still must not expose a differently titled visible card.
            with patch.object(activity, "card", return_value={"key": "project:1", "title": "Withheld visible title"}) as opened:
                self.assertEqual(activity.cards(_TitleStream(), 0, search=library.title_key(SECOND)), [])
                self.assertEqual(opened.call_count, 1)

    def test_existing_punctuation_spacing_and_exact_citations(self):
        self.assertEqual(library.title_key("  “Build   C++”  "), "build c++")
        self.assertNotEqual(library.title_key("Build C++"), library.title_key("Build C"))
        self.assertEqual(library.title_key("Cafe\u0301"), library.title_key("Café"))
        self.assertNotEqual(library.title_key("Café"), library.title_key("Cafe"))
        self.assertEqual(library.citation("METHOD:1 · copied label"), "method:1")
        self.assertEqual(library.citation("guide:2:5"), "guide:2:5")
