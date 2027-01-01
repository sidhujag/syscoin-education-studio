"""Search a caller's current, authorized public app or tool descriptions.

This module never loads a catalogue or chooses a destination. The host checks
access first and again when describing or running a specific version.
"""
from functools import lru_cache
from heapq import nlargest
from itertools import chain, islice
from operator import itemgetter
import re
from unicodedata import normalize

from . import client_terms, text_rules


# Ordinary search vocabulary, independent of any installation or protocol.
_ALIASES = {
    "lookup": ("search", "find", "locate", "look", "seek"),
    "view": ("display", "read", "inspect", "review", "see"),
    "status": ("state", "health", "condition"),
    "result": ("outcome", "finding"),
    "cost": ("price", "pricing", "expense"),
    "summary": ("overview", "recap"),
    "identifier": ("id", "ids"),
}
_CANONICAL = {word: term for term, words in _ALIASES.items() for word in words}
_REQUEST = {"view", "lookup", "up", "get", "fetch", "give", "need", "want", "my", "s"}
_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z]{2})")
_PUBLIC = ("id", "app", "name", "provider", "title", "description", "summary", "revision", "version",
           "enabled", "pinned", "subscribed", "present", "builtin", "native", "effect", "fresh")


def _public(item):
    # Tool schemas are fetched separately, after a particular version is
    # selected. Never pass through provider extensions or lists of grants.
    result = {k: item[k] for k in _PUBLIC if type(item.get(k)) in (str, bool)}
    if result.get("native") and "protocol" in item:
        result["protocol"] = item["protocol"]
    if result.get("native") is True and item.get("source_check") is True:
        result["source_check"] = True
    if result.get("native") and isinstance(item.get("view_stamp"), str):
        result["view_stamp"] = item["view_stamp"]
    if result.get("native") and item.get("off_notice"):
        result["off_notice"] = item["off_notice"]
        if item.get("off_label"):
            result["off_label"] = item["off_label"]
    flags = item.get("permissions")
    if isinstance(flags, dict):
        result["permissions"] = {k: flags[k] for k in ("invoke", "present", "subscribe")
                                 if type(flags.get(k)) is bool}
    return result


def _stem(word):
    if len(word) > 4 and word.endswith("ies"):
        word = word[:-3] + "y"
    elif len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "is", "us")):
        word = word[:-1]
    return word


_EXPANSIONS = frozenset(_CANONICAL.values())
# Track only words affected by alias expansion. A compact mask avoids
# keeping a second copy of every indexed public word in the text cache.
_ALIAS_BITS = {word: 1 << i for i, word in enumerate(sorted(_EXPANSIONS | _CANONICAL.keys()))}
_REQUEST_BITS = sum(bit for word, bit in _ALIAS_BITS.items() if _CANONICAL.get(word, word) in _REQUEST)
# Preserve a compact literal witness for the words already omitted by our
# shared tokenizer, in the same bounded public-text cache.
_OMITTED_BITS = {word:1 << i for i,word in enumerate(sorted(client_terms._STOP))}


def _omitted_mask(words):
    return sum(_OMITTED_BITS.get(word,0) for word in set(words))


def _terms(value, *, compound=True):
    concepts, literal, omitted = set(), 0, set()
    # Source labels can advertise both the actual identifier and its word
    # boundaries. A query's arbitrary internal casing is not a boundary.
    split = _BOUNDARY.sub(" ", value) if compound else value
    if split != value:
        value += " " + split
    for term in client_terms._terms(value,omitted=omitted):
        word = _stem(term)
        concepts.add(_CANONICAL.get(word, word))
        literal |= _ALIAS_BITS.get(word, 0)
    return frozenset(concepts), literal, _omitted_mask(omitted)


def _joined_identity(value):
    """Alternate search spelling of a qualified name, never prose."""
    if not value or value.isalnum() or any(c.isspace() for c in value):
        return ""
    words = client_terms._words(value)
    return "".join(words) if len(words)>1 else ""


def _identity_terms(value):
    joined = _joined_identity(value)
    return _terms(value + " " + joined if joined else value)


def _analyse(ident="", name="", title="", provider="", description=""):
    headings = (ident.casefold(), name.casefold(), title.casefold(), provider.casefold(),
                text_rules.canonical_casefold(title or name))
    empty = (frozenset(), 0, 0)
    labels, literal_labels, omitted_labels = _terms(" ".join((ident, name, title, provider,
        _joined_identity(ident),_joined_identity(name)))) if any(headings) else empty
    body, literal_body, omitted_body = _terms(description) if description else empty
    return (headings, labels, labels | body, literal_labels, literal_labels | literal_body,
            omitted_labels, omitted_labels | omitted_body)


# Cache only bounded public text, never queries, grants, versions or rows.
# Each request must supply every item the viewer may see now.
_index = lru_cache(maxsize=32768)(_analyse)
# Many operation names can share a single description. Keep their small
# token sets separate so a scan cannot evict every expensive description.
_operation_terms = lru_cache(maxsize=32768)(_identity_terms)


def _literal(query, subjects, tail):
    """A necessary substring for a single plain term, never a ranking shortcut."""
    if (query == tail and query.isascii() and query.isalnum() and subjects == {query}
            and not any(alias.casefold().startswith(query) for alias in _EXPANSIONS)):
        # Plural stemming can turn "cities" into "city".
        return query.removesuffix("y")
    return ""


def _long_terms(fields, size):
    # Apps and tool previews allow 600 description characters alone. Share
    # repeated bodies across different labels under the same entry limit.
    body = fields[-1]
    analyse = _index if size - len(body) <= 512 else _analyse
    headings, labels, _, literal_labels, _, omitted_labels, _ = analyse(*fields[:-1])
    if len(body) <= 600:
        _, _, terms, _, literal_body, _, omitted_body = _index(description=body)
    else:
        terms, literal_body, omitted_body = _terms(body)
    return (headings, labels, labels | terms, literal_labels, literal_labels | literal_body,
            omitted_labels, omitted_labels | omitted_body)


def exact(items, query):
    """A literal public label needs no language model or schema lookup."""
    query = query.strip() if isinstance(query, str) else ""
    display = normalize("NFC", query)
    return bool(query) and any(
        query in (row.get("id"), row.get("name"), row.get("title")) or query in row.get("_operations", ())
        or isinstance(label := row.get("title") or row.get("name"), str) and normalize("NFC", label) == display
        for row in items)


def _fit(item, inputs):
    """A hint only. Validation still belongs to the selected operation."""
    schema = item.get("inputSchema")
    if inputs and isinstance(schema, dict):
        fields, required = schema.get("properties"), schema.get("required", [])
        if isinstance(fields, dict) and isinstance(required, list):
            matched = len(inputs.intersection(fields))
            complete = matched == len(inputs) and all(isinstance(k, str) and k in inputs for k in required)
            return complete, matched
    return False, 0


def _literal_key(value, *, compound=True):
    """A literal label hint, independent of aliases; retain punctuation."""
    if compound:
        value = _BOUNDARY.sub(" ",value)
    return " ".join(text_rules.canonical_casefold(value).replace("_"," ").split())


def _scores(items, query, semantic, inputs):
    lower = query.casefold()
    display = text_rules.canonical_casefold(query)
    concepts, literal, omitted = _terms(query,compound=False)
    subjects = concepts - _REQUEST or concepts
    if subjects != concepts:
        literal &= ~_REQUEST_BITS
    words = client_terms._words(query)
    tail = words[-1] if words and len(words[-1]) >= 2 else ""
    # Explicit lookup retains soft literal words regardless of casing.
    # Partial fallback below requires actual qualified identifier labels.
    phrase = (_literal_key(query,compound=False) if omitted or any(not (c.isalnum() or c.isspace() or c=="_") for c in query)
              else "")
    if semantic:
        from .app_semantics import key
    needle = "" if semantic else _literal(lower, subjects, tail)
    # Necessary ASCII match across separators within each bounded identity.
    # Separators cannot consume the next alphanumeric literal. This is only
    # a fast rejection; the actual qualified label projection ranks below.
    joined_needle = re.compile(r"[^a-z0-9]*".join(map(re.escape,needle)),re.I|re.ASCII) if needle else None
    for item in items:
        ident, name, title = item.get("id") or "", item.get("name") or "", item.get("title") or ""
        # Unified Find also uses the app name as its display title. Share
        # the same label tokens with the directory in either representation.
        description = item.get("description") or item.get("summary") or ""
        # Extra current visible labels are lexical evidence, not the displayed
        # description or the identity of its optional semantic score.
        if extra := item.get("_search_terms"):
            description = " ".join((description, extra))
        fields = (ident, name, "" if title == name else title, item.get("provider") or "", description)
        operations = item.get("_operations", ())
        if operation := item.get("operation"):
            operations = (*operations,operation)
        # Keep all partial and secondary hits, including later pages. Accent
        # folding, synonyms and qualified alternate spellings still rank.
        if (needle and all(s.isascii() and needle not in s.lower() for s in (*fields, *operations))
                and not any(joined_needle.search(label) for label in (*fields[:2],*operations))):
            continue
        # Unified Find also passes people and workspace references. Keep
        # that text local to this request.
        public = item.get("kind") in (None, "app", "operation")
        if not public:
            headings, labels, all_terms, literal_labels, literal_terms, omitted_labels, omitted_terms = _analyse(*fields)
        elif (size := sum(map(len, fields))) <= 512:
            headings, labels, all_terms, literal_labels, literal_terms, omitted_labels, omitted_terms = _index(*fields)
        else:
            headings, labels, all_terms, literal_labels, literal_terms, omitted_labels, omitted_terms = _long_terms(fields, size)
        # A literal operation name beats another operation using it as a
        # display title. Keep case-sensitive MCP identifiers intact.
        exact = 3 if query == ident else 2 if query == name else int(query == title)
        lower_id, lower_name, lower_title, provider, lower_display = headings
        folded = 3 if lower == lower_id else 2 if lower == lower_name else int(lower == lower_title)
        # Canonical spellings of a human label are equivalent, never aliases
        # of an opaque operation name or a replacement for a literal ID.
        if display == lower_display:
            folded = max(folded, 1 if fields[2] else 2)
        prefix = (lower_id.startswith(lower) or lower_name.startswith(lower)
                  or lower_title.startswith(lower) or provider.startswith(lower)
                  or lower_display.startswith(display))
        found = subjects & all_terms
        # Authorized names let a user find the provider by operation without
        # contacting each one or transferring their schemas to the client.
        operation_omitted = 0
        for operation in operations:
            exact = max(exact, int(query == operation))
            folded = max(folded, int(lower == operation.casefold()))
            prefix = prefix or operation.casefold().startswith(lower)
            terms, literal_operation, omitted_operation = _operation_terms(operation) if public and len(operation) <= 128 else _identity_terms(operation)
            found = found | (subjects & terms)
            literal_terms |= literal_operation
            omitted_labels |= omitted_operation
            omitted_terms |= omitted_operation
            operation_omitted |= omitted_operation
        # While typing a final word, prefer a partial label over a match
        # on unrelated boilerplate. Never infer a match from a verb alone.
        partial = bool(tail and tail not in found and tail in subjects and
                       any(term.startswith(tail) for term in labels))
        similarity = semantic.get(key(item, query), 0) if semantic else 0
        matched = exact or prefix or found or partial or similarity
        if not matched and (subjects or not omitted):
            continue
        literal_only, literal_rank, literal_coverage = False, (), 0
        if omitted or phrase:
            visible_words = omitted & omitted_labels
            literal_only = bool(not subjects and omitted and visible_words==omitted)
            qualified_only = False
            if not matched and not literal_only and not subjects and visible_words:
                # A soft word may be an identifier inside a natural request.
                # Only actual qualified labels or offered operation names
                # supply a partial literal match, not an ordinary title/body.
                qualified = operation_omitted
                for label in fields[:4]:
                    qualified |= (_terms(label)[2] if _BOUNDARY.search(label)
                                  else _omitted_mask(client_terms._identifier_words(label)))
                visible_words &= qualified
                literal_only = qualified_only = bool(visible_words)
            if not matched and not literal_only:
                continue
            literal_phrase = bool(phrase and (omitted & omitted_labels)==omitted and
                                  any(phrase in (_literal_key(label),_literal_key(label,compound=False))
                                      for label in (*fields[:4],*operations) if label))
            literal_coverage = visible_words.bit_count()
            literal_rank = (literal_phrase,literal_coverage,
                            literal_coverage if qualified_only else (omitted & omitted_terms).bit_count())
        # Keep exact and complete label matches first. A confident semantic
        # match can beat a single incidental word in a longer question.
        # At equal concept and label coverage, prefer the actual words the
        # caller used over an alias expansion (not a different permission).
        coverage = len(found) + partial + (literal_coverage if literal_only else 0)
        full = bool(subjects and coverage == len(subjects)) or literal_only and literal_coverage==omitted.bit_count()
        score = (exact, folded, full, coverage + 2 * similarity, len(found), prefix,
                 len(subjects & labels), (literal & literal_labels).bit_count(),
                 (literal & literal_terms).bit_count(),
                 len(concepts & all_terms), _fit(item, inputs))
        if literal_rank:
            score += literal_rank
        yield score, item


# Bound the ranked prefix for ordinary early continuation pages. Deeper
# offsets retain the full stable sort.
_RANK_WINDOW = 256


def _rank(items, query, semantic, inputs, *, count=None, continuation=False):
    scores = _scores(items, query, semantic, inputs)
    if continuation and count is not None:
        # Small or sparse result sets are cheaper to sort. Reuse the scored
        # prefix without repeating the source scan when there are more matches.
        prefix = list(islice(scores, _RANK_WINDOW + 1))
        if len(prefix) <= _RANK_WINDOW:
            count, scores = None, prefix
        else:
            scores = chain(prefix, scores)
    # Both selectors keep stable order among equal scores. First and early
    # continuation pages need only a bounded prefix of large rankings.
    matches = (sorted(scores, key=itemgetter(0), reverse=True) if count is None
               else nlargest(count, scores, key=itemgetter(0)))
    return (item for _, item in matches)

# Preserve existing word-search offsets. Bit 52 marks a hybrid page and
# leaves its position exactly representable across JSON and JavaScript.
_HYBRID = 1 << 52


def search(items, query="", cursor=0, *, limit=12, semantic=None, inputs=None):
    """Return a compact page. Pass the same ordered, filtered source on each call."""
    if not isinstance(query, str) or len(query) > 160:
        raise ValueError("Use a search of at most 160 characters.")
    if type(cursor) is not int or not 0 <= cursor < 2**63 or type(limit) is not int or not 1 <= limit <= 24:
        raise ValueError("Choose a nonnegative position and a page size from 1 to 24.")
    query = query.strip()
    # Never splice two rankings together if the model warmed up or went
    # offline between pages. The caller still supplies fresh authorized rows.
    if _HYBRID <= cursor < 2 * _HYBRID:
        if not query or not semantic:
            return dict(items=[], next=None, restart="Search order changed. Start again from the first page.")
        cursor -= _HYBRID
    elif cursor or not query:
        semantic = None
    hints = frozenset(inputs or ())
    if query:
        count = cursor + limit + 1
        ordered = _rank(items, query, semantic, hints, count=count if count <= _RANK_WINDOW else None,
                        continuation=bool(cursor))
    elif hints:
        ordered = sorted(items, key=lambda row: _fit(row, hints), reverse=True)
    else:
        ordered = items
    page = list(islice(islice(ordered, cursor, None), limit + 1))
    after = cursor + limit + (_HYBRID if semantic else 0)
    return dict(items=[_public(row) for row in page[:limit]], next=after if len(page) > limit else None)
