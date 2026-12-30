"""Exact coverage replacement and bounded repeated work, no workspace access."""
from unittest import TestCase
from unittest.mock import patch

from studio import org_knowledge as knowledge


class KnowledgeCoverage(TestCase):
    def test_leading_result_exact_title_and_existing_coverage_are_retained(self):
        ranked = [
            ("leading", {"one"}),
            ("only two", {"two"}),
            ("redundant", {"one"}),
            ("exact", {"one"}),
        ]
        candidates = [("new three", {"three"}), ("cannot replace", {"four"})]
        expected = [*ranked[:2], candidates[0], ranked[-1]]
        self.assertEqual(knowledge.covered_page(ranked, candidates, 4,
                                               exact=lambda item: item == "exact"), expected)
        self.assertEqual(knowledge.covered_page(ranked, candidates, 1), ranked[:1])

    def test_redundant_candidates_reuse_the_current_page_coverage(self):
        class CountedSet(set):
            calls = 0

            def union(self, *others):
                CountedSet.calls += 1
                return super().union(*others)

        ranked = [(i, {"one", "two"}) for i in range(20)]
        candidates = [(20, {"three"})] + [(i, {"one", "two", "three"}) for i in range(21, 1000)]
        # Only the first missing word changes the page. No more unions of
        # that unchanged page should be needed for the other 979 hits.
        with patch.object(knowledge, "set", CountedSet, create=True):
            page = knowledge.covered_page(ranked, candidates, 20, exact=lambda item: item == 1)
        self.assertEqual(page, ranked[:-1] + candidates[:1])
        self.assertLessEqual(CountedSet.calls, 2)
