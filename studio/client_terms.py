"""Shared language helpers for local memories and signed conversation recall."""
import re
import unicodedata


_STOP = set("""
    a an and are as at be by can could do does for from has have how i in is it me of on or our
    please show tell that the their this to us was we what when where which who why will with you
    al como con cual cuales cuando de del donde el en es esta estas esto la las lo los me o para
    por que se sobre son su sus un una y http https www com org
""".split())


def _normalized(text):
    normalized = unicodedata.normalize("NFKD", text.casefold())
    if not normalized.isascii():
        normalized = "".join(c for c in normalized if not unicodedata.combining(c))
    return normalized


def _words(text):
    return re.findall(r"[^\W_]+", _normalized(text))


def _terms(text):
    """Literal normalized whole words, independent of the workspace's domain."""
    return (word for word in _words(text) if word not in _STOP and len(word) <= 64)


_JOIN = re.compile(r"\b(?:correction[.!]|correcci[oó]n[.!]|(?:mr|mrs|ms|dr|prof|sr|sra|dra|e\.g|i\.e)\.)$",re.I)
_DATE_UNIT = re.compile(r"\b(?:jan|ene|feb|mar|apr|abr|may|jun|jul|aug|ago|sep|sept|oct|nov|dec|dic|"
                        r"approx|aprox|no|n[uú]m)\.$",re.I)
_MERIDIEM = re.compile(r"\b[ap]\.\s*m\.$",re.I)


def _sentences(text):
    """Yield original spans, keeping abbreviations with their values or zones."""
    start=0
    for split in re.finditer(r"(?<=[.!?])\s+",text):
        span=text[start:split.start()]
        tail=text[split.end():]
        if (_JOIN.search(span)
                or (_DATE_UNIT.search(span) and re.match(r"(?:de\b|[+−-]?\d)",tail,re.I))
                or (re.search(r"\b[ap]\.$",span,re.I) and re.match(r"m\.",tail,re.I))
                or (_MERIDIEM.search(span) and re.match(r"(?:[A-Z]{2,5}\b|[a-z])",tail))):
            continue
        yield span
        start=split.end()
    yield text[start:]
