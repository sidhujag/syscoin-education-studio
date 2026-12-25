"""Bounded local catalog excerpts preserve literal source bytes."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from studio import catalog


class CatalogExcerpt(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()))
        (self.path / "catalog.json").write_text(json.dumps([dict(
            id="sample", title="Example", url="https://example.org/reference",
            summary="Local sample", status="documentation", path="sample.md")]))

    def load(self, raw):
        (self.path / "sample.md").write_bytes(raw)
        return catalog._load_catalog(self.path)["sample"]["excerpt"]

    def test_utf8_excerpt_is_a_literal_prefix_within_the_byte_limit(self):
        for character in ("é", "字", "🌱"):
            encoded = character.encode()
            for split in range(1, len(encoded)):
                with self.subTest(character=character, split=split):
                    prefix = b"a" * (catalog.MAX_SOURCE_BYTES - split)
                    raw = prefix + encoded + b"\nAfter cutoff."
                    excerpt = self.load(raw)
                    self.assertEqual(excerpt.encode(), prefix)
                    self.assertTrue(raw.startswith(excerpt.encode()))
                    self.assertLessEqual(len(excerpt.encode()), catalog.MAX_SOURCE_BYTES)
            exact = b"a" * (catalog.MAX_SOURCE_BYTES - len(encoded)) + encoded
            self.assertEqual(self.load(exact).encode(), exact)
            self.assertEqual(self.load(exact + b"\n").encode(), exact)

    def test_invalid_utf8_inside_excerpt_cannot_create_a_false_quote(self):
        for raw in (b"An ordinary source \xff", b"An unfinished character \xe2\x82"):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, "valid UTF-8"):
                self.load(raw)
