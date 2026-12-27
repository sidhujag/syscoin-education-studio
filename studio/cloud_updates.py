"""Post-commit refresh hints. Only authenticated reads return Studio content."""
import asyncio
from concurrent.futures import Future
from contextlib import asynccontextmanager
import hmac
import re
from threading import Lock, Thread
from time import monotonic


_AREAS = ("chat", "work", "all")
_MAX_CLIENTS = 1024
_HINT_BATCH = 120
_HINT_TOKEN = re.compile(r"[0-9a-f]{32}")
_lock = Lock()
_hubs = {}


def _token(namespace, value):
    return hmac.digest(namespace.encode(), value.encode(), "sha256")[:16].hex()


def _topic(namespace):
    return "studio_" + _token(namespace, "updates")


def _target(namespace, member, area):
    who = "owner" if member is None else "member:" + member
    return _token(namespace, area + ":" + who)


def hint_tokens(payload):
    """Decode a bounded group of exact opaque targets, never an audience wildcard."""
    if not isinstance(payload,str) or len(payload)>33*_HINT_BATCH-1:
        return ()
    tokens=payload.split("\n")
    return tokens if all(_HINT_TOKEN.fullmatch(token) for token in tokens) else ()


def publish(pg, namespace, owner, members):
    """Use the existing workspace transaction. A failed hint can be discarded."""
    try:
        if not isinstance(namespace, str) or not namespace:
            return
        targets = [_target(namespace, member, area) for member, area in members.items()
                   if isinstance(member, str) and member and area in _AREAS]
        if owner in _AREAS:
            targets.append(_target(namespace, None, owner))
        if not targets:
            return
        # Preserve every exact target, but avoid a server notification for
        # each currently placed recipient of one public Board change.
        payloads=["\n".join(targets[i:i+_HINT_BATCH]) for i in range(0,len(targets),_HINT_BATCH)]
        # An idle, non-autocommit connection needs an outer transaction before
        # transaction() creates a savepoint. Workspace writes already have one.
        if not pg.autocommit and not pg.info.transaction_status:
            pg.execute("SELECT 1")
        # Leave headroom in the server notification queue. A completely full
        # queue can fail the outer COMMIT, too late for a savepoint to help.
        with pg.transaction():
            pg.execute("""SELECT pg_notify(%s, target) FROM unnest(%s::text[]) AS hints(target)
                       WHERE pg_notification_queue_usage() < 0.5""", (_topic(namespace), payloads))
    except Exception:
        # LISTEN/NOTIFY may be unavailable. The normal snapshot remains authoritative.
        pass


class _Updates:
    """One slot and at most one outstanding wakeup on the subscriber's loop."""
    def __init__(self, namespace, member):
        self.loop = asyncio.get_running_loop()
        self.areas = {_target(namespace, member, a): a for a in _AREAS}
        self.started = asyncio.Event()
        self.changed = asyncio.Event()
        self.lost = False
        self.pending = None

    def wake(self, event):
        try:
            self.loop.call_soon_threadsafe(event.set)
        except RuntimeError:
            self.lost = True  # its event loop has closed

    def offer(self, payload):
        area = self.areas.get(payload)
        if area:
            if self.pending is None:
                self.pending = area
                self.wake(self.changed)
            elif self.pending != area:
                self.pending = "all"

    def fail(self):
        if self.lost:
            return
        self.lost = True
        self.wake(self.started)
        self.wake(self.changed)

    async def get(self):
        while True:
            await self.changed.wait()
            with _lock:
                if self.lost:
                    raise ConnectionError("Studio updates disconnected.")
                self.changed.clear()
                if self.pending:
                    area, self.pending = self.pending, None
                    return area


class _Hub:
    """One unpooled PostgreSQL listener shared by threads and event loops."""
    def __init__(self, pool, topic):
        self.pool, self.topic = pool, topic
        self.clients = set()
        self.targets = {}
        self.next_sweep = 0
        self.ready = False
        self.closed = Future()

    # Membership and delivery share _lock. Each subscription has exactly
    # three opaque targets; two tabs for one identity share those buckets.
    def add(self, client):
        if len(self.clients) >= _MAX_CLIENTS:
            self.prune()
            if len(self.clients) >= _MAX_CLIENTS:
                raise ConnectionError("Studio updates busy.")
        self.clients.add(client)
        for token in client.areas:
            self.targets.setdefault(token, set()).add(client)
        if self.ready:
            client.started.set()

    def remove(self, client):
        if client not in self.clients:
            return
        self.clients.remove(client)
        for token in client.areas:
            group = self.targets[token]
            group.remove(client)
            if not group:
                del self.targets[token]
        client.fail()

    def prune(self):
        # A runtime may destroy an event loop without running the socket's
        # finally block. Sweep by time, not for each batch of notifications.
        self.next_sweep = monotonic() + 0.5
        for client in tuple(self.clients):
            if client.lost or client.loop.is_closed():
                self.remove(client)

    def deliver(self, payload):
        for token in hint_tokens(payload):
            for client in tuple(self.targets.get(token, ())):
                if not client.lost and not client.loop.is_closed():
                    client.offer(token)
                    if not client.lost:
                        continue
                self.remove(client)

    def run(self):
        try:
            with self.pool.listener() as pg:
                # The runtime can freeze without running any disconnect handler.
                # Bound the server-side lifetime even then. The 30s channel
                # check below keeps this dedicated session alive during use.
                pg.execute("SET idle_session_timeout = '90s'")
                # Only the fixed prefix and lowercase hex digest enter this identifier.
                pg.execute("LISTEN " + self.topic)
                check = 0
                while True:
                    if monotonic() >= check:
                        # A transaction proxy can silently lose LISTEN on session change.
                        if not pg.execute("SELECT %s IN (SELECT pg_listening_channels())",
                                          (self.topic,)).fetchone()[0]:
                            raise ConnectionError()
                        check = monotonic() + 30
                    with _lock:
                        if monotonic() >= self.next_sweep:
                            self.prune()
                        if not self.clients:
                            return
                        if not self.ready:
                            self.ready = True
                            for client in self.clients:
                                client.wake(client.started)
                    for hint in pg.notifies(timeout=0.25):
                        if hint.channel == self.topic:
                            with _lock:
                                self.deliver(hint.payload)
                                if not self.clients:
                                    return
        except Exception:
            pass
        finally:
            with _lock:
                del _hubs[id(self.pool), self.topic]
                for client in tuple(self.clients):
                    self.remove(client)
            self.closed.set_result(None)


async def _subscribe(pool, topic, client):
    key = id(pool), topic
    while True:
        with _lock:
            hub = _hubs.get(key)
            if hub is None:
                hub = _Hub(pool, topic)
                Thread(target=hub.run, name="studio-updates", daemon=True).start()
                _hubs[key] = hub
            elif not hub.clients:
                # The last subscriber left. Wait for its socket to close.
                closed = hub.closed
                hub = None
            if hub is not None:
                hub.add(client)
                return hub
        await asyncio.shield(asyncio.wrap_future(closed))


@asynccontextmanager
async def listen(service, member):
    """Subscribe before taking the initial snapshot, including after reconnection."""
    namespace = service.swarm.db_path.record_namespace
    if (not isinstance(namespace, str) or not namespace
            or member is not None and (not isinstance(member, str) or not member)):
        raise ConnectionError("Studio updates unavailable.")
    client = _Updates(namespace, member)
    hub = None
    try:
        try:
            async with asyncio.timeout(10):
                hub = await _subscribe(service.pool, _topic(namespace), client)
                await client.started.wait()
        except (TimeoutError, RuntimeError):
            raise ConnectionError("Studio updates unavailable.") from None
        if client.lost:
            raise ConnectionError("Studio updates unavailable.")
        yield client
    finally:
        if hub is not None:
            with _lock:
                hub.remove(client)
                last = not hub.clients and hub.ready
            if last:
                # Release the socket before an idle function can be suspended.
                # A transport outage must not hold the client open indefinitely.
                try:
                    async with asyncio.timeout(1):
                        await asyncio.shield(asyncio.wrap_future(hub.closed))
                except TimeoutError:
                    pass
