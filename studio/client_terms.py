"""Shared language helpers for local memories and signed conversation recall."""
import re
import unicodedata


# A word omitted from ordinary topic ranking need not join a list.
# Keep list conjunctions available to parsers without losing literal searches.
_CONJUNCTIONS = {"and", "or", "y", "o"}
_STOP = _CONJUNCTIONS | set("""
    a an are as at be by can could do does for from has have how i in is it me of on our
    please show tell that the their this to us was we what when where which who why will with you
    al como con cual cuales cuando de del donde el en es esta estas esto la las lo los me para
    por que se sobre son su sus un una http https www com org
""".split())


def _unmarked(text):
    """Normalize before tokenizing, retaining the spelling of identifiers."""
    normalized = unicodedata.normalize("NFKD", text)
    if not normalized.isascii():
        normalized = "".join(c for c in normalized if not unicodedata.combining(c))
    return normalized


def _normalized(text):
    return _unmarked(text.casefold())


_WORD = re.compile(r"[^\W_]+")


def _words(text):
    return _WORD.findall(_normalized(text))


def _terms(text, *, omitted=None):
    """Literal normalized whole words, independent of the workspace's domain."""
    return _kept_terms(_words(text), omitted)


def _normalized_terms(text):
    """Literal terms from an already normalized field."""
    return _kept_terms(_WORD.findall(text))


def _kept_terms(words, omitted=None):
    if omitted is not None:
        omitted.update(word for word in words if word in _STOP)
    return (word for word in words if word not in _STOP and len(word) <= 64)


def _identifier_words(text):
    """Explicit acronym and compound identifier typography, before case folding."""
    for token in re.findall(r"[^\W_]+(?:[_.:/][^\W_]+)*",unicodedata.normalize("NFC",text)):
        if any(c in token for c in "_.:/") or token.isupper() and sum(c.isalpha() for c in token)>=2:
            yield from (word for word in _words(token) if len(word)<=64)


def _query_words(text):
    """Use ordinary words first. Explicit spelling can resolve ties."""
    primary = set(_terms(text))
    identifiers = set(_identifier_words(text)) - primary
    return primary or identifiers, identifiers


def _literal_query(text):
    """Explicit local lookup: soft words can resolve ties, not create unrelated hits."""
    terms, identifiers = _query_words(text)
    words = {word for word in _words(text) if len(word) <= 64}
    return terms or words, identifiers, words - terms if terms else set()


def _match_score(text, terms, identifiers=(), soft=()):
    """Rank ordinary overlap, explicit spelling, then other literal words."""
    words = set(_words(text))
    matched = len(terms.intersection(words))
    if not matched:
        return 0
    exact = len(identifiers.intersection(_identifier_words(text))) if identifiers else 0
    score = matched * (len(identifiers) + 1) + exact
    return score * (len(soft) + 1) + len(words.intersection(soft))


_JOIN = re.compile(r"\b(?:correction[.!]|correcci[oó]n[.!]|(?:mr|mrs|ms|dr|prof|sr|sra|dra|e\.g|i\.e)\.)$",re.I)
_DATE_UNIT = re.compile(r"\b(?:jan|ene|feb|mar|apr|abr|may|jun|jul|aug|ago|sep|sept|oct|nov|dec|dic|"
                        r"approx|aprox|no|n[uú]m)\.$",re.I)
_MERIDIEM = re.compile(r"\b[ap]\.\s*m\.$",re.I)
_DATE_VALUE = re.compile(r"(?:de\b|[+−-]?\d)",re.I)
_MERIDIEM_VALUE = re.compile(r"m\.",re.I)
_ZONE_VALUE = re.compile(r"(?:[A-Z]{2,5}\b|[a-z])")


def _sentences(text):
    """Yield original spans, keeping abbreviations with their values or zones."""
    start=0
    for split in re.finditer(r"(?<=[.!?])\s+",text):
        span=text[start:split.start()]
        # Match at the next sentence offset without copying the entire
        # remaining source at every punctuation boundary.
        tail=split.end()
        if (_JOIN.search(span)
                or (_DATE_UNIT.search(span) and _DATE_VALUE.match(text,tail))
                or (re.search(r"\b[ap]\.$",span,re.I) and _MERIDIEM_VALUE.match(text,tail))
                or (_MERIDIEM.search(span) and _ZONE_VALUE.match(text,tail))):
            continue
        yield span
        start=tail
    yield text[start:]
