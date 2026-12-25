"""One optional private WebRTC negotiation on an authenticated worker stream.

The normal Live endpoints still verify the ticket, challenges and SDP. Only
signalling travels here. A dropped channel is never a confirmed refusal.
"""
import asyncio
from contextlib import asynccontextmanager, suppress
from secrets import token_hex

from . import agent_arrival as wire, client_live, client_stream


LIMIT = client_live.MAX_FRAME
_TIMEOUT = 20
_MAX_RINGS = 1024
_INVALID = "Check the private voice connection."
_TYPES = ("ring", "voice")
_TERMINAL = ("private", "error")


def encode(frame):
    if isinstance(frame, dict) and frame.get("type") in _TYPES:
        return wire._packet(frame, LIMIT).decode()
    return client_stream.encode(frame)


def decode(raw, *, limit=client_stream.MAX_FRAME):
    """The larger SDP allowance never applies to ordinary mail or replies."""
    limit = min(limit, LIMIT)
    if isinstance(raw, str) and len(raw) <= limit and len(raw.encode()) <= limit:
        return client_stream.decode(raw, limit=limit)
    frame = client_stream.decode(raw, limit=LIMIT)
    if frame.get("type") not in _TYPES:
        raise ValueError(_INVALID)
    return frame


def _check(frame, worker):
    """Exclude Meet, media streams and arbitrary commands from this channel."""
    if not isinstance(frame, dict):
        raise ValueError(_INVALID)
    kind = frame.get("type")
    if worker:
        if kind == "ready" and set(frame) == {"type","nonce","displays"} and frame["displays"] is True:
            return
        if kind in ("ready", "dispatch", "background") and set(frame) == {"type", "nonce"}:
            return
        if kind == "recall" and set(frame) == {"type", "ids"}:
            return
        if kind == "private" and set(frame)-{"sources"} == {"type", "id", "sdp", "voice_transport"} and frame["voice_transport"]=="worker_relay":
            return
        if (kind == "error" and set(frame) == {"type", "status"}
                and frame["status"] in ("refused", "unknown")):
            return
    elif kind == "open":
        packet = frame.get("packet")
        if (set(frame) == {"type", "authorization", "packet"} and isinstance(packet, dict)
                and packet.get("type") == "private" and set(packet) == {"type", "session", "sdp", "turn"}):
            return
    elif kind in ("dispatch", "recall", "background") and set(frame) == {"type", "authorization"}:
        return
    raise ValueError(_INVALID)


class _Channel:
    def __init__(self, router, key, worker):
        self.router, self.key, self.worker = router, key, worker
        self.queue = asyncio.Queue(maxsize=2)
        self.task = self.timer = None

    async def receive(self):
        if self.queue.empty() and self.router.current is not self:
            raise ConnectionError(_INVALID)
        item = await self.queue.get()
        if item is None:
            raise ConnectionError(_INVALID)
        return item

    async def send(self, frame):
        if self.router.current is not self:
            raise ConnectionError(_INVALID)
        _check(frame, self.worker)
        message = dict(type="voice", id=self.key, frame=frame)
        wire._packet(message, LIMIT)
        # The remote end can receive a terminal packet and ring again before
        # the local writer finishes draining the first one.
        if frame["type"] in _TERMINAL:
            self.stop()
            # Negotiation has finished. A worker hosting its own WebRTC
            # peer may now stay on the call, within its signed lease.
            if self.timer and frame["type"] == "private":
                self.timer.reschedule(asyncio.get_running_loop().time()+client_live.LENGTH)
        await self.router.send(message)

    def stop(self, *, discard=False):
        if self.router.current is self:
            self.router.current = None
            if discard:
                while not self.queue.empty():
                    self.queue.get_nowait()
            if self.queue.empty():
                self.queue.put_nowait(None)

    async def close(self):
        if self.router.current is self:
            self.stop(discard=True)
            with suppress(Exception):
                async with asyncio.timeout(.5):
                    await self.router.send(dict(type="voice", id=self.key, frame={"type":"close"}))


class Router:
    """The stream reader calls message synchronously and remains available for mail."""
    def __init__(self, send, handler=None):
        self.send, self.handler = send, handler
        self.current = None
        self.seen, self.tasks = set(), set()
        self.closed = True
        self.renew_requested = False
        self.drained = asyncio.Event()

    @property
    def exhausted(self):
        return len(self.seen) >= _MAX_RINGS

    def _drain(self):
        if self.renew_requested and self.current is None and not self.tasks:
            self.drained.set()

    def _done(self, task):
        self.tasks.discard(task)
        self._drain()

    async def __aenter__(self):
        self.closed = False
        return self

    async def __aexit__(self, *exc):
        self.closed = True
        for task in self.tasks:
            task.cancel()
        if self.current:
            await self.current.close()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()

    @asynccontextmanager
    async def open(self):
        key = token_hex(16)
        if self.closed or self.current or key in self.seen or self.exhausted:
            raise ConnectionError(_INVALID)
        self.seen.add(key)
        channel = self.current = _Channel(self, key, False)
        try:
            async with asyncio.timeout(_TIMEOUT):
                await self.send(dict(type="ring", id=channel.key))
                yield channel.receive, channel.send
        finally:
            await channel.close()

    async def _answer(self, channel):
        try:
            async with asyncio.timeout(_TIMEOUT) as channel.timer:
                await self.handler(channel.receive, channel.send)
        except Exception:
            # Never log a worker exception or infer whether it spent a ticket.
            pass
        finally:
            await channel.close()

    def message(self, frame):
        if isinstance(frame,dict) and frame.get("type")=="renew":
            if self.closed or not self.handler or frame!={"type":"renew"}:
                raise ValueError(_INVALID)
            # Only the authenticated server requests renewal, after the last
            # claimed ticket's terminal receipt. The worker owns media drain.
            self.renew_requested=True
            self._drain()
            return True
        if not isinstance(frame, dict) or frame.get("type") not in _TYPES:
            return False
        key = frame.get("id")
        if self.closed or not wire._hex(key, 32):
            raise ValueError(_INVALID)
        if frame["type"] == "ring":
            if not self.handler or set(frame) != {"type", "id"}:
                raise ValueError(_INVALID)
            if key in self.seen:
                return True
            if self.current or self.renew_requested or self.exhausted or len(self.tasks) >= 2:
                raise ValueError(_INVALID)
            self.seen.add(key)
            channel = self.current = _Channel(self, key, True)
            channel.task = asyncio.create_task(self._answer(channel))
            self.tasks.add(channel.task)
            channel.task.add_done_callback(self._done)
            return True
        if set(frame) != {"type", "id", "frame"}:
            raise ValueError(_INVALID)
        wire._packet(frame, LIMIT)
        channel = self.current
        if not channel or channel.key != key:
            return True  # A late frame cannot enter a later negotiation.
        data = frame["frame"]
        if data == {"type":"close"}:
            channel.stop(discard=True)
            if channel.task:
                channel.task.cancel()
            return True
        _check(data, not channel.worker)
        if channel.queue.full():
            raise ValueError(_INVALID)
        channel.queue.put_nowait(data)
        if data["type"] in _TERMINAL:
            channel.stop()
        return True
