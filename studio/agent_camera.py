"""Direct private-call peer on the machine paying for the call.

The existing signed ring carries only an offer and an answer. The browser
connects to the worker's advertised ICE candidates. Nothing listens between
calls. Never keep images after sharing stops or put them in a message.
"""
import asyncio
from contextlib import asynccontextmanager, suppress
from fractions import Fraction
import json
import time

from . import agent_anam, client_live, client_turn


def _track(kind, limit):
    from aiortc import MediaStreamTrack

    class Output(MediaStreamTrack):
        def __init__(self):
            super().__init__()
            self.kind = kind
            self.frames = asyncio.Queue(maxsize=limit)

        def push(self, frame):
            if self.frames.full():
                self.frames.get_nowait()
            self.frames.put_nowait(frame)

        async def recv(self):
            return await self.frames.get()

    return Output()


def _ice(transport=None):
    from aiortc import RTCConfiguration, RTCIceServer, RTCIceTransportPolicy, RTCBundlePolicy
    if transport is None:
        raise ValueError("Missing authorized private-call transport.")
    relay,ice=transport
    return relay,RTCConfiguration(iceServers=[RTCIceServer(**ice)],
        iceTransportPolicy=RTCIceTransportPolicy.RELAY,bundlePolicy=RTCBundlePolicy.MAX_BUNDLE)


def _transports(pc):
    result={t.receiver.transport.transport for t in pc.getTransceivers()}
    if pc.sctp:
        result.add(pc.sctp.transport.transport)
    if not result:
        raise ValueError("No private media transport.")
    return result


class Peer:
    def __init__(self, transport=None):
        self.pc=self._connection(transport) if transport is not None else self._connection()
        self.sound, self.picture = _track("audio", 10), _track("video", 1)
        self.channel = self.source = None
        self.stopped, self.connected = asyncio.Event(), asyncio.Event()
        self.inbox = asyncio.Queue(maxsize=32)
        self.sharing = False
        self.frame = self.last = None

    def _connection(self, transport=None):
        from aiortc import RTCPeerConnection
        self.relay,config=_ice(transport) if transport is not None else _ice()
        return RTCPeerConnection(config)

    def _remote(self,offer):
        remote,self.endpoints=client_turn.sanitize(offer,self.relay,strip=False)
        return remote

    def _guard(self):
        # aiortc 1.18 / aioice 0.15.1 can otherwise learn a new peer-reflexive
        # address from a valid ICE request. Restrict even authenticated
        # incoming checks to the signed offer before any transport gathers.
        for t in _transports(self.pc):
            connection=t._connection
            original=connection.request_received
            def check(message,addr,protocol,original=original):
                if addr in self.endpoints and protocol.local_candidate.type=="relay":
                    return original(message,addr,protocol)
            connection.request_received=check

    def _answer(self):
        clean,_=client_turn.sanitize(self.pc.localDescription.sdp,self.relay)
        return clean

    def qualified(self):
        # Check actual nominated pairs, not the sanitized signaling alone.
        for transport in _transports(self.pc):
            selected=[p for p in transport._connection.get_statistics() if p.selected]
            if transport.state!="completed" or not selected:
                return False
            for pair in selected:
                local,remote=pair.local_candidate,pair.remote_candidate
                if not (local.type==remote.type=="relay" and self.relay.address(local.host,local.port)
                        and (remote.host,remote.port) in self.endpoints):
                    return False
        return True

    async def prepare(self, offer):
        from aiortc import RTCSessionDescription
        if not any(client_live._offer(offer, screen, camera=True) for screen in (False, True)):
            raise ValueError("Invalid private video offer.")

        @self.pc.on("connectionstatechange")
        def state():
            if self.pc.connectionState in ("failed", "closed") or (
                    self.connected.is_set() and self.pc.connectionState=="connected" and not self.qualified()):
                self.stopped.set()

        @self.pc.on("datachannel")
        def channel_open(channel):
            if self.channel or channel.label != "oai-events":
                self.stopped.set()
                return
            self.channel = channel
            channel.on("close", self.stopped.set)

            @channel.on("message")
            def receive(raw):
                if not isinstance(raw,str) or len(raw) > 262144 or self.inbox.full():
                    self.stopped.set()
                    return
                self.inbox.put_nowait(raw)
            self.connected.set()

        remote=self._remote(offer)
        await self.pc.setRemoteDescription(RTCSessionDescription(type="offer",sdp=remote))
        self.pc.addTrack(self.sound)
        self.pc.addTrack(self.picture)
        self._guard()
        await self.pc.setLocalDescription(await self.pc.createAnswer())
        return self._answer()

    def audio(self, pcm, when):
        from av import AudioFrame
        frame = AudioFrame(format="s16", layout="mono", samples=len(pcm)//2)
        frame.planes[0].update(pcm)
        frame.sample_rate = 24000
        frame.pts, frame.time_base = when * 24, Fraction(1,24000)
        self.sound.push(frame)

    def show(self, enabled):
        if not enabled and not self.picture.frames.empty():
            self.picture.frames.get_nowait()

    def video(self, frame):
        self.picture.push(frame)

    async def _watch(self, track):
        while True:
            frame = await track.recv()
            if self.sharing:
                self.frame, self.last = frame, time.monotonic()

    async def view(self):
        frame = self.frame
        if frame is None or not self.sharing or time.monotonic() - self.last > 2:
            return
        generation = self.sharing
        picture = await asyncio.to_thread(agent_anam.jpeg, frame)
        if self.sharing is generation:
            return picture

    async def receive(self):
        while True:
            event = json.loads(await self.inbox.get())
            if event.get("type") == "session.input_video":
                self.frame = None
                self.sharing = object() if event.get("active") is True else False
                continue
            if event.get("type") not in ("session.thinking.append", "response.create",
                                         "response.item.create", "session.close"):
                raise ValueError("Unexpected browser call event.")
            return event

    async def send(self, event):
        if self.channel.readyState != "open":
            raise ConnectionError()
        self.channel.send(json.dumps(event, ensure_ascii=False, separators=(",",":")))

    async def run(self, live, relay):
        from aiortc.mediastreams import MediaStreamError
        # No model reply, microphone, screen or call instructions cross an
        # unqualified media route. Direct/unknown nominated pair fails closed.
        await asyncio.wait_for(self.connected.wait(),18)
        if self.stopped.is_set() or not self.qualified():
            raise ValueError("Private media relay not established.")

        async def listen(track):
            async def frames():
                while True:
                    yield await track.recv()
            async for data,_ in agent_anam.pcm(frames()):
                if not self.qualified():
                    self.stopped.set()
                    return
                await live.input(data)

        async def session():
            await self.send(dict(type="session.started",session=dict(id=relay.session)))
            live.answer()
            await relay.pump(self.receive)
            # Allow the ordered channel to drain its terminal acknowledgement.
            with suppress(TimeoutError):
                await asyncio.wait_for(self.stopped.wait(), 1)

        tasks = [asyncio.create_task(self.stopped.wait()), asyncio.create_task(session())]
        for receiver in self.pc.getReceivers():
            if track := receiver.track:
                tasks.append(asyncio.create_task(listen(track) if track.kind=="audio" else self._watch(track)))
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            if not self.stopped.is_set():
                for task in done:
                    try:
                        task.result()
                    except MediaStreamError:
                        # The browser can close its microphone before DTLS.
                        self.stopped.set()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await relay.abort()


@asynccontextmanager
async def answer(offer, *, transport=None):
    peer = Peer(transport) if transport is not None else Peer()
    try:
        async with asyncio.timeout(7):
            sdp = await peer.prepare(offer)
        yield peer, sdp
    finally:
        peer.frame = None
        with suppress(Exception):
            async with asyncio.timeout(2):
                await peer.pc.close()
