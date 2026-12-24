"""One visit on the private Attendee network. Silent, send-only WebRTC output."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from fractions import Fraction
import json
import logging
from pathlib import Path
import re
import ssl
import sys
import time

URL = r"https://studio-voice\.internal:8443/studio-stage/[a-zA-Z0-9_-]{43}"


async def connect(url):
    if not isinstance(url,str) or not re.fullmatch(URL, url):
        raise ValueError()
    from websockets.asyncio.client import connect as open_socket
    tls = ssl.create_default_context(cafile="/studio/leaf.pem")
    return await open_socket(url.replace("https:", "wss:", 1), ssl=tls, open_timeout=5,
                             close_timeout=1, max_size=524288, max_queue=2)


def video_track(display, root):
    from aiortc import VideoStreamTrack
    from av import VideoFrame

    class Output(VideoStreamTrack):
        def __init__(self):
            super().__init__()
            self.display = display.Display(root)
            # Serialize drawing and cleanup without blocking ICE, media
            # control or the other participant. recv awaits just one frame.
            self.painter = ThreadPoolExecutor(max_workers=1)
            self.packet = self.painted = self.last = None
            self.started = self.next = time.monotonic()
            self.played = 0
            self.failed = False

        def clear(self):
            self.packet = self.painted = self.last = None
            if self.painter:
                self.painter.submit(self.display.close)
                self.painter.shutdown(wait=False)
                self.painter = None

        def draw(self, packet):
            image = self.display.render(packet)
            return VideoFrame.from_ndarray(image, format="bgra").reformat(format="yuv420p")

        def current(self, packet):
            # An authorized heartbeat can arrive while drawing. A replacement
            # or withdrawal must invalidate the old picture and its receipt.
            active = self.packet
            return (active and packet and not active.expired() and not packet.expired()
                    and packet.order==active.order
                    and packet.data["portrait"]==active.data["portrait"]
                    and packet.data["motion"]==active.data["motion"]
                    and packet.data["name"]==active.data["name"]
                    and packet.data["deck"]==active.data["deck"]
                    and bool(packet.data.get("camera"))==bool(active.data.get("camera"))
                    and bool(packet.data.get("frame"))==bool(active.data.get("frame")))

        def blank(self):
            frame = VideoFrame(1280, 720, "yuv420p")
            for plane, byte in zip(frame.planes, (16,128,128)):
                plane.update(bytes([byte]) * plane.buffer_size)
            return frame

        async def recv(self):
            await asyncio.sleep(max(0, self.next - time.monotonic()))
            now = time.monotonic()
            # The sender asks for another frame after it has processed
            # the previous one. Never acknowledge a queued replacement.
            self.last, self.painted = self.painted, None
            packet = self.packet
            frame = None
            if packet is not None and self.painter:
                try:
                    picture = await asyncio.get_running_loop().run_in_executor(self.painter, self.draw, packet)
                    if self.packet and self.packet.expired():
                        raise ValueError()
                    if self.current(packet):
                        frame = picture
                        self.painted = packet
                        self.played = time.monotonic()
                except Exception:
                    # Never leave a captured final slide on a live transport.
                    self.failed = True
                    self.clear()
                    frame = None
            if frame is None:
                frame = self.blank()
            frame.pts = int((now - self.started) * 90000)
            frame.time_base = Fraction(1,90000)
            # Documents need occasional progress updates. Reserve higher
            # rates only for actual footage and silent presentation clips.
            moving = packet and (packet.data["motion"] == "stream" or "clip" in (packet.data["deck"] or {}))
            self.next = now + (1/24 if moving else 1/8)
            return frame

        def stop(self):
            self.clear()
            super().stop()

    return Output()


class Visit:
    def __init__(self, display, root):
        from aiortc import RTCPeerConnection, RTCConfiguration
        self.pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.video = video_track(display,root)
        self.display = display
        self.task = self.stream = None
        self.until = time.monotonic() + 15

    async def answer(self, data):
        from aiortc import AudioStreamTrack, RTCSessionDescription
        if set(data) != {"type","sdp"} or data["type"] != "offer" or not isinstance(data["sdp"],str):
            raise ValueError()
        await self.pc.setRemoteDescription(RTCSessionDescription(**data))
        # The upstream browser offers its microphone. Decline all receive
        # directions. Attendee waits for two tracks, so add only silence.
        if sorted(t.kind for t in self.pc.getTransceivers()) != ["audio","video"]:
            raise ValueError()
        self.sender = self.pc.addTrack(self.video)
        self.pc.addTrack(AudioStreamTrack())
        for channel in self.pc.getTransceivers():
            channel.direction = "sendonly"
        await self.pc.setLocalDescription(await self.pc.createAnswer())
        local = self.pc.localDescription
        if local.sdp.count("a=sendonly") != 2 or "a=candidate:" not in local.sdp:
            raise ValueError()
        return {"sdp":local.sdp, "type":local.type}

    def expired(self):
        return self.pc.connectionState in ("closed","failed") or time.monotonic() >= self.until

    async def start(self, data):
        if self.task or self.expired() or set(data) != {"url"}:
            raise ValueError()
        self.stream = await connect(data["url"])
        self.until = time.monotonic() + 80
        self.task = asyncio.create_task(self.pump())

    async def pump(self):
        prior = None
        try:
            async for raw in self.stream:
                packet = self.display.Packet.accept(json.loads(raw),prior)
                if self.video.failed:
                    break
                self.video.packet = prior = packet
                # A connected peer alone says nothing about frame playout.
                shown = (self.pc.connectionState=="connected" and self.video.current(self.video.last)
                         and time.monotonic()-self.video.played < 1)
                if shown:
                    stats = await self.sender.getStats()
                    shown = any(s.type == "outbound-rtp" and s.packetsSent for s in stats.values())
                await self.stream.send("rendered" if shown else "waiting")
        except Exception:
            pass  # Omit media contents, connection strings and capability URLs.
        finally:
            self.video.clear()
            with suppress(Exception):
                await self.stream.close()

    async def close(self):
        self.video.stop()
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        await self.pc.close()


class Renderer:
    """Serial control requests. Never pair a new visit to an old offer."""
    def __init__(self, display, root):
        self.display = display
        self.root = root
        self.visit = None
        self.lock = asyncio.Lock()

    async def clear(self):
        visit, self.visit = self.visit, None
        if visit:
            await visit.close()

    async def expire(self):
        while True:
            await asyncio.sleep(1)
            async with self.lock:
                if self.visit and self.visit.expired():
                    await self.clear()

    async def request(self, route, data):
        if not isinstance(data, dict):
            raise ValueError()
        async with self.lock:
            if route == "/shutdown" and not data:
                await self.clear()
            elif route == "/offer" and not self.visit:
                self.visit = Visit(self.display, self.root)
                try:
                    return await asyncio.wait_for(self.visit.answer(data),6)
                except BaseException:
                    await self.clear()
                    raise
            elif route == "/start_streaming" and self.visit:
                await self.visit.start(data)
            elif route == "/keepalive" and not data:
                if self.visit and self.visit.stream:
                    if self.visit.expired():
                        await self.clear()
                    else:
                        self.visit.until = time.monotonic() + 80
            else:
                raise ValueError()
            return {}


def preflight(display, root):
    from aiortc import AudioStreamTrack, RTCPeerConnection
    from websockets.asyncio.client import connect as open_socket
    from av import Codec
    Codec("libvpx","w")
    Codec("libopus","w")
    if not root.is_dir():
        raise ValueError()
    painter = display.Display(root)
    try:
        packet = display.Packet.accept(dict(name="Studio",motion=False,portrait="",
            deck={"title":"Review","steps":[{"title":"Example","text":"日本語 · हिन्दी · ਪੰਜਾਬੀ · العربية · 👋"}]},
            sequence=1,camera_order=0,expires=int(time.time()*1000)+4000))
        painter.render(packet)
        for key in ("p01","p16"):
            painter.render(display.Packet.accept(dict(packet.data,portrait=key,motion="portrait")))
        for asset in root.glob("clips/*.webm"):
            clip = display.Clip(asset)
            try:
                clip.at(0).to_ndarray(format="bgra")
            finally:
                clip.close()
    finally:
        painter.close()


async def main():
    from aiohttp import web
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import display
    preflight(display,display.ROOT)
    renderer = Renderer(display,display.ROOT)

    async def ready(request):
        if request.remote != "127.0.0.1":
            raise web.HTTPNotFound()
        return web.Response(text="ready")

    async def control(request):
        if request.remote == "127.0.0.1":
            raise web.HTTPForbidden()
        try:
            raw = await asyncio.wait_for(request.read(),5)
            output = await renderer.request(request.path, json.loads(raw) if raw else {})
        except Exception:
            raise web.HTTPBadRequest() from None
        return web.json_response(output)

    app = web.Application(client_max_size=65537)
    app.router.add_get("/ready", ready)
    for path in ("/offer","/start_streaming","/keepalive","/shutdown"):
        app.router.add_post(path,control)
    runner = web.AppRunner(app,access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner,"0.0.0.0",8000).start()
        await renderer.expire()
    finally:
        await runner.cleanup()
        await renderer.clear()


if __name__=="__main__":
    logging.disable(logging.CRITICAL)
    asyncio.run(main())
