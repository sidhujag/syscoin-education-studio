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
