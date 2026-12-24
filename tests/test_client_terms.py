"""Exact language retrieval parity with the original longest-first matcher."""
import random
import re
import unicodedata
from unittest import TestCase
from unittest.mock import patch

from studio import client_terms as terms


_REFERENCE_LONGEST = max(map(len, terms._ALIASES))


def reference_words(text):
    normalized = unicodedata.normalize("NFKD", text.casefold())
    return re.findall(r"[^\W_]+", "".join(c for c in normalized if not unicodedata.combining(c)))


def reference_phrases(text):
    words = reference_words(text)
    i = 0
    while i < len(words):
        for length in range(min(_REFERENCE_LONGEST, len(words)-i), 0, -1):
            phrase = tuple(words[i:i+length])
            if phrase in terms._ALIASES:
                break
        yield phrase, terms._ALIASES.get(phrase, phrase[0])
        i += len(phrase)


class LanguageParity(TestCase):
    def test_original_words_phrases_and_all_term_modes(self):
        rng = random.Random(42)
        aliases = [" ".join(p) for p in terms._ALIASES]
        vocabulary = [*aliases,"notional","über","e\u0301","Ö","名","🪴","ＦＵＬＬＷＩＤＴＨ","ß","İ","\u0301","_"]
        samples = ["", "  ","proof of work mining merge mining", "red de pruebas; transacción", "AUX-POW / NÓDO MAESTRO!", *aliases]
        for _ in range(1000):
            samples.append(rng.choice((" ","-",", ","_","\n","🪴")).join(
                rng.choices(vocabulary,k=rng.randrange(1,20))))
        for text in samples:
            self.assertEqual(terms._words(text), reference_words(text))
            self.assertEqual(list(terms._phrases(text)), list(reference_phrases(text)))
            for index in (False,True):
                for subphrases in (False,True):
                    actual=list(terms._terms(text,index=index,subphrases=subphrases))
                    with patch.object(terms,"_phrases",reference_phrases):
                        expected=list(terms._terms(text,index=index,subphrases=subphrases))
                    self.assertEqual(actual,expected)
