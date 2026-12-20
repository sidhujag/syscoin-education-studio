"""Transient embeddings over the site's existing trusted PostgreSQL connection.

One dedicated autocommit listener per worker or active Client. All notification
frames are Fernet tokens. Only the current worker key is in the private schema,
never queries, responses or agent identities. Failure leaves lexical lookup.
"""
from collections import deque
from contextvars import Context
from dataclasses import dataclass, field
from hashlib import sha256
import json
from secrets import token_bytes, token_hex
from struct import Struct
from threading import Event, Lock, Thread, current_thread
from time import monotonic, time

from cryptography.fernet import Fernet, InvalidToken

from .org_multilingual import MODEL
from .org_semantic import _similarity

# Each notification is authenticated independently and fits under 8000 bytes.
# Kind, random request ID, client backend, expiry (ms), batch length, position.
_HEADER = Struct("!c16sIQBB")
_QUERY, _BATCH = .45, .95
_LIMIT = 64
_SETUP = """SET idle_session_timeout='20s'; SET statement_timeout='500ms';
    SET lock_timeout='200ms'; LISTEN """
_PRIVATE = """SELECT oid FROM pg_class r WHERE oid='studio_encoder'::regclass
            AND relnamespace=current_schema()::regnamespace
            AND relowner=current_user::regrole AND relpersistence='u' AND relkind='r'
            AND NOT EXISTS (SELECT FROM aclexplode(relacl) WHERE grantee<>r.relowner)
            AND NOT EXISTS (SELECT FROM pg_attribute WHERE attrelid=r.oid AND attacl IS NOT NULL)"""
_LIVE = """scope=%s AND channel=%s AND pg_backend_pid()=%s
          AND %s IN (SELECT pg_listening_channels())"""


def _scope(namespace, deployment):
    if not all(isinstance(x, str) and x.strip() for x in (namespace, deployment)):
        raise ValueError("Choose a Studio and deployment.")
    return sha256(json.dumps([namespace, deployment, MODEL]).encode()).hexdigest()


def _register(pg, scope, prior):
    channel = "studio_embed_" + token_hex(16)
    key = Fernet.generate_key()
    pg.execute(_SETUP + channel)
    with pg.transaction():
        pg.execute("SELECT pg_advisory_xact_lock(hashtext(current_schema()),hashtext('studio_encoder'))")
        pg.execute("""CREATE UNLOGGED TABLE IF NOT EXISTS studio_encoder(
            scope text PRIMARY KEY, channel text NOT NULL, pid integer NOT NULL, secret bytea NOT NULL)""")
        pg.execute("REVOKE ALL ON studio_encoder FROM PUBLIC")
        if not pg.execute(_PRIVATE).fetchone():
            raise RuntimeError()
        pg.execute("""DELETE FROM studio_encoder e WHERE NOT EXISTS
            (SELECT FROM pg_stat_activity WHERE pid=e.pid AND application_name=e.channel)""")
        if prior and pg.execute("SELECT 1 FROM studio_encoder WHERE scope=%s AND channel<>%s",
                                (scope, prior)).fetchone():
            return  # A disconnected worker may reconnect, never reclaim a replacement.
        pg.execute("SELECT set_config('application_name',%s,false)", (channel,))
        pg.execute("""INSERT INTO studio_encoder VALUES(%s,%s,pg_backend_pid(),%s)
            ON CONFLICT(scope) DO UPDATE SET channel=excluded.channel,pid=excluded.pid,secret=excluded.secret""",
                   (scope, channel, key))
    return channel, Fernet(key)


def _notify(pg, target, frames, live):
    # A single transaction publishes each ordered batch, never interleaved.
    return pg.execute("""SELECT pg_notify(%s, value) FROM studio_encoder,
        unnest(%s::text[]) WITH ORDINALITY AS frame(value,i) WHERE """ + _LIVE + """
        AND pg_notification_queue_usage()<0.5 ORDER BY i""",
        (target, frames, *live)).rowcount == len(frames)


def _frames(box, kind, request, values):
    return [box.encrypt(_HEADER.pack(kind, *request, i) + value).decode("ascii")
            for i, value in enumerate(values)]


def _frame(box, payload):
    if not 0 < len(payload) < 8000:
        return
    try:
        raw = box.decrypt(payload, ttl=3)
    except (InvalidToken, ValueError):
        return
    if len(raw) < _HEADER.size:
        return
    kind, ident, caller, expiry, size, i = _HEADER.unpack_from(raw)
    if not 0 <= i < size <= _LIMIT or not 0 < expiry - time()*1000 <= 2000:
        return
    return kind, (ident, caller, expiry, size), i, raw[_HEADER.size:]


def _vector(raw):
    if not isinstance(raw, bytes) or len(raw) != 384*4:
        raise ValueError()
    if _similarity(raw, raw) < .999:
        raise ValueError()
    return raw


def _response(box, encoder, request, batch, query):
    answers = encoder.encode(batch, query=query)
    if len(answers) != len(batch) or any(row[0] != MODEL for row in answers):
        raise ValueError()
    return _frames(box, b'R', request, [_vector(row[1]) for row in answers])


def _listen(pg, scope, encoder, stop, channel, box):
    live = (scope, channel, pg.info.backend_pid, channel)
    prior, pending, texts = deque(maxlen=256), None, []
    check = 0
    while not stop.is_set():
        if pending and pending[1][2] <= time()*1000:
            pending, texts = None, []
        if monotonic() >= check:
            if not pg.execute("SELECT 1 FROM studio_encoder WHERE "+_LIVE, live).fetchone():
                return
            check = monotonic()+5
        # Exhaust the generator before sending. psycopg holds its lock while yielding.
        for hint in list(pg.notifies(timeout=.2, stop_after=1)):
            if stop.is_set():
                return
            frame = _frame(box, hint.payload) if hint.channel == channel else None
            if not frame:
                continue
            kind, request, i, raw = frame
            ident, caller, expiry, count = request
            if (kind not in (b'Q', b'D') or (kind == b'Q' and count != 1)
                    or caller != hint.pid or ident in prior or len(raw) > 4096):
                continue
            if i == 0:
                pending, texts = (kind, request), []
            if pending != (kind, request) or len(texts) != i:
                continue
            try:
                texts.append(raw.decode("utf-8"))
                if i+1 < count:
                    continue
                prior.append(ident)
                frames = _response(box, encoder, request, texts, kind == b'Q')
            except Exception:
                pending, texts = None, []
                continue  # A bad frame or failed model never reaches the logs.
            finally:
                del raw, frame
            pending, texts = None, []
            if not stop.is_set() and expiry > time()*1000:
                _notify(pg, "studio_embedded_"+str(caller), frames, live)


def serve(pool, namespace, deployment, encoder, stop):
    """Serve this deployment only. A successor registration retires this listener."""
    scope = _scope(namespace, deployment)
    if encoder.tag != MODEL:
        raise ValueError("Unsupported local model.")
    channel = None
    while not stop.is_set():
        try:
            with pool.listener() as pg:
                if stop.is_set():
                    return
                session = _register(pg, scope, channel)
                if session is None:
                    return
                channel, box = session
                try:
                    _listen(pg, scope, encoder, stop, channel, box)
                finally:
                    if not pg.closed:
                        pg.execute("DELETE FROM studio_encoder WHERE scope=%s AND channel=%s", (scope, channel))
        except Exception:
            stop.wait(.5)


@dataclass(repr=False)
class _Job:
    texts: list
    query: bool
    deadline: float
    done: Event = field(default_factory=Event)
    result: list | None = None


def _exchange(pg, scope, reply, job):
    current = pg.execute("""SELECT channel,pid,secret FROM studio_encoder WHERE scope=%s
        AND EXISTS (SELECT FROM pg_stat_activity a WHERE a.pid=studio_encoder.pid
                    AND a.application_name=studio_encoder.channel)
        AND tableoid IN (""" + _PRIVATE + ")", (scope,)).fetchone()
    if not current or job.done.is_set() or monotonic() >= job.deadline:
        return
    channel, worker, key = current
    box = Fernet(key)
    ttl = job.deadline-monotonic()
    request = (token_bytes(16), pg.info.backend_pid, int((time()+ttl)*1000), len(job.texts))
    frames = _frames(box, b'Q' if job.query else b'D', request, job.texts)
    if job.done.is_set() or monotonic() >= job.deadline:
        return
    if not _notify(pg, channel, frames, (scope, channel, pg.info.backend_pid, reply)):
        return
    results = []
    while not job.done.is_set() and (remaining := job.deadline-monotonic()) > 0:
        for hint in list(pg.notifies(timeout=remaining, stop_after=1)):
            if hint.channel != reply or hint.pid != worker:
                continue
            frame = _frame(box, hint.payload)
            if frame and frame[:3] == (b'R', request, len(results)):
                results.append((MODEL, _vector(frame[3])))
                if len(results) == request[3]:
                    return results


class Client:
    """Bound connection setup and work even when a database route is unavailable."""
    tag = MODEL
    remote = True

    def __init__(self, pool, namespace, deployment):
        self.pool, self.scope = pool, _scope(namespace, deployment)
        self._lock, self._wake = Lock(), Event()
        self._queue, self._thread, self._active = deque(), None, None
        self._closed = False

    def encode(self, texts, *, query=False):
        if not texts:
            return []
        if (len(texts) > _LIMIT or query and len(texts) != 1
                or any(not isinstance(t, str) or len(t) > 4096 for t in texts)):
            raise ValueError("Use one query or a bounded batch of descriptions.")
        raw = [t.encode("utf-8") for t in texts]
        if any(len(t) > 4096 for t in raw):
            raise ValueError("Text exceeds the local encoding limit.")
        job = _Job(raw, query, monotonic()+(_QUERY if query else _BATCH))
        with self._lock:
            if self._closed or len(self._queue) >= 4:
                raise RuntimeError("Local encoder unavailable.")
            self._queue.append(job)
            self._wake.set()
            if not self._thread:
                self._thread = Thread(target=self._run, name="studio-encoder-client", daemon=True)
                try:
                    Context().run(self._thread.start)
                except Exception:
                    self._thread = None
                    self._fail()
        if job.done.wait(max(0, job.deadline-monotonic())) and job.result is not None and not self._closed:
            return job.result
        job.done.set()
        job.texts = []
        raise RuntimeError("Local encoder unavailable.")

    def _run(self):
        try:
            with self.pool.listener() as pg:
                reply = "studio_embedded_"+str(pg.info.backend_pid)
                pg.execute(_SETUP+reply)
                if not pg.execute("SELECT to_regclass('studio_encoder')").fetchone()[0]:
                    return
                while True:
                    self._wake.wait(6)
                    with self._lock:
                        if self._closed or not self._queue:
                            self._thread = None
                            return
                        self._active = job = self._queue.popleft()
                        if not self._queue:
                            self._wake.clear()
                    if not job.done.is_set() and job.deadline > monotonic():
                        job.result = _exchange(pg, self.scope, reply, job)
                    job.done.set()
                    with self._lock:
                        self._active = None
                    del job
        except Exception:
            pass
        finally:
            with self._lock:
                if self._thread is current_thread():
                    self._thread = None
                    self._fail()

    def _fail(self):
        if self._active:
            self._active.done.set()
            self._active = None
        while self._queue:
            self._queue.popleft().done.set()

    def close(self):
        with self._lock:
            self._closed = True
            self._fail()
            self._wake.set()
