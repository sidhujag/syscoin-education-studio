"""Optional local meaning search over an already permitted Apps directory.

Only public description vectors survive a lookup. Never cache a query, a grant,
an actor's menu or a schema. Call prepare outside workspace transactions and
join the scores back to fresh listings before returning anything to a caller.
"""
from atexit import register
from collections import OrderedDict
from contextvars import Context
from hashlib import sha256
from heapq import nsmallest
from itertools import islice
from threading import Event, Lock, Thread
from time import monotonic

from . import app_discovery


_CAPACITY = 32_768
_BATCH = 16
_CANDIDATES = 256
_MIN_SCORE = .40
_VECTORS = OrderedDict()
_LOCK = Lock()
_PENDING = set()
_STOP = Event()
_WORKER = None
_FOREGROUND = 24
# Cover a large catalog in one bounded pass without holding up the first
# text results. Long descriptions can require a further explicit search.
_PRELOAD = 12_288
_SECONDS = 60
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
    if not isinstance(index, org_semantic.Index):
        return False
    if not isinstance(index.encoder, org_multilingual.Multilingual):
        try:
            from .pg_encoder import Client
        except ImportError:
            return False
        if type(index.encoder) is not Client:
            return False
    return index.encoder.tag == org_multilingual.MODEL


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


def _load(index, texts, limit, *, background=False, priority=()):
    """Make bounded progress without a model call under the cache lock."""
    if len(texts) > _CAPACITY:
        return 0
    with _LOCK:
        missing = list(islice((k for k in priority if k not in _VECTORS and k not in _PENDING), _FOREGROUND))
        if len(missing) < limit:
            rest = (k for k in texts if k not in _VECTORS and k not in priority
                    and (background or k not in _PENDING))
            missing.extend(islice(rest, limit - len(missing)))
    if missing:
        batch = index.encoder.encode([texts[k] for k in missing])
        added = {k: _vector(v) for k, v in zip(missing, batch, strict=True)}
        with _LOCK:
            _VECTORS.update(added)
            while len(_VECTORS) > _CAPACITY:
                _VECTORS.popitem(last=False)
    return len(missing)


def _fill(index, public):
    """One finite pass, yielding the shared speech model after each native batch."""
    try:
        deadline = monotonic() + _SECONDS
        work = iter(public.items())
        while batch := dict(islice(work, 8)):
            if _STOP.wait(.004) or monotonic() >= deadline:
                break
            _load(index, batch, 8, background=True)
    except Exception:
        pass  # Retry only on a later search.
    finally:
        with _LOCK:
            _PENDING.clear()


def _profile(row):
    return bool(row.get("_public_listing") or
                row.get("app") and row.get("revision") and row.get("description"))


def _preload(index, documents):
    """Called under _LOCK. Only permitted app and tool descriptions go to the worker."""
    global _WORKER
    if _STOP.is_set():
        return False
    if _PENDING:
        return any(k in _PENDING and k not in _VECTORS and _profile(row) for k, _, row in documents)
    public = {}
    for key, text, row in documents:
        if key not in _VECTORS and _profile(row):
            public[key] = text
            if len(public) >= _PRELOAD:
                break
    if public:
        # No user, request, query, schema or database handle goes to the worker.
        try:
            worker = Thread(target=_fill, args=(index, public), name="studio-app-warm", daemon=True)
            _PENDING.update(public)
            Context().run(worker.start)
            _WORKER = worker
            return True
        except Exception:
            _PENDING.clear()
    return False


@register
def _stop():
    _STOP.set()
    if _WORKER and _WORKER.is_alive():
        _WORKER.join(.25)


def warm(items, index):
    """Optional worker preload. The host supplies a fresh approved batch."""
    try:
        if _local(index):
            return _load(index, {k: t for k, t, _ in _documents(items)}, 64)
    except Exception:
        pass
    return 0


def prepare(items, query, index, *, vector=None, preload=False, progress=None):
    """Rank current rows. A first page can request a bounded preload of public listings."""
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
        # Spend the foreground budget on rows that may never enter a background job.
        # Keep the original candidate order for equal scores.
        priority = dict.fromkeys(k for k, _, row in documents if not _profile(row)) if preload else ()
        _load(index, texts, _BATCH, priority=priority)
        with _LOCK:
            # A partly built directory must not favor the first few providers.
            if not all(k in _VECTORS for k in texts):
                if preload:
                    active = _preload(index, documents)
                    if progress is not None:
                        progress["warming" if active else "partial"] = True
                return {}
            known = {k: _VECTORS[k] for k in texts}
        bits, raw = _vector(vector if vector is not None else index.query(query))
        nearest = nsmallest(_CANDIDATES, known, key=lambda k: (bits ^ known[k][0]).bit_count())
        from . import org_semantic
        scores = {k: org_semantic._similarity(raw, known[k][1]) for k in nearest}
        return {key(row, query): scores[k] for k, _, row in documents if scores.get(k, 0) >= _MIN_SCORE}
    except Exception:
        # Optional weights, model availability and corrupt encodings must
        # not prevent the caller from finding tools by name or description.
        return {}
