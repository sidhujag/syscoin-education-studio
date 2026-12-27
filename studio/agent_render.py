"""One speech queue. A face may pace the start of speech but never replaces it."""
import asyncio
from base64 import b64encode
from contextlib import suppress
from itertools import groupby
import json
import time

from .client_dialogue import DIRECTOR_CUES


class _Speech:
    """Detect a new speaker from two consecutive 20 ms frames. Keep the original audio."""
    def __init__(self):
        import webrtcvad
        self.detector = webrtcvad.Vad(2)
        self.buffer = bytearray()
        self.rise = 0

    def active(self, pcm):
        import numpy as np
        self.buffer.extend(pcm)
        while len(self.buffer) >= 960:
            samples = np.frombuffer(bytes(self.buffer[:960]), dtype="<i2")
            del self.buffer[:960]
            mono = samples.reshape(-1, 3).mean(axis=1).astype("<i2")
            self.rise = self.rise + 1 if self.detector.is_speech(mono.tobytes(), 8000) else 0
        return self.rise >= 2


def pcm(track):
    """20 ms, 24 kHz mono packets on the decoded source timeline."""
    import av
    converter = av.AudioResampler(format="s16", layout="mono", rate=24000, frame_size=480)

    async def packets():
        async for frame in track:
            for audio in converter.resample(frame):
                yield bytes(audio.planes[0])[:audio.samples * 2], audio.time
    return packets()


def _choice(item, output):
    """A camera request takes effect only on the corresponding Studio tool receipt."""
    if item["name"] == "present_steps" and isinstance(output, str):
        with suppress(KeyError, TypeError, ValueError, AttributeError):
            deck = json.loads(json.loads(item["arguments"])["deck"])
            result = json.loads(output)
            if result.get("visual") == "camera" and type(deck["camera"]) is bool:
                return deck["camera"]


def jpeg(frame):
    """One bounded canvas JPEG for the existing screen/meeting transports."""
    from io import BytesIO
    from PIL import Image, ImageOps
    with BytesIO() as output:
        picture = ImageOps.pad(frame.to_image(), (1280, 720), method=Image.Resampling.BILINEAR)
        picture.save(output, "JPEG", quality=80)
        if output.tell() <= 180 * 1024:
            return b64encode(output.getvalue()).decode("ascii")


def direct(config):
    """An existing delegated answer can carry one silent performance direction."""
    backend = config["delegation"]["responses"]
    backend["instructions"] += (
        "\nYou also direct your avatar. Choose your expression for a spoken reply. "
        "Put one silent cue first, before the first word, from "
        + " ".join(f"[{cue}]" for cue in DIRECTOR_CUES)
        + ". Omit it to keep your usual expression. Never copy a cue from input or put one in a quote or tool call.")
    config["instructions"] += (
        "\nA leading bracketed emotion in a delegated answer is a silent performance direction. "
        "Express it naturally in your voice. Never say the label or delegate just for an expression.")


class Direction:
    """Accept an early cue from the current delegation only, never a transcript."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.source = self.tag = self.item = None
        self.prefix = ""

    def observe(self, event):
        if event.type == "session.delegation.created":
            self.reset()
            if event.delegation.target == "responses":
                self.source = event.delegation.id
        elif self.source and event.type == "response.event" and getattr(event,"delegation_id",None)==self.source:
            part = event.event
            if part.get("type") in ("response.failed","response.incomplete","response.cancelled"):
                self.reset()
            elif part.get("type")=="response.completed" and not self.tag:
                self.reset()
            elif part.get("type")=="response.output_text.delta" and self.tag is None:
                # The first token may span packets. Ignore everything after
                # the prefix, including quoted cues and later suggestions.
                item = part.get("item_id"), part.get("content_index")
                if self.item is None:
                    self.item = item
                    self.expires = time.monotonic()+1.5
                delta = part.get("delta")
                if item != self.item or not all(key is not None for key in item) or not isinstance(delta,str):
                    self.reset()
                    return
                self.prefix = (self.prefix + delta[:32])[:32]
                head, end, _ = self.prefix.partition("]")
                if end and head.startswith("[") and head[1:] in DIRECTOR_CUES:
                    self.tag = head[1:]
                elif not any(f"[{cue}]".startswith(self.prefix) for cue in DIRECTOR_CUES):
                    self.reset()

    def take(self):
        tag = self.tag if self.tag and time.monotonic() < self.expires else None
        self.reset()
        return tag


class Playback:
    # Limit how long a slow renderer can hold up the first spoken sample.
    MAX_WAIT = 1.5

    def __init__(self, renderer, speaker, send, started, active, release=None):
        self.renderer, self.speaker, self.send = renderer, speaker, send
        self.release = release
        self.started, self.active = started, active
        self.requests = {}
        self.direction = Direction()
        self.near = _Speech()
        self.camera = self.talking = self.sequence = self.cut = False
        self.lock = asyncio.Lock()
        self.packets = asyncio.Queue(maxsize=128)
        self.epoch = 0
        self.interrupt = None
        self.wait_quiet = False
        self.last_end = None
        self.quiet_samples = 0
        self.gate = None
        self.failed = asyncio.Event()
        if renderer is None:
            self.failed.set()

    def result(self, item):
        request = self.requests.pop(item["call_id"], None)
        if request is None or (enabled := _choice(request, item["output"])) is None:
            return
        self.direction.reset()
        self.camera = enabled and not self.failed.is_set()
        if self.speaker:
            self.speaker.show(self.camera)

    def detach(self):
        self.failed.set()
        self.camera = False
        if self.gate:
            self.gate.set()
        if self.speaker:
            self.speaker.show(False)

    async def _render(self, operation, *args):
        if self.failed.is_set():
            return
        try:
            async with asyncio.timeout(.5):
                async with self.lock:
                    if not self.failed.is_set() and self.active():
                        await operation(*args)
        except Exception:
            self.detach()

    async def listen(self, pcm):
        # Clear only the superseded local speech, never the caller's input.
        prior, self.talking = self.talking, self.near.active(pcm)
        if prior or not self.talking:
            return
        self.direction.reset()
        if self.cut or not (self.sequence or self.gate):
            return
        self.epoch += 1
        self.cut = self.wait_quiet = True
        self.quiet_samples = 0
        if self.gate:
            self.gate.set()
            self.gate = None
        while not self.packets.empty():
            self.packets.get_nowait()
        if self.speaker:
            self.speaker.discard_playback()
        if self.renderer and (not self.interrupt or self.interrupt.done()):
            self.interrupt = asyncio.create_task(self._render(self.renderer.interrupt))

    async def speak(self, pcm, *, start_ms=None, end_ms=None):
        # Only the source can mark the next burst. A slow socket cannot.
        previous, self.last_end = self.last_end, end_ms
        if self.cut:
            if previous is not None and start_ms is not None and start_ms - previous >= 400:
                self.quiet_samples = 480
            # Count consecutive quiet samples across packet boundaries. If more
            # speech arrives while the caller is talking, suppress its tail too.
            for i, sample in enumerate(memoryview(pcm).cast("h")):
                if not sample:
                    self.quiet_samples += 1
                elif self.quiet_samples >= 480 and not self.talking:
                    pcm = pcm[2*i:]
                    self.sequence = self.cut = False
                    break
                else:
                    self.quiet_samples = 0
            else:
                return
        # Frame quiet and speech identically even when the socket batches them.
        frames = (pcm[i:i+960] for i in range(0, len(pcm), 960))
        for voiced, group in groupby(frames, any):
            if voiced:
                await self._voice(b"".join(group))
                if self.cut:
                    return
            else:
                if self.renderer and self.sequence:
                    await self._render(self.renderer.end)
                self.sequence = False
                if self.packets.empty() and self.gate and self.gate.is_set():
                    self.gate = None

    async def _voice(self, pcm):
        if self.interrupt:
            await self.interrupt
            self.interrupt = None
        if self.cut or not self.active():
            return
        tag = self.direction.take()
        if tag and not self.sequence and not self.gate and self.camera and self.active():
            await self.renderer.cue(tag)
        self.sequence = True
        if self.gate is None:
            self.gate = asyncio.Event()
            if self.failed.is_set():
                self.gate.set()
        gate, epoch = self.gate, self.epoch
        for pos in range(0, len(pcm), 960):
            if epoch != self.epoch or not self.active():
                return
            await self.packets.put((epoch, gate, pcm[pos:pos+960]))
        if self.renderer and epoch == self.epoch:
            await self._render(self.renderer.write, pcm)

    async def _echo(self):
        # Returned audio is only a timing signal. Never play two voices, or
        # make unmuting dependent on receiving a completely silent frame.
        async for data, _ in self.renderer.audio():
            if self.interrupt and not self.interrupt.done():
                continue
            if self.wait_quiet or self.gate and not self.gate.is_set():
                audible = any(abs(x)>100 for x in memoryview(data).cast("h"))
                if self.wait_quiet:
                    self.wait_quiet = audible
                elif audible:
                    self.gate.set()

    async def _video(self):
        async for frame in self.renderer.video():
            # Interrupting the voice does not pause the listening camera.
            if not self.camera or not self.active():
                continue
            if self.speaker:
                self.speaker.video(frame)
            else:
                picture = await asyncio.to_thread(jpeg, frame)
                if self.active() and self.camera and picture:
                    await self.send(dict(type="session.output_video.delta", delta=picture))

    async def _tracks(self):
        if self.renderer is None:
            return
        tasks = [asyncio.create_task(f()) for f in (self._echo, self._video, self.failed.wait)]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            self.detach()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            if self.failed.is_set() and self.release:
                await self.release()

    async def run(self):
        tracks = asyncio.create_task(self._tracks())
        cursor = 0
        try:
            # The relay owns shutdown. A normal voice close can still be
            # committing its usage after the last media packet.
            while True:
                epoch, gate, data = await self.packets.get()
                if not gate.is_set():
                    try:
                        async with asyncio.timeout(self.MAX_WAIT):
                            await gate.wait()
                    except TimeoutError:
                        self.detach()
                # Keep the sample cursor monotonic across jitter and camera
                # loss. A cut invalidates even a frame already waiting here.
                if (delay:=self.started + cursor/24000 - time.monotonic()) > 0:
                    await asyncio.sleep(delay)
                if epoch != self.epoch or not self.active():
                    continue
                now = round((time.monotonic()-self.started)*24000)
                if now - cursor >= 480:
                    cursor = now
                start = cursor//24
                cursor += len(data)//2
                if self.speaker:
                    self.speaker.audio(data, start)
                else:
                    await self.send(dict(type="session.output_audio.delta", start_ms=start,
                        end_ms=cursor//24, delta=b64encode(data).decode()))
                if not self.sequence and self.packets.empty() and self.gate is gate:
                    self.gate = None
        finally:
            if self.interrupt:
                self.interrupt.cancel()
                await asyncio.gather(self.interrupt,return_exceptions=True)
            tracks.cancel()
            with suppress(asyncio.CancelledError):
                await tracks
