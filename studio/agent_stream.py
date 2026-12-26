"""One outbound Studio link per placed worker. Requests keep their original signatures."""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import partial
import logging
import random
import threading
import time

from . import agent_arrival as wire, agent_store, client_ring, client_stream as protocol


_TIMEOUT = 20
_RETRY = 1.0
_MAIL_AGE = 2.0
_MAIL_ADMISSION_TIMEOUT = 10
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
        if not session or session.retiring or not protocol.matches(session.fields, message):
            return None
        session.invalidate()
        session.busy += 1
    try:
        if threading.current_thread() is session.thread:
            raise OSError
        try:
            wire._packet(message)
        except ValueError:
            raise wire.ResponseRejected(wire._BAD) from None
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
    except wire.ResponseRejected:
        raise
    except Exception:
        pass
    finally:
        with _LOCK:
            session.busy -= 1
    raise OSError(wire._BAD)


@asynccontextmanager
async def _display(worker, origin, action):
    link = protocol.snapshot(worker, origin)
    async with _connect(link.origin) as ws:
        async def receive():
            return protocol.decode(await asyncio.wait_for(ws.recv(), 10))

        proof = protocol.proof_from_snapshot(link, await receive(), capabilities=[action])
        await ws.send(protocol.encode(proof))
        yield link, ws, receive


async def screen_request(worker, origin=""):
    """Read the live request after call setup, without starting a capture."""
    async with _display(worker, origin, "screen-request") as (_, _, receive):
        offer = await receive()
    if not offer:
        return None
    if (set(offer) != {"scope", "audience"} or not wire._hex(offer["scope"], 48)
            or offer["audience"] not in ("private", "meeting")):
        raise ValueError("Check the current screen request.")
    return offer


@asynccontextmanager
async def screen(worker, scope, audience, origin=""):
    """Send only the frames chosen for the active call. The stream cannot open any apps."""
    from base64 import b64encode
    from . import client_media
    if not wire._hex(scope, 48) or audience not in ("private", "meeting"):
        raise ValueError("Use the active screen reference and its audience.")
    async with _display(worker, origin, "screen") as (link, ws, receive):
        if await receive() != {"type": "screen", "audience": audience, "scope": scope}:
            raise ValueError("The active screen or audience changed.")

        active = ready = True

        async def send(frame: bytes) -> None:
            nonlocal ready
            if not active or not ready:
                raise ValueError("Wait for confirmation or reopen the current screen request.")
            if (not isinstance(frame, bytes) or len(frame) > protocol.SCREEN_BYTES
                    or not client_media._jpeg(b64encode(frame).decode("ascii"))):
                raise ValueError("Send a 1280 by 720 baseline JPEG within the screen limit.")
            # One outstanding frame. A lost acknowledgment or a closed
            # stream never admits another frame under the previous offer.
            ready = False
            current = protocol.snapshot(worker, link.origin)
            if current.epoch != link.epoch or current.fields() != link.fields():
                raise ValueError("This worker connection changed.")
            await ws.send(frame)
            if await receive() != {"type": "accepted"}:
                raise ValueError("The screen is no longer active.")
            ready = True

        try:
            yield send
        finally:
            active = False


def _connect(origin):
    # Load the optional dependency only on a configured worker. Disable proxy
    # discovery and redirects, including same-host changes to the signed path.
    from websockets.asyncio.client import connect

    class Direct(connect):
        def process_redirect(self, exc):
            return exc

    return Direct("wss://" + origin.removeprefix("https://") + "/api/studio?op=agent-stream",
                  proxy=None, compression=None, logger=_QUIET, max_size=client_ring.LIMIT,
                  open_timeout=10, close_timeout=1, ping_interval=20, ping_timeout=20)


def _connect_mailbox(key):
    from websockets.asyncio.client import connect

    class Direct(connect):
        def process_redirect(self,exc):
            return exc

    # Provider-owned outbound connection; no public listener or shared key.
    return Direct("wss://ws.agentmail.to/v0",additional_headers={"Authorization":"Bearer "+key},
                  proxy=None,compression=None,logger=_QUIET,max_size=65536,
                  open_timeout=10,close_timeout=1,ping_interval=20,ping_timeout=20)


async def _mailbox_read(socket,inbox,wake):
    """Provider payload is only a hint. Do not retain/forward its contents."""
    import json
    await socket.send(json.dumps(dict(type="subscribe",inbox_ids=[inbox],event_types=["message.received"])))
    async with asyncio.timeout(10):
        packet=json.loads(await socket.recv())
        if (packet.get("type")!="subscribed" or packet.get("inbox_ids")!=[inbox]
                or packet.get("pod_ids") or packet.get("event_types") not in (None,["message.received"])):
            raise ValueError("Check mailbox subscription.")
    wake()
    while True:
        packet=json.loads(await socket.recv())
        if packet.get("type")=="error":
            raise ValueError("Check mailbox subscription.")
        if (packet.get("type")=="event" and packet.get("event_type")=="message.received"
                and isinstance(packet.get("message"),dict) and packet["message"].get("inbox_id")==inbox):
            wake()
        packet=None


@dataclass(frozen=True, slots=True, repr=False)
class Mail:
    """A single signed inbox view. Never retain the agent, store, or private key."""
    inbox: dict
    context: dict | None
    serial: int
    epoch: int
    _session: "_Session"
    _revision: int
    _deadline: float
    _content: str

    def current(self, db=None):
        """Use the existing transaction at selection and before dispatch."""
        try:
            # Frozen dataclass fields still contain mutable JSON containers.
            if agent_store.digest([self.inbox, self.context]) != self._content:
                return False
            if db is not None:
                link = protocol.snapshot_from_db(db)
                if (link.serial != self.serial or link.epoch != self.epoch
                        or link.fields() != self._session.fields):
                    return False
        except Exception:
            return False
        with _LOCK:
            return (self._session.active and not self._session.retiring and self._revision == self._session.revision
                    and time.monotonic() < self._deadline)


class _Session:
    """Owned by the reader loop. Request threads only submit complete signed messages."""
    def __init__(self, ws, link, proof):
        self.socket, self.fields = ws, link.fields()
        self.proof, self.epoch = proof, link.epoch
        self.loop = asyncio.get_running_loop()
        self.thread = threading.current_thread()
        self.address = _address(link.origin, self.fields)
        self.active = True
        self.retiring = False
        self.pending = {}
        self.serial = 0
        self.sequence = self.revision = self.busy = 0
        self.mail = self.mail_serial = self.expiry = None
        self.writer = asyncio.Lock()
        self.context_changed=asyncio.Event()  # Same authenticated actor event stream.
        with _LOCK:
            if self.address in _READY:
                raise ValueError
            _READY[self.address] = self

    def invalidate(self):
        # Called under _LOCK by the reader or a synchronous request thread.
        self.revision += 1
        self.mail = self.mail_serial = None

    def expire(self, revision):
        with _LOCK:
            if self.revision == revision:
                self.invalidate()

    def changed(self, frame):
        with _LOCK:
            self.invalidate()
            revision, busy = self.revision, self.busy
        if self.expiry:
            self.expiry.cancel()
        if "inbox" not in frame:
            return
        data = protocol.verify_inbox(self.proof, frame, after=self.sequence)
        self.sequence = data["sequence"]
        # The signed source clock is expressed in whole seconds. Never give
        # a delayed packet another full lifetime just because it arrived now.
        ttl = min(_MAIL_AGE, data["issued"] + 1 + _MAIL_AGE - time.time())
        if ttl <= 0 or busy or self.pending:
            return
        content = agent_store.digest([data["poll"], data["context"]])
        with _LOCK:
            if not self.active or self.retiring or self.revision != revision:
                return
            self.mail_serial = data["serial"]
            self.mail = Mail(data["poll"], data["context"], data["serial"], self.epoch,
                             self, revision, time.monotonic() + ttl, content)
        self.expiry = self.loop.call_later(ttl, self.expire, revision)

    def detach(self):
        if self.expiry:
            self.expiry.cancel()
        with _LOCK:
            self.active = False
            self.invalidate()
            if _READY.get(self.address) is self:
                del _READY[self.address]
        for pending in self.pending.values():
            pending.cancel()
        self.pending.clear()

    async def send(self, frame):
        async with self.writer:
            if not self.active:
                raise OSError
            await self.socket.send(client_ring.encode(frame))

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
        except wire.ResponseRejected:
            raise
        except Exception:
            self.detach()
            await self.socket.close()
            raise
        finally:
            self.pending.pop(number, None)

    def reply(self, frame):
        number = frame.get("id")
        pending=self.pending.get(number) if type(number) is int else None
        if (set(frame) != {"type", "id", "status", "data"} or type(frame["status"]) is not int
                or not isinstance(frame["data"], dict) or pending is None or pending.done()):
            if pending is not None and not pending.done():
                self.pending.pop(number).set_exception(wire.ResponseRejected(wire._BAD))
            raise ValueError
        self.pending.pop(number)
        if frame["status"]!=200 and not wire._temporary_status(frame["status"]):
            rejected = wire.SequenceRejected if wire.sequence_rejected(frame["status"],frame["data"]) else wire.ResponseRejected
            pending.set_exception(rejected(wire._BAD))
        else:
            pending.set_result(frame["data"] if frame["status"]==200 else None)


class Connections:
    """Keep signed Studio I/O separate from optional mailbox admission reads."""
    def __init__(self, wake, *, voice=None):
        self.wake, self.voice = wake, voice
        self._started = threading.Event()
        self._thread = threading.Thread(target=self._run, name="Studio connections", daemon=True)
        self._slots = {}
        self._mailboxes = {}
        self._mail_tasks = set()
        self._mail_start_lock = threading.Lock()
        self._mail_started = threading.Event()
        self._mail_closed = threading.Event()
        self._mail_thread = None
        self._sessions = {}
        self._tasks = set()

    def __enter__(self):
        self._thread.start()
        self._started.wait()
        return self

    def __exit__(self, *exc):
        with self._mail_start_lock:
            self._mail_closed.set()
            if self._mail_thread is not None:
                self._mail_loop.call_soon_threadsafe(self._mail_stop.set)
        self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join()
        if self._mail_thread is not None:
            self._mail_thread.join(timeout=_MAIL_ADMISSION_TIMEOUT)

    def _run(self):
        asyncio.run(self._main())

    async def _main(self):
        self._loop = asyncio.get_running_loop()
        self._stop = asyncio.Event()
        self._started.set()
        await self._stop.wait()
        await self._sync({})
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def _mail_run(self):
        asyncio.run(self._mail_main())

    async def _mail_main(self):
        self._mail_loop = asyncio.get_running_loop()
        self._mail_stop = asyncio.Event()
        self._mail_started.set()
        await self._mail_stop.wait()
        await self._sync_mailboxes({})
        await asyncio.gather(*self._mail_tasks, return_exceptions=True)

    def sync(self, fleet, slots, *, capabilities=None):
        """Refresh active signers while this sweep's fleet is open. Keep no store or pool."""
        links = {}
        for slot in dict.fromkeys(slots):
            try:
                options = protocol.capabilities((capabilities or {}).get(slot, ()))
                if "voice" in options and not callable(self.voice):
                    options.remove("voice")
                with agent_store.database(fleet.slot(slot)) as db:
                    links[slot] = protocol.snapshot_from_db(db), tuple(options)
            except Exception:
                # Missing, paused, departed and unreadable slots lose the stream.
                continue
        self.activate(links)

    def mailboxes(self,fleet,slots):
        """Admit optional provider hints on their own shared I/O lane."""
        from . import agent_mailbox
        links,handles={},{}
        for slot in dict.fromkeys(slots):
            try:
                handle=fleet.slot(slot)
                links[slot]=agent_mailbox.socket_snapshot(handle)
                handles[slot]=handle
            except Exception:
                continue
        with self._mail_start_lock:
            if self._mail_closed.is_set():
                return
            if self._mail_thread is None:
                if not links:
                    return
                self._mail_thread=threading.Thread(target=self._mail_run,name="Mailbox connections",daemon=True)
                self._mail_thread.start()
                self._mail_started.wait()
            expired=threading.Event()
            future=asyncio.run_coroutine_threadsafe(self._sync_mailboxes(
                links,lambda slot:agent_mailbox.socket_snapshot(handles[slot]),expired),self._mail_loop)
        try:
            future.result(timeout=_MAIL_ADMISSION_TIMEOUT)
        except TimeoutError:
            expired.set()
            future.cancel()
        finally:
            expired.set()
            handles.clear()

    async def _sync_mailboxes(self,links,read=None,expired=None):
        if expired is not None and (expired.is_set() or self._mail_closed.is_set()):
            return
        for slot,(settings,task) in list(self._mailboxes.items()):
            if links.get(slot)!=settings:
                task.cancel()
                del self._mailboxes[slot]
        admissions={}
        for slot,settings in links.items():
            if slot not in self._mailboxes:
                # The calling sweep keeps its pool open only through admission.
                # No active listener retains the fleet or a reconnect callback.
                ready=asyncio.Event()
                task=asyncio.create_task(self._listen_mailbox(slot,settings,read,ready,expired))
                self._mailboxes[slot]=(settings,task)
                self._mail_tasks.add(task)
                task.add_done_callback(partial(self._mailbox_finished,slot,settings,ready))
                admissions[task]=ready
        if admissions:
            try:
                await asyncio.gather(*(ready.wait() for ready in admissions.values()))
            finally:
                for task,ready in admissions.items():
                    if not ready.is_set():
                        task.cancel()

    def _mailbox_finished(self,slot,settings,ready,task):
        self._mail_tasks.discard(task)
        ready.set()
        # A new handshake needs a fresh local snapshot. Cancellation before
        # admission or delayed cleanup must not retire a replacement.
        if self._mailboxes.get(slot)==(settings,task):
            del self._mailboxes[slot]

    async def _listen_mailbox(self,slot,settings,read,ready,expired):
        try:
            try:
                # No awaited executor result between the final authority read
                # and transport admission. Only this optional mailbox lane
                # does the synchronous local read; signed Studio I/O is separate.
                if (read is None or expired.is_set() or self._mail_closed.is_set()
                        or read(slot)!=settings or expired.is_set() or self._mail_closed.is_set()):
                    return
            finally:
                read=None
                ready.set()
            async with _connect_mailbox(settings.key) as socket:
                await _mailbox_read(socket,settings.inbox,lambda:self.wake(slot,"personal-mail"))
        except Exception:
            pass  # No provider errors, mail bodies, or keys go to logs.

    def activate(self, links):
        """Replace the set of signed placements without keeping a database open."""
        asyncio.run_coroutine_threadsafe(self._sync(links), self._loop).result()

    async def _sync(self, links):
        for slot, (settings, task) in list(self._slots.items()):
            if links.get(slot) != settings:
                if session := self._sessions.pop(slot, None):
                    session.detach()
                task.cancel()
                del self._slots[slot]
            elif session := self._sessions.get(slot):
                with _LOCK:
                    if session.mail_serial is not None and session.mail_serial != links[slot][0].serial:
                        session.invalidate()
        for slot, settings in links.items():
            if slot not in self._slots:
                task = asyncio.create_task(self._listen(slot, settings))
                self._slots[slot] = settings, task
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)

    def take_mail(self, name, agent):
        """Consume at most once. Stale views simply use normal signed polling."""
        with _LOCK:
            session = self._sessions.get(name)
            if not session or not session.mail:
                return
            mail, session.mail = session.mail, None
        try:
            with agent.store() as db:
                if mail.current(db):
                    return mail
        except Exception:
            return None

    def _event(self, slot, session, frame):
        if (set(frame) not in ({"type", "area"}, {"type", "area", "inbox"}) or frame.get("type") != "changed"
                or frame["area"] not in ("chat", "work", "all")):
            raise ValueError
        session.changed(frame)
        session.context_changed.set()
        self.wake(slot, frame["area"])

    async def _renew(self,session,router):
        await router.drained.wait()
        with _LOCK:
            session.retiring=True
            session.invalidate()
        # Already selected signed exchanges stay on this exact connection.
        # New requests can use HTTPS; they were never dispatched here.
        while session.active:
            with _LOCK:
                busy=session.busy
            if not busy:
                await session.socket.close()
                return
            await asyncio.sleep(.05)

    async def _read(self, slot, session, handler):
        decode = client_ring.decode if handler else protocol.decode
        async with client_ring.Router(session.send, handler=handler) as router:
            renewal=asyncio.create_task(self._renew(session,router)) if handler else None
            try:
                self.wake(slot, "all")
                while session.active:
                    frame = decode(await session.socket.recv())
                    if not session.active:
                        break
                    if frame.get("type") == "reply":
                        session.reply(frame)
                    elif frame == {"type": "ping"}:
                        await session.send({"type": "pong"})
                    elif not router.message(frame):
                        self._event(slot, session, frame)
                    frame = None  # Do not keep the last inbox while awaiting another frame.
            finally:
                if renewal:
                    renewal.cancel()
                    await asyncio.gather(renewal,return_exceptions=True)
                session.detach()
                if self._sessions.get(slot) is session:
                    del self._sessions[slot]

    async def _listen(self, slot, settings):
        link, capabilities = settings
        delay = _RETRY
        current = settings, asyncio.current_task()
        while self._slots.get(slot) == current:
            ready = None
            try:
                async with _connect(link.origin) as ws:
                    async with asyncio.timeout(10):
                        challenge = protocol.decode(await ws.recv())
                        if self._slots.get(slot) != current:
                            return
                        proof = protocol.proof_from_snapshot(link, challenge, capabilities=capabilities)
                        await ws.send(protocol.encode(proof))
                        if protocol.decode(await ws.recv()) != {"type": "ready"}:
                            raise ValueError
                    if self._slots.get(slot) != current:
                        return
                    ready = self._loop.time()
                    handler = partial(self.voice, slot, link) if "voice" in capabilities else None
                    session = self._sessions[slot] = _Session(ws, link, proof)
                    await self._read(slot, session, handler)
            except Exception:
                # Ordinary HTTPS is available until the next authenticated link.
                pass
            if self._slots.get(slot) != current:
                return
            if ready is not None and self._loop.time() - ready >= 60:
                delay = _RETRY
            await asyncio.sleep(delay * random.uniform(1, 1.2))
            delay = min(60, delay * 2)


def context_changed(snapshot):
    """Existing authenticated actor stream wake; no content or extra model call."""
    if snapshot is None:
        return None
    with _LOCK:
        session=_READY.get(_address(snapshot.origin,snapshot.fields()))
        if (session and session.active and session.epoch==snapshot.epoch and session.fields==snapshot.fields()
                and session.loop is asyncio.get_running_loop()):
            return session.context_changed
    return None
