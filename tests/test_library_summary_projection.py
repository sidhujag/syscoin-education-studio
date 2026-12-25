"""Pure public card formatting on supplied text, without library retrieval."""
from unittest import TestCase
import random

from studio.org_library_view import _entry


class LibrarySummaryProjection(TestCase):
    def check_body(self, body):
        text = dict(title="Synthetic title", body=body, name="Example reader", source="")
        normalized = " ".join(body.split())
        expected = normalized if len(normalized) <= 180 else normalized[:179].rstrip() + "…"
        row = _entry("example:1", "note", text, 1800000000, version="Example v1",
                     checked="2026-12-24", revision=2, example="Separate example")
        self.assertEqual(row["summary"], expected)
        self.assertEqual(row["body"], body)
        self.assertEqual((row["version"], row["checked"], row["revision"], row["example"]),
                         ("Example v1", "2026-12-24", 2, "Separate example"))
        self.assertLessEqual(len(row["summary"]), 180)

    def test_exact_codepoint_boundary_and_single_long_token(self):
        for character in ("a", "é", "あ", "🧪"):
            for n in (0, 1, 179, 180, 181, 2500):
                with self.subTest(character=character, n=n):
                    self.check_body(character * n)

    def test_bounded_word_count_and_whitespace(self):
        for gap in (" ", "\t", "\n", "\r\n", "\u2003", "\u00a0", "\x1c"):
            for n in (1, 89, 90, 91, 92, 300):
                with self.subTest(gap=gap, n=n):
                    self.check_body(gap + gap.join("x" for _ in range(n)) + gap)
                    self.check_body("a" * 178 + gap + gap.join(["x"] * n))
        self.check_body(" " * 5000 + "tiny" + " " * 5000)
        self.check_body(" " * 5000)

    def test_synthetic_mixed_unicode_and_long_bodies(self):
        generator = random.Random(77)
        alphabet = "abéあ🧪 \n\t\r\u00a0\u2003\u0301"
        for n in (10, 179, 180, 181, 220, 1000, 2500, 8192):
            for _ in range(10):
                self.check_body("".join(generator.choice(alphabet) for _ in range(n)))
        prose = "Synthetic educational reference with ordinary words, café and 日本語. "
        self.check_body(prose * 100)
