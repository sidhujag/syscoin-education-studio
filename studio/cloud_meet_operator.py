"""Run the ordinary Meet watcher over one operator-restricted SSH command."""
import asyncio
from contextlib import asynccontextmanager
import json
import struct
import time

from . import cloud_operator_live, cloud_ssh

# Match ops/meet/command.py. Only the host may open media streams.
_HEADER = struct.Struct("!cII")
_LIMITS = {b"L": 4096, b"R": 2_000_000, b"O": 0, b"D": 65536, b"C": 0}
_MAX_STREAMS = 3 * 42 + 1  # audio, presentation and optional visuals per slot, plus an idle challenge


class _Bridge:
    """Lease stream for _probe/_keepalive and a synchronous Attendee facade for the watcher."""
    supports_roster = True
    supports_presentations = True

    def __init__(self, proc, port):
        self.proc = proc
        self.port = port
        self.loop = asyncio.get_running_loop()
        self.closed = asyncio.Event()
        self.stdin = self
        self.stdout = asyncio.StreamReader(limit=4096)
        self.pending = True  # first lease grant
        self.sequence = 0
        self.requests = {}
        self.streams = {}

    def _send(self, kind, ident, data=b""):
        if self.closed.is_set():
            raise OSError()
        self.proc.stdin.write(_HEADER.pack(kind, ident, len(data)) + data)

    async def drain(self):
        await self.proc.stdin.drain()

    def write(self, line):
        if self.pending or len(line) > 160:
            raise OSError()
        self.pending = True
        self._send(b"L", 0, line)

    async def wait_closed(self):
        await self.closed.wait()

    def __call__(self, path, body=None, *, timeout=None):
        # Only called from the watcher's existing synchronous I/O threads.
        timeout = timeout or 4
        payload = json.dumps([path, body, timeout]).encode()
        if self.closed.is_set() or len(payload) > 8192:
            raise OSError()
        call = asyncio.run_coroutine_threadsafe(self.request(payload, time.monotonic() + timeout), self.loop)
        try:
            data = call.result(timeout)
            if data:
                return json.loads(data)
        except Exception:
            call.cancel()
        raise OSError("Participant request unavailable.")

    async def request(self, payload, deadline):
        if time.monotonic() >= deadline or len(self.requests) >= 16:
            raise OSError()
        self.sequence += 1
        ident = self.sequence
        reply = self.requests[ident] = self.loop.create_future()
        try:
            self._send(b"Q", ident, payload)
            await self.drain()
            return await reply
        finally:
            self.requests.pop(ident, None)

    async def _outgoing(self, ident, source, client):
        try:
            while data := await source.read(65536):
                self._send(b"D", ident, data)
                await self.drain()
        except OSError:
            pass
        finally:
            self.streams.pop(ident, None)
            client.close()
            if not self.closed.is_set():
                try:
                    self._send(b"C", ident)
                except OSError:
                    self.closed.set()

    async def receive(self):
        reader = self.proc.stdout
        try:
            while True:
                kind, ident, size = _HEADER.unpack(await reader.readexactly(_HEADER.size))
                if size > _LIMITS.get(kind, -1) or (kind == b"L") != (ident == 0):
                    return
                data = await reader.readexactly(size)
                if kind == b"L":
                    if not self.pending or data.count(b"\n") != 1 or not data.endswith(b"\n"):
                        return
                    self.pending = False
                    self.stdout.feed_data(data)
                elif kind == b"R":
                    reply = self.requests.get(ident)
                    if reply and not reply.done():
                        reply.set_result(data)
                elif kind == b"O":
                    if ident in self.streams or len(self.streams) >= _MAX_STREAMS:
                        return
                    source, client = await asyncio.open_connection("127.0.0.1", self.port)
                    self.streams[ident] = (client, asyncio.create_task(self._outgoing(ident, source, client)))
                elif stream := self.streams.get(ident):
                    client = stream[0]
                    if kind == b"C":
                        client.close()
                    else:
                        try:
                            client.write(data)
                            await asyncio.wait_for(client.drain(), 2)
                        except (OSError, asyncio.TimeoutError):
                            client.close()
        finally:
            self.closed.set()
            self.stdout.feed_eof()
            for reply in self.requests.values():
                if not reply.done():
                    reply.set_result(b"")
            tasks = []
            for client, task in self.streams.values():
                client.close()
                task.cancel()
                tasks.append(task)
            await asyncio.gather(*tasks, return_exceptions=True)


@asynccontextmanager
async def bridge(route, port):
    async with cloud_operator_live.connection(route) as conn:
        async with conn.create_process("studio-meet", request_pty=False, stderr=cloud_ssh._library().DEVNULL) as proc:
            link = _Bridge(proc, port)
            task = asyncio.create_task(link.receive())
            try:
                yield link
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
