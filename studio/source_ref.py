"""Local references to literal text. These prove provenance, not interpretation."""
from hashlib import sha256
from itertools import islice
from typing import TypedDict


class Span(TypedDict):
    source: str
    start: int
    end: int


def _stamp(text: str) -> str:
    if not isinstance(text, str):
        raise ValueError("Choose a text source.")
    return sha256(text.encode()).hexdigest()


def _unique(text: str, part: str, within: str | None = None) -> int:
    if within is not None:
        return _unique(text, within) + _unique(within, part)
    if isinstance(part, str) and part.strip():
        start = text.find(part)
        if start >= 0 and text.find(part, start + 1) < 0:
            return start
    raise ValueError("Quote a unique passage from the source. Include more surrounding text if needed.")


def locate(text: str, quote: str, *, within: str | None = None) -> Span:
    """Find an exact, unambiguous excerpt. Offsets count Unicode code points."""
    stamp = _stamp(text)
    start = _unique(text, quote, within)
    return Span(source=stamp, start=start, end=start + len(quote))


def record(text: str) -> dict:
    """Declare an already chosen record. A verified field reader may use a subspan."""
    return dict(args=text, selection=locate(text, text))


def records(text: str, *, by_format: bool = False) -> dict[str, str]:
    """Declare independent rows. Opt in only if the format alone identifies the desired row."""
    if type(by_format) is not bool:
        raise ValueError("Choose whether the input format identifies the record.")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Supply at least one nonempty record.")
    scope = {"source": _stamp(text), "unit": "line"}
    if by_format:
        scope["match"] = "format"
    return scope


def resolve(brief, argument, selection):
    """A line-delimited brief still needs a choice. A passage is already selected."""
    if argument is None and isinstance(selection, dict) and selection.get("unit") == "line":
        if selection == records(brief, by_format="match" in selection):
            return None
    return read(brief if argument is None else argument, selection)


def line(text: str, number: int, quote: str | None = None, *, within: str | None = None) -> Span:
    """Bind an offered line or a unique excerpt in it, preserving original line endings."""
    stamp = _stamp(text)
    lines = text.splitlines(keepends=True)
    if type(number) is not int or not 1 <= number <= len(lines):
        raise ValueError("Choose an existing input line.")
    # Preserve code-point offsets for every logical line ending without a
    # second full split of the source or a copy of the preceding lines.
    value = lines[number - 1].splitlines()[0]
    start = sum(map(len, islice(lines, number - 1)))
    if within is not None and quote is None:
        raise ValueError("Supply the quote inside the selected passage.")
    if quote is not None:
        start += _unique(value, quote, within)
        value = quote
    if not value.strip():
        raise ValueError("Choose a nonempty line.")
    return Span(source=stamp, start=start, end=start + len(value))


def span(text: str, start: int, end: int) -> Span:
    """Bind a verified interval, even when the same bytes occur elsewhere."""
    ref = Span(source=_stamp(text), start=start, end=end)
    read(text, ref)
    return ref


def read(text: str, span: Span) -> str:
    if (type(span) is not dict or set(span) != {"source", "start", "end"}
            or span["source"] != _stamp(text)
            or type(span["start"]) is not int or type(span["end"]) is not int
            or not 0 <= span["start"] < span["end"] <= len(text)):
        raise ValueError("The source or selection changed. Check the original text again.")
    return text[span["start"]:span["end"]]
