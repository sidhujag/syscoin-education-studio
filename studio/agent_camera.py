"""Direct private-call peer on the machine paying for the call.

The existing signed ring carries only an offer and an answer. Both audio and optional rendered video use the same fenced ICE/DTLS peer.
Nothing listens between calls. Never keep images after sharing stops or put
them in a message.
"""
import asyncio
from contextlib import asynccontextmanager, suppress
from fractions import Fraction
import json
import threading
import time

from . import agent_anam, client_live, client_turn


def _track(kind, limit, *, paced=False):
    from aiortc import MediaStreamTrack
    from aiortc.mediastreams import MediaStreamError

    class Frames(asyncio.Queue):
        def __init__(self):
            super().__init__(maxsize=limit)
            self.readable = asyncio.Event()
            self.ended = False

        def put_nowait(self, frame):
            # A producer blocked on a full queue can wake after stop.
            if self.ended:
                raise MediaStreamError
            super().put_nowait(frame)
            self.readable.set()

        def close(self):
            self.ended = True
            while not self.empty():
                self.get_nowait()
            self.readable.set()

        async def get(self):
            while self.empty():
                if self.ended:
                    raise MediaStreamError
                self.readable.clear()
                await self.readable.wait()
            return self.get_nowait()

    class Output(MediaStreamTrack):
        def __init__(self):
            super().__init__()
            self.kind = kind
            self.frames = Frames()
            self.blocked = threading.Event()
            self.clock = None

        def stop(self):
            self.frames.close()
            super().stop()

        def push(self, frame):
            if self.frames.ended:
                return
            if self.frames.full():
                self.frames.get_nowait()
            self.frames.put_nowait(frame)

        async def recv(self):
            frame=await self.frames.get()
            if paced:
                now=time.monotonic()
                offset=float(frame.pts*frame.time_base)
                if self.clock is None or now-self.clock-offset>.2:
                    self.clock=now-offset
                if (delay:=self.clock+offset-now)>0:
                    await asyncio.sleep(delay)
            # A paced frame is already outside the queue during this wait.
            if self.readyState != "live" or self.blocked.is_set():
                raise MediaStreamError
            return frame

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
    _outputs = _senders = ()
    _stopping = None
    _terminal_sent = False

    def __init__(self, transport=None, *, camera=True):
        if type(camera) is not bool:
            raise ValueError("Choose the exact private-call media.")
        self.camera=camera
        self.video_expected=False
        self.pc=self._connection(transport) if transport is not None else self._connection()
        self.sound=_track("audio",10,paced=not camera)
        self.picture=_track("video",1) if camera else None
        self.audio_clock=None
        self.audio_cursor=0
        self.audio_lock=asyncio.Lock()
        self._outputs=(self.sound,self.picture) if camera else (self.sound,)
        self.display_pending=set()
        self.display_acked=set()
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
        remote,self.endpoints=client_turn.sanitize(offer,self.relay,strip=False,video=self.video_expected)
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
        clean,_=client_turn.sanitize(self.pc.localDescription.sdp,self.relay,video=self.video_expected)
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
        from aiortc.rtp import is_rtcp
        if not any(client_live._offer(offer, screen, camera=self.camera) for screen in (False, True)):
            raise ValueError("Invalid private media offer.")
        self.video_expected=any(line.startswith("m=video ") for line in offer.splitlines())
        # A single bidirectional RTP audio stream is required for an audio-only
        # call. Screen video is optional and receive-only on this worker.
        if not self.camera:
            sections=offer.split("\nm=")
            audio=[section for section in sections[1:] if section.startswith("audio ")]
            if len(audio)!=1 or [line.strip() for line in audio[0].splitlines() if line.strip() in
                ("a=sendrecv","a=sendonly","a=recvonly","a=inactive")]!=["a=sendrecv"]:
                raise ValueError("Choose a bidirectional private audio offer.")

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
                # A sender can already be ready ahead of the inbox reader.
                # Stop playback here. Leave control validation, ordering and
                # the final usage receipt to the existing reader.
                with suppress(ValueError, RecursionError):
                    if json.loads(raw) == {"type": "session.close"}:
                        self.stop_output()
                self.inbox.put_nowait(raw)
            self.connected.set()

        remote=self._remote(offer)
        await self.pc.setRemoteDescription(RTCSessionDescription(type="offer",sdp=remote))
        self._senders=[self.pc.addTrack(track) for track in self._outputs]
        # aiortc 1.18 can finish an encode after sender.stop() unregisters
        # it. Check every packet, including retransmissions, at the last
        # handoff on each of this peer's DTLS transports. Keep RTCP alive.
        for transport in {sender.transport for sender in self._senders}:
            async def send(data, deliver=transport._send_rtp):
                if not is_rtcp(data) and self.media_stopped:
                    return
                await deliver(data)
            transport._send_rtp=send
        self._guard()
        await self.pc.setLocalDescription(await self.pc.createAnswer())
        return self._answer()

    @staticmethod
    def _audio_frame(pcm,pts):
        from av import AudioFrame
        frame=AudioFrame(format="s16",layout="mono",samples=len(pcm)//2)
        frame.planes[0].update(pcm)
        frame.sample_rate=24000
        frame.pts,frame.time_base=pts,Fraction(1,24000)
        return frame

    def block_output(self):
        """Fence handoff immediately, even from an authority check off the loop."""
        for track in self._outputs:
            track.blocked.set()

    @property
    def media_stopped(self):
        """A local hang-up can precede the ordered control reader."""
        return self.stopped.is_set() or any(track.blocked.is_set() for track in self._outputs)

    def stop_output(self):
        """End only this peer's media. The control channel can still settle."""
        if self._stopping is not None:
            return
        self.block_output()
        self.sharing = False
        self.frame = self.last = None
        for track in self._outputs:
            track.stop()
        # A sender may already be encoding or awaiting a transport write.
        self._stopping=asyncio.gather(*(s.stop() for s in self._senders),return_exceptions=True)

    def audio(self, pcm, when):
        if not self.camera:
            raise ValueError("Use bounded private audio output.")
        self.sound.push(self._audio_frame(pcm,when*24))

    async def output_pcm(self,pcm,*,start_ms=None):
        """Render worker-side provider PCM over the qualified audio RTP track.

        Split bursts into 20 ms frames, pace the track and backpressure the
        provider reader. Do not silently discard a burst or expose PCM on
        the datachannel. No invented samples or confirmed-playback receipt.
        """
        if (self.camera or not isinstance(pcm,bytes) or not pcm or len(pcm)%2 or len(pcm)>128000
                or start_ms is not None and (type(start_ms) is not int or not 0<=start_ms<=86400000)
                or not self.connected.is_set() or self.stopped.is_set() or not self.qualified()):
            raise ValueError("Private audio output unavailable.")
        from aiortc.mediastreams import MediaStreamError
        async with self.audio_lock:
            now=time.monotonic()
            if self.audio_clock is None:
                self.audio_clock=now
            # Provider timestamps are retained separately as source evidence;
            # never let a malformed offset schedule playback hours later.
            cursor=max(self.audio_cursor,int((now-self.audio_clock)*24000))
            for offset in range(0,len(pcm),960):
                if self._stopping is not None or self.stopped.is_set():
                    return
                if not self.qualified():
                    raise ValueError("Private audio output unavailable.")
                part=pcm[offset:offset+960]
                frame=self._audio_frame(part,cursor)
                try:
                    await asyncio.wait_for(self.sound.frames.put(frame),1)
                except MediaStreamError:
                    # The track closed while we waited for room.
                    return
                cursor+=len(part)//2
                self.audio_cursor=cursor

    def show(self, enabled):
        if self.picture is not None and not enabled and not self.picture.frames.empty():
            self.picture.frames.get_nowait()

    def video(self, frame):
        if self.picture is None:
            raise ValueError("No admitted private camera.")
        self.picture.push(frame)

    async def _watch(self, track):
        while True:
            frame = await track.recv()
            if self.sharing and not self.media_stopped:
                self.frame, self.last = frame, time.monotonic()

    async def view(self):
        frame = self.frame
        if frame is None or not self.sharing or self.media_stopped or time.monotonic() - self.last > 2:
            return
        generation = self.sharing
        picture = await asyncio.to_thread(agent_anam.jpeg, frame)
        if self.sharing is generation and not self.media_stopped:
            return picture

    async def receive(self):
        while True:
            event = json.loads(await self.inbox.get())
            if not isinstance(event, dict):
                raise ValueError("Unexpected browser call event.")
            if event.get("type") == "session.input_video":
                if (not self.video_expected or set(event)!={"type","active"} or type(event["active"]) is not bool):
                    raise ValueError("Unexpected browser screen event.")
                self.frame = None
                self.sharing = object() if event["active"] and not self.media_stopped else False
                continue
            if event.get("type")=="studio.display.ack":
                ident=event.get("id")
                if set(event)!={"type","id"} or ident not in self.display_pending:
                    continue  # A late or unrecognized acknowledgement grants nothing.
                self.display_pending.discard(ident)
                if len(self.display_acked)<128:
                    self.display_acked.add(ident)
                continue
            if event.get("type")!="session.close" or set(event)!={"type"}:
                raise ValueError("Unexpected browser call event.")
            return event

    @staticmethod
    def _control(event):
        """Audio-only browser receives lifecycle/usage, never provider cognition."""
        kind=event.get("type")
        if kind in ("session.started","session.resumed"):
            sid=event.get("session",{}).get("id")
            if isinstance(sid,str) and client_live.KEY.fullmatch(sid):
                return dict(type=kind)
        elif kind in ("session.closed","session.usage.updated"):
            data=dict(type=kind)
            if kind=="session.closed":
                if event.get("reason") not in ("close_requested","remote_hangup","expired","content","connection_lost"):
                    return None
                data["reason"]=event["reason"]
                if event.get("status")=="interrupted":
                    data["status"]="interrupted"
            if isinstance(event.get("usage"),dict):
                seconds=event["usage"].get("seconds")
                if type(seconds) is int and 0<=seconds<=86400:
                    data["usage"]=dict(seconds=seconds)
            if kind=="session.closed" or "usage" in data:
                return data
        elif kind=="studio.display":
            for key in ("presentation","agent_camera"):
                ident=event.get(key+"_id")
                if set(event)=={"type",key,key+"_id"} and isinstance(ident,str) and client_live.KEY.fullmatch(ident):
                    return event
        elif kind=="error":
            return dict(type="error",status="interrupted")

    async def send(self, event):
        if (event:=self._control(event)) is None:
            return False
        if self.stopped.is_set():
            return False  # A departed peer cannot acknowledge a local receipt.
        if event["type"]=="studio.display":
            if self.media_stopped:
                return False
            ident=event.get("presentation_id") or event.get("agent_camera_id")
            if len(self.display_pending)>=32 or ident in self.display_pending or ident in self.display_acked:
                return False
            self.display_pending.add(ident)
        if self.channel.readyState != "open":
            raise ConnectionError()
        self.channel.send(json.dumps(event, ensure_ascii=False, separators=(",",":")))
        if event["type"]=="session.closed":
            self._terminal_sent=True
        return True

    def display_accepted(self,ident):
        return ident in self.display_acked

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
                # Keep the listener alive until the ordered close settles.
                # Returning here would make FIRST_COMPLETED cancel the pump.
                if self.media_stopped:
                    continue
                if not self.qualified():
                    self.stopped.set()
                    return
                if not getattr(relay,"draining",False):
                    await live.input(data)

        async def receive_media(reader, track):
            try:
                await reader(track)
            except MediaStreamError:
                if self._stopping is None:
                    self.stopped.set()
                else:
                    # Hang-up can end a media track before the channel
                    # acknowledges the final receipt. Keep the pump alive.
                    await self.stopped.wait()

        async def session():
            await self.send(dict(type="session.started",session=dict(id=relay.session)))
            if not self.media_stopped:
                live.answer()
            await relay.pump(self.receive)
            # Allow the ordered channel to drain its terminal acknowledgement.
            with suppress(TimeoutError):
                await asyncio.wait_for(self.stopped.wait(), 1)

        session_task = asyncio.create_task(session())
        tasks = [asyncio.create_task(self.stopped.wait()), session_task]
        for receiver in self.pc.getReceivers():
            if track := receiver.track:
                if track.kind=="audio":
                    tasks.append(asyncio.create_task(receive_media(listen, track)))
                elif track.kind=="video" and self.video_expected:
                    tasks.append(asyncio.create_task(receive_media(self._watch, track)))
        completed=False
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            # The ordered channel can close inside send(). Once it accepted
            # the committed terminal, allow the existing pump to finish. A
            # drop before that point still cancels the call immediately.
            completed=self.stopped.is_set() and self._terminal_sent
            if not self.stopped.is_set():
                for task in done:
                    task.result()
        finally:
            self.stop_output()
            for task in tasks:
                if task is not session_task or not completed:
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await relay.abort()
            with suppress(TimeoutError):
                await asyncio.wait_for(self._stopping,1)
            # A media stop can race a validation or storage failure.
            if not session_task.cancelled():
                session_task.result()


@asynccontextmanager
async def answer(offer, *, transport=None, camera=True):
    peer = Peer(transport,camera=camera) if transport is not None else Peer(camera=camera)
    try:
        async with asyncio.timeout(7):
            sdp = await peer.prepare(offer)
        yield peer, sdp
    finally:
        peer.frame = None
        with suppress(Exception):
            async with asyncio.timeout(2):
                await peer.pc.close()
