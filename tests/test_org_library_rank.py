"""Pure owner Knowledge ranking controls. No database or external lookup."""
from itertools import islice
from unittest import TestCase
from unittest.mock import patch

from studio import org_agent_library as references, org_knowledge as knowledge, org_library_view as library


def full_ranker(query):
    """Reference: exact title and full literal term intersections per field."""
    terms = set(islice(dict.fromkeys(knowledge._terms(query)), knowledge.MAX_TERMS)) if query else set()

    def rank(item):
        exact = score = 0
        if query:
            search = item.get("_search", {})
            title = references.title_key(search.get("title", item["title"]))
            exact = "\0" not in title and title == query
            for field, weight in (("title", 4), ("byline", 3), ("source", 2), ("body", 1), ("example", 1)):
                score += weight * len(terms.intersection(references._projected_terms(search.get(field, item[field]))))
            if not exact and not score and query not in title:
                return None
        return exact, score, item["timestamp"], item["key"]

    return rank


def record(ident, *, title="Neutral reference", body="Other material", search=None, **fields):
    row = library._entry(f"knowledge:{ident}", "note",
                         dict(title=title, body=body, name="Author", source="Reference"),
                         100, **fields)
    if search:
        row["_search"] = search
    return row


class OwnerRank(TestCase):
    def test_singleton_rank_matches_full_projected_terms(self):
        samples = ("ledger", "LEDGER ledger", "ledgering", "ledger_ledger", "ledger2", "Straße",
                   "Σ σ ς", "Ｃａｆｅ́", "café\0Café", "𐐀𐐨", "ﬁ ﬃ", "ᄀ\0ᅡ",
                   "İıi", "a\0\u0301b", "https", ".", "", "proof\0of work")
        queries = [references.title_key(value) for value in (*samples, "ledger work", "the ledger", " ")]
        fields = ("title", "byline", "source", "body", "example")
        for query in queries:
            expected, actual = full_ranker(query), library._ranker(query)
            for text in samples:
                for field in fields:
                    row = record(1, search={field: text})
                    self.assertEqual(actual(row), expected(row), (query, field, text))
        # All locations retain their original weight. Repeated words only count once.
        row = record(2, search={field: "LEDGER ledger" for field in fields})
        self.assertEqual(library._ranker("ledger")(row), (False, 11, 100, "knowledge:2"))

    def test_singleton_skips_unrelated_tokenization_without_substring_hits(self):
        rows = [record(i, body=("Unrelated material. " * 100)) for i in range(1, 101)]
        rows += [record(101, body="ledgering"), record(102, body="ledger ledger"),
                 record(103, body="[link omitted]", search={"body": "\0"})]
        with patch.object(references, "_projected_terms", wraps=references._projected_terms) as tokenize:
            self.assertEqual([row["key"] for _, row in library._rank(rows, "ledger")], ["knowledge:102"])
        self.assertEqual(tokenize.call_count, 2)
        self.assertTrue(all(call.kwargs == {"normalized": True} for call in tokenize.call_args_list))
        self.assertEqual([call.args[0] for call in tokenize.call_args_list], ["ledgering", "ledger ledger"])
        self.assertEqual(list(library._rank(rows, "omitted")), [])

    def test_multiword_rank_skips_unrelated_fields_but_preserves_all_weights(self):
        rows = [record(i, body="Unrelated material. " * 100) for i in range(1, 101)]
        rows += [
            record(101, body="ledgering cafeteria"),
            record(102, body="LEDGER ledger Café Cafe\u0301"),
            record(103, body="[link omitted]", search={"body": "\0"}),
            record(104, title="Visible alias", body="Redacted material",
                   search={"title": "ＣＡＦＥ́", "byline": "LEDGER", "body": "cafÉ\0ledger",
                           "source": "ledger\0CAFÉ", "example": "Cafe\u0301"}),
            record(105, title="Ledger café", body="ledger Café", example="LEdGER",
                   search={"body": "ledger\0Cafe\u0301"}),
        ]
        query = references.title_key("ledger CAFÉ")
        rank = full_ranker(query)
        expected = [(match, row) for row in rows if (match := rank(row))]
        with patch.object(references, "_projected_terms", wraps=references._projected_terms) as tokenize:
            self.assertEqual(list(library._rank(rows, query)), expected)
        self.assertEqual([row["key"] for _, row in expected],
                         ["knowledge:102", "knowledge:104", "knowledge:105"])
        self.assertEqual(tokenize.call_count, 10)
        self.assertTrue(all(call.kwargs == {"normalized": True} for call in tokenize.call_args_list))
        # A dense query still counts every distinct exact word in every field.
        dense = [record(i, title="Ledger café ledger", body="CAFE\u0301 ledger Straße",
                        search={"byline": "Straße\0ledger", "source": "ledger café"}) for i in range(106, 206)]
        for text in ("ledger cafe", "STRASSE café ledger", "ledgering cafeteria", "cafe strasse"):
            query = references.title_key(text)
            expected, actual = full_ranker(query), library._ranker(query)
            self.assertEqual(list(map(actual, dense)), list(map(expected, dense)))

    def test_page_order_counts_and_cursor_match_full_projected_rank(self):
        rows = [record(i, title="Ledger" if i % 7 == 0 else "Reference",
                       body="ledger work" if i % 2 == 0 else "unrelated",
                       status="contested" if i % 5 == 0 else "reference")
                for i in range(1, 41)]
        rows.append(record(41, title="[link omitted]", body="unrelated", search={"title": "\0"}))

        def entries(db, now, scope, kind, detail):
            return (row for row in rows if not detail or row["key"] == detail)

        def pages(query):
            output = []
            before = ""
            while True:
                page = library.page(None, 100, search=query, limit=7, before=before)
                output.append(page)
                before = page["before"]
                if not before:
                    return output

        with patch.object(library, "_scope", return_value=None), patch.object(library, "_entries", side_effect=entries):
            for query in ("ledger", "ledger work", "omitted", "https", ""):
                actual = pages(query)
                with patch.object(library, "_ranker", side_effect=full_ranker):
                    expected = pages(query)
                self.assertEqual(actual, expected, query)
