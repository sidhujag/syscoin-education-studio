"""Literal language retrieval, without a workspace-specific glossary."""
import random
import re
import unicodedata
from unittest import TestCase

from studio import client_terms as terms


class LanguageParity(TestCase):
    def test_literal_words_and_unicode_normalization(self):
        rng = random.Random(42)
        vocabulary = ["notional","über","e\u0301","Ö","名","🪴","ＦＵＬＬＷＩＤＴＨ","ß","İ","\u0301","_",
                      "proof of work", "DA", "sys", "Syscoin", "data availability"]
        for _ in range(1000):
            text = rng.choice((" ","-",", ","_","\n","🪴")).join(rng.choices(vocabulary,k=rng.randrange(1,20)))
            normalized=unicodedata.normalize("NFKD", text.casefold())
            words=re.findall(r"[^\W_]+", "".join(c for c in normalized if not unicodedata.combining(c)))
            self.assertEqual(terms._words(text), words)
            self.assertEqual(list(terms._terms(text)),[w for w in words if w not in terms._STOP and len(w)<=64])

    def test_domain_acronyms_and_names_are_not_rewritten(self):
        self.assertEqual(list(terms._terms("DA / Syscoin / SYS")), ["da", "syscoin", "sys"])
        self.assertEqual(list(terms._terms("Data availability")), ["data", "availability"])
        self.assertEqual(list(terms._terms("Minería combinada")), ["mineria", "combinada"])

    def test_sentence_prefixes_keep_original_unicode_boundaries(self):
        def original(text):
            # Reference the literal sliced-prefix semantics before the
            # positional matching optimization, including the same flags.
            start = 0
            for split in re.finditer(r"(?<=[.!?])\s+", text):
                span, tail = text[start:split.start()], text[split.end():]
                if (terms._JOIN.search(span)
                        or terms._DATE_UNIT.search(span) and re.match(r"(?:de\b|[+−-]?\d)", tail, re.I)
                        or re.search(r"\b[ap]\.$", span, re.I) and re.match(r"m\.", tail, re.I)
                        or terms._MERIDIEM.search(span) and re.match(r"(?:[A-Z]{2,5}\b|[a-z])", tail)):
                    continue
                yield span
                start = split.end()
            yield text[start:]

        examples = [
            "Dr. Reyes recorded Jan. 4 at 1 p. m. PST. Correction. No. 7 is not due.",
            "Sr. Díaz: ene. de junio. Aprox. −3 grados. Dra. Alba verificó.",
            "Dr. 中文。 Next. e.g. 🪴! ¿Cómo? End. ",
            "Jan. delta. No. de名. No. de_7. Jan. ß. A. M. CET2. p. m. ABCDEF.",
            "A las 3 a. m. mañana. 2 p. m. PʃT. No. +٤. No. −四. End.",
            "Correction.\nMore.\r\nDr.\tZed!\u2028Next?\u00a0Done.",
        ]
        rng = random.Random(53)
        words = ["Dr.", "Sr.", "e.g.", "Jan.", "No.", "aprox.", "a.", "p.", "m.", "de",
                 "del.", "+3.", "-4.", "−5.", "٤.", "AB.", "ABCDE", "ABCDEF", "de名.",
                 "dé.", "Éxito!", "İ.", "corrección.", "Correction.", "𝜑.", "中文。", "🪴", "end?"]
        spaces = [" ", "\t", "\r\n", "\n", "\u00a0", "\u2028", "  "]
        for _ in range(500):
            examples.append("".join(w + rng.choice(spaces) for w in rng.choices(words, k=rng.randrange(1, 30))))
        for text in examples:
            self.assertEqual(list(terms._sentences(text)), list(original(text)), repr(text))
