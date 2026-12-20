"""Optional local meaning search over an already permitted Apps directory.

Only public description vectors survive a lookup. Never cache a query, a grant,
an actor's menu or a schema. Call prepare outside workspace transactions and
join the scores back to fresh listings before returning anything to a caller.
"""
from collections import OrderedDict
from hashlib import sha256
from heapq import nsmallest
from threading import Lock

from . import app_discovery


_CAPACITY = 16_384
_BATCH = 16
_CANDIDATES = 256
_MIN_SCORE = .40
_VECTORS = OrderedDict()
_LOCK = Lock()
_BITS = b"0" * 128 + b"1" * 128


def key(item, query):
    """Only the identical visible version may inherit this request's score."""
    return (query, item.get("id"), item.get("app"), item.get("provider"), item.get("name"),
            item.get("title"), item.get("description"), item.get("summary"),
            item.get("version"), item.get("revision"))


def _local(index):
    if index is None:
        return False
    from . import org_multilingual, org_semantic
    return (isinstance(index, org_semantic.Index)
            and isinstance(index.encoder, org_multilingual.Multilingual)
            and index.encoder.tag == org_multilingual.MODEL)


def _vector(pair):
    from . import org_multilingual, org_semantic
    model, raw = pair
    if (model != org_multilingual.MODEL or not isinstance(raw, bytes) or len(raw) != 384 * 4
            or org_semantic._similarity(raw, raw) < .999):
        raise ValueError("Unusable local description vector.")
    # The high bit of every little-endian float is its sign. Each search
    # compares 384-bit sketches before scoring a bounded set at full precision.
    return int(raw[3::4].translate(_BITS), 2), raw


def _text(item):
    title = item.get("title") or item.get("name") or ""
    body = item.get("description") or item.get("summary") or ""
    return (title + ". " + body if title and body else title or body).strip()


def _documents(items):
    for row in items:
        text = _text(row)
        if text:
            yield sha256(text.encode()).digest(), text, row


def _load(index, texts, limit):
    """Make bounded progress without a model call under the cache lock."""
    with _LOCK:
        missing = [k for k in texts if k not in _VECTORS][:limit]
    if missing:
        batch = index.encoder.encode([texts[k] for k in missing])
        added = {k: _vector(v) for k, v in zip(missing, batch, strict=True)}
        with _LOCK:
            _VECTORS.update(added)
            while len(_VECTORS) > _CAPACITY:
                _VECTORS.popitem(last=False)
    return len(missing)


def warm(items, index):
    """Optional worker preload. The host supplies a fresh approved batch."""
    try:
        if _local(index):
            return _load(index, {k: t for k, t, _ in _documents(items)}, 64)
    except Exception:
        pass
    return 0


def prepare(items, query, index):
    """Return request-local scores, or leave normal word search unchanged."""
    try:
        if not isinstance(query, str) or len(query) > 160 or not query.strip() or not _local(index):
            return {}
        query = query.strip()
        rows = list(items)
        if not rows or app_discovery.exact(rows, query) or not any(c.isalnum() for c in query):
            return {}
        documents = list(_documents(rows))
        texts = {k: t for k, t, _ in documents}
        if not texts or len(texts) > _CAPACITY:
            return {}
        _load(index, texts, _BATCH)
        with _LOCK:
            # A partly built directory must not favor the first few providers.
            if not all(k in _VECTORS for k in texts):
                return {}
            known = {k: _VECTORS[k] for k in texts}
        bits, raw = _vector(index.query(query))
        nearest = nsmallest(_CANDIDATES, known, key=lambda k: (bits ^ known[k][0]).bit_count())
        from . import org_semantic
        scores = {k: org_semantic._similarity(raw, known[k][1]) for k in nearest}
        return {key(row, query): scores[k] for k, _, row in documents if scores.get(k, 0) >= _MIN_SCORE}
    except Exception:
        # Optional weights, model availability and corrupt encodings must
        # not prevent the caller from finding tools by name or description.
        return {}
