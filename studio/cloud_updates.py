"""Post-commit refresh hints. Only authenticated reads return Studio content."""
import asyncio
from concurrent.futures import Future
from contextlib import asynccontextmanager
import hmac
from threading import Lock, Thread
from time import monotonic


_AREAS = ("chat", "work", "all")
_MAX_CLIENTS = 1024
_lock = Lock()
_hubs = {}


def _token(namespace, value):
    return hmac.digest(namespace.encode(), value.encode(), "sha256")[:16].hex()


def _topic(namespace):
    return "studio_" + _token(namespace, "updates")


def _target(namespace, member, area):
    who = "owner" if member is None else "member:" + member
    return _token(namespace, area + ":" + who)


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
        # An idle, non-autocommit connection needs an outer transaction before
        # transaction() creates a savepoint. Workspace writes already have one.
        if not pg.autocommit and not pg.info.transaction_status:
            pg.execute("SELECT 1")
        # Leave headroom in the server notification queue. A completely full
        # queue can fail the outer COMMIT, too late for a savepoint to help.
        with pg.transaction():
            pg.execute("""SELECT pg_notify(%s, target) FROM unnest(%s::text[]) AS hints(target)
                       WHERE pg_notification_queue_usage() < 0.5""", (_topic(namespace), targets))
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
        self.ready = False
        self.closed = Future()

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
                        self.clients = {c for c in self.clients if not c.loop.is_closed()}
                        if not self.clients:
                            return
                        if not self.ready:
                            self.ready = True
                            for client in self.clients:
                                client.wake(client.started)
                    for hint in pg.notifies(timeout=0.25):
                        if hint.channel == self.topic:
                            with _lock:
                                for client in self.clients:
                                    client.offer(hint.payload)
        except Exception:
            pass
        finally:
            with _lock:
                del _hubs[id(self.pool), self.topic]
                for client in self.clients:
                    client.fail()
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
                if len(hub.clients) >= _MAX_CLIENTS:
                    raise ConnectionError("Studio updates busy.")
                hub.clients.add(client)
                if hub.ready:
                    client.started.set()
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
                hub.clients.discard(client)
                last = not hub.clients and hub.ready
                client.fail()
            if last:
                # Release the socket before an idle function can be suspended.
                # A transport outage must not hold the client open indefinitely.
                try:
                    async with asyncio.timeout(1):
                        await asyncio.shield(asyncio.wrap_future(hub.closed))
                except TimeoutError:
                    pass
