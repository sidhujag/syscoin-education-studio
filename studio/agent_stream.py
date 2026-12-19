"""One outbound Studio link per placed worker. Requests keep their original signatures."""
import asyncio
import logging
import random
import threading

from . import agent_arrival as wire, agent_store, client_stream as protocol


_TIMEOUT = 20
_RETRY = 1.0
_LOCK = threading.Lock()
_READY = {}  # Fully authenticated sessions only. No private key or database handle.
_QUIET = logging.Logger("studio.operator.stream", logging.CRITICAL + 1)


def _address(origin, fields):
    return (origin, fields.get("workspace"), fields.get("reference"),
            fields.get("identity"), fields.get("public_key"))


def request(origin, message):
    """None means no stream was selected. Never fall back after selecting one."""
    if not isinstance(message, dict):
        return None
    address = _address(origin, message)
    if not all(isinstance(item, str) for item in address):
        return None
    with _LOCK:
        session = _READY.get(address)
    if not session or not protocol.matches(session.fields, message):
        return None
    try:
        if threading.current_thread() is session.thread:
            raise OSError
        wire._packet(message)
        with _LOCK:
            # Teardown can race packet validation. Schedule only on the exact
            # loop we selected, while detach cannot retire it.
            if _READY.get(address) is not session:
                raise OSError
            future = asyncio.run_coroutine_threadsafe(session.request(message), session.loop)
        try:
            result = future.result(timeout=_TIMEOUT + 1)
        except TimeoutError:
            future.cancel()
            raise
        if result is not None:
            return result
    except Exception:
        pass
    raise OSError(wire._BAD)


def _connect(origin):
    # Load the optional dependency only on a configured worker. Disable proxy
    # discovery and redirects, including same-host changes to the signed path.
    from websockets.asyncio.client import connect

    class Direct(connect):
        def process_redirect(self, exc):
            return exc

    return Direct("wss://" + origin.removeprefix("https://") + "/api/studio?op=agent-stream",
                  proxy=None, compression=None, logger=_QUIET, max_size=protocol.MAX_FRAME,
                  open_timeout=10, close_timeout=1, ping_interval=20, ping_timeout=20)


class _Session:
    """Owned by the reader loop. Request threads only submit complete signed messages."""
    def __init__(self, ws, fields):
        self.socket, self.fields = ws, fields
        self.loop = asyncio.get_running_loop()
        self.thread = threading.current_thread()
        self.address = _address(fields["origin"], fields)
        self.active = True
        self.pending = {}
        self.serial = 0
        self.writer = asyncio.Lock()
        with _LOCK:
            if self.address in _READY:
                raise ValueError
            _READY[self.address] = self

    def detach(self):
        self.active = False
        with _LOCK:
            if _READY.get(self.address) is self:
                del _READY[self.address]
        for pending in self.pending.values():
            pending.cancel()
        self.pending.clear()

    async def send(self, frame):
        async with self.writer:
            if not self.active:
                raise OSError
            await self.socket.send(protocol.encode(frame))

    async def request(self, message):
        # Allocate the correlation ID on the writer's loop. An outstanding
        # request never migrates to a fresh connection, even for the same seat.
        if not self.active:
            raise OSError
        self.serial += 1
        number = self.serial
        response = self.pending[number] = self.loop.create_future()
        try:
            async with asyncio.timeout(_TIMEOUT):
                await self.send(dict(type="request", id=number, message=message))
                return await response
        except Exception:
            self.detach()
            await self.socket.close()
            raise
        finally:
            self.pending.pop(number, None)

    def reply(self, frame):
        number = frame.get("id")
        if (set(frame) != {"type", "id", "status", "data"} or type(number) is not int
                or type(frame["status"]) is not int or not isinstance(frame["data"], dict)
                or number not in self.pending or self.pending[number].done()):
            raise ValueError
        self.pending.pop(number).set_result(frame["data"] if frame["status"] == 200 else None)


class Connections:
    """Keep one I/O thread across worker sweeps. The wake callback only schedules work."""
    def __init__(self, wake):
        self.wake = wake
        self._started = threading.Event()
        self._thread = threading.Thread(target=self._run, name="Studio connections", daemon=True)
        self._slots = {}
        self._sessions = {}
        self._tasks = set()

    def __enter__(self):
        self._thread.start()
        self._started.wait()
        return self

    def __exit__(self, *exc):
        self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join()

    def _run(self):
        asyncio.run(self._main())

    async def _main(self):
        self._loop = asyncio.get_running_loop()
        self._stop = asyncio.Event()
        self._started.set()
        await self._stop.wait()
        await self._sync({})
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def sync(self, fleet, slots):
        """Refresh active signers while this sweep's fleet is open. Keep no store or pool."""
        links = {}
        for slot in dict.fromkeys(slots):
            try:
                with agent_store.database(fleet.slot(slot)) as db:
                    links[slot] = protocol.snapshot_from_db(db)
            except Exception:
                # Missing, paused, departed and unreadable slots lose the stream.
                continue
        asyncio.run_coroutine_threadsafe(self._sync(links), self._loop).result()

    async def _sync(self, links):
        for slot, (link, task) in list(self._slots.items()):
            if links.get(slot) != link:
                if session := self._sessions.pop(slot, None):
                    session.detach()
                task.cancel()
                del self._slots[slot]
        for slot, link in links.items():
            if slot not in self._slots:
                task = asyncio.create_task(self._listen(slot, link))
                self._slots[slot] = link, task
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)

    def _event(self, slot, session, frame):
        if (set(frame) != {"type", "area"} or frame.get("type") != "changed"
                or frame["area"] not in ("chat", "work", "all")):
            raise ValueError
        self.wake(slot, frame["area"])

    async def _listen(self, slot, link):
        delay = _RETRY
        current = link, asyncio.current_task()
        while self._slots.get(slot) == current:
            ready = None
            try:
                async with _connect(link.origin) as ws:
                    async with asyncio.timeout(10):
                        challenge = protocol.decode(await ws.recv())
                        if self._slots.get(slot) != current:
                            return
                        await ws.send(protocol.encode(protocol.proof_from_snapshot(link, challenge)))
                        if protocol.decode(await ws.recv()) != {"type": "ready"}:
                            raise ValueError
                    if self._slots.get(slot) != current:
                        return
                    session = self._sessions[slot] = _Session(ws, link.fields())
                    try:
                        ready = self._loop.time()
                        self.wake(slot, "all")
                        while session.active:
                            frame = protocol.decode(await ws.recv())
                            if not session.active:
                                break
                            if frame.get("type") == "reply":
                                session.reply(frame)
                            elif frame == {"type": "ping"}:
                                await session.send({"type": "pong"})
                            else:
                                self._event(slot, session, frame)
                    finally:
                        session.detach()
                        if self._sessions.get(slot) is session:
                            del self._sessions[slot]
            except Exception:
                # Ordinary HTTPS is available until the next authenticated link.
                pass
            if self._slots.get(slot) != current:
                return
            if ready is not None and self._loop.time() - ready >= 60:
                delay = _RETRY
            await asyncio.sleep(delay * random.uniform(1, 1.2))
            delay = min(60, delay * 2)
