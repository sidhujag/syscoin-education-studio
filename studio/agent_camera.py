"""Direct private-call peer on the machine paying for the call.

The existing signed ring carries only an offer and an answer. The browser
connects to the worker's advertised ICE candidates. Nothing listens between
calls. Never keep images after sharing stops or put them in a message.
"""
import asyncio
from contextlib import asynccontextmanager, suppress
from fractions import Fraction
import json
import os
import time

from . import agent_anam, client_live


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


def _ice():
    from aiortc import RTCConfiguration, RTCIceServer
    servers = []
    if raw := os.environ.get("ANAM_TURN"):
        entry = json.loads(raw)
        if (set(entry) != {"urls", "username", "credential"} or not all(
                isinstance(v,str) and v for v in entry.values()) or not entry["urls"].startswith(("turn:", "turns:"))):
            raise ValueError("Check the private call relay.")
        servers.append(RTCIceServer(**entry))
    return RTCConfiguration(iceServers=servers)


class Peer:
    def __init__(self):
        from aiortc import RTCPeerConnection
        self.pc = RTCPeerConnection(_ice())
        self.sound, self.picture = _track("audio", 10), _track("video", 1)
        self.channel = self.source = None
        self.stopped, self.connected = asyncio.Event(), asyncio.Event()
        self.inbox = asyncio.Queue(maxsize=32)
        self.sharing = False
        self.frame = self.last = None

    async def prepare(self, offer):
        from aiortc import RTCSessionDescription
        if not any(client_live._offer(offer, screen, camera=True) for screen in (False, True)):
            raise ValueError("Invalid private video offer.")

        @self.pc.on("connectionstatechange")
        def state():
            if self.pc.connectionState in ("failed", "closed"):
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

        # Do not initiate checks against addresses in an offer. The browser
        # starts the ICE exchange against this answer (including a TURN relay
        # on a private network). Do not pass candidate hostnames to DNS.
        remote = "\r\n".join(line for line in offer.splitlines()
            if not line.startswith(("a=candidate:", "a=end-of-candidates"))) + "\r\n"
        await self.pc.setRemoteDescription(RTCSessionDescription(type="offer", sdp=remote))
        self.pc.addTrack(self.sound)
        self.pc.addTrack(self.picture)
        await self.pc.setLocalDescription(await self.pc.createAnswer())
        return self.pc.localDescription.sdp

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

        async def listen(track):
            async def frames():
                while True:
                    yield await track.recv()
            async for data,_ in agent_anam.pcm(frames()):
                await live.input(data)

        async def session():
            await asyncio.wait_for(self.connected.wait(), 18)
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
async def answer(offer):
    peer = Peer()
    try:
        async with asyncio.timeout(7):
            sdp = await peer.prepare(offer)
        yield peer, sdp
    finally:
        peer.frame = None
        with suppress(Exception):
            async with asyncio.timeout(2):
                await peer.pc.close()
