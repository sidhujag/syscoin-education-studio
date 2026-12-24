"""Render approved media on one visit's playback clock. No capture devices."""
from base64 import b64decode
from dataclasses import dataclass
from pathlib import Path
import math
import re
import time

import av
import cv2
import numpy as np

import paint

cv2.setNumThreads(1)
ROOT = Path("/studio/stage-assets")
CLIP = r"[a-z][a-z0-9-]{0,39}"
FACE = r"p(?:0[1-9]|1[0-6])"


class Clip:
    """Decode a local, reviewed, silent WebM in real time with bounded buffering."""
    def __init__(self, path):
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 8 * 1024 * 1024:
            raise ValueError()
        self.source = path.open("rb")
        self.video = None
        try:
            self.video = av.open(self.source, "r", format="webm")
            stream, = self.video.streams
            if (stream.type != "video" or stream.codec_context.name not in ("vp8","vp9")
                    or not 0 < stream.width <= 2560 or not 0 < stream.height <= 1440):
                raise ValueError()
            stream.thread_count = 1
            self.end = 0
            self.last = None
            self.next = self.first()
        except Exception:
            self.close()
            raise

    def first(self):
        self.frames = self.video.decode(video=0)
        frame = next(self.frames, None)
        if frame is None or frame.time is None:
            raise ValueError()
        self.start = frame.time
        return frame

    def at(self, seconds):
        # Limit catch-up after a slow frame. Discard old material instead of
        # putting it on another call's clock or retaining a frozen picture.
        for _ in range(60):
            if self.next is None:
                return self.last if seconds < self.end else None
            when = self.next.time - self.start
            if when > seconds:
                if self.last is not None and seconds - self.previous > 2:
                    raise ValueError()
                return self.last
            self.previous = when
            self.last, self.next = self.next, next(self.frames, None)
            if self.next is None:
                end = (self.video.duration or 0) / av.time_base
                self.end = max(when + .04, min(end, when + 2))
                return self.last if seconds < self.end else None
        raise ValueError()

    def close(self):
        if self.video:
            self.video.close()
        self.source.close()


def _number(n):
    return type(n) is int and 0 <= n < 1 << 53


@dataclass(frozen=True)
class Packet:
    data: dict
    deadline: float
    order: tuple
    deck_start: float

    def expired(self):
        return time.monotonic() >= self.deadline or self.data["expires"] <= time.time() * 1000

    @classmethod
    def accept(cls, data, prior=None):
        # Never inherit approval from an expired update, including after a
        # wall clock change. A stopped deck cannot return on a heartbeat.
        required = {"name", "motion", "portrait", "camera_order", "sequence", "deck", "expires"}
        if (not isinstance(data, dict) or (prior and prior.expired())
                or not required <= set(data) or set(data) - (required | {"camera", "frame"})):
            raise ValueError()
        now = time.monotonic()
        order = (data["camera_order"], data["sequence"])
        motion, portrait, deck = data["motion"], data["portrait"], data["deck"]
        if (not _number(data["expires"]) or not all(map(_number, order))
                or not paint._text(data["name"],128)
                or (motion is not False and motion not in ("portrait","stream"))
                or not isinstance(portrait,str)
                or (not re.fullmatch(FACE,portrait) if motion=="portrait" else portrait != "")
                or (motion=="stream") != ("camera" in data)
                or ("camera" in data and data["camera"] is not None and
                    (not isinstance(data["camera"], str) or len(data["camera"])>245760))):
            raise ValueError()
        remaining = data["expires"] / 1000 - time.time()
        if not 0 < remaining <= 6:
            raise ValueError()
        if "frame" in data:
            frame = data["frame"]
            if (deck != {"screen": True} or deck["screen"] is not True
                    or frame is not None and (not isinstance(frame, str) or len(frame) > 245760)):
                raise ValueError()
        elif deck is not None:
            if isinstance(deck,dict) and set(deck)=={"clip"}:
                if not re.fullmatch(CLIP,deck["clip"]):
                    raise ValueError()
            else:
                paint.validate(deck)
        deck_start = now
        if prior:
            if any(x < y for x,y in zip(order,prior.order)):
                raise ValueError()
            if order[1]==prior.order[1]:
                if deck is not None and deck != prior.data["deck"]:
                    raise ValueError()
                deck_start = prior.deck_start
            if order[0]==prior.order[0]:
                if motion and (portrait,motion) != (prior.data["portrait"],prior.data["motion"]):
                    raise ValueError()
        return cls(data, now + remaining, order, deck_start)


def _place(output, pixels, left, top, width, height):
    h, w = pixels.shape[:2]
    ratio = min(width/w, height/h)
    if ratio != 1:
        w,h = max(1,round(w*ratio)), max(1,round(h*ratio))
        pixels = cv2.resize(pixels,(w,h),interpolation=cv2.INTER_LINEAR)
    x,y = left+(width-w)//2,top+(height-h)//2
    output[y:y+h,x:x+w] = pixels


class Display:
    """The media track is the sole owner of decoders and slide buffers."""
    def __init__(self, root=ROOT):
        self.root = root
        self.clip = self.label = self.slide = None
        self.order = self.face = self.portrait = None

    def close(self):
        self.portrait = None
        if self.clip:
            self.clip.close()
        self.clip = self.order = self.face = self.slide = self.label = None

    def _camera(self, packet):
        data = packet.data
        if data["motion"] == "stream":
            self.face = self.portrait = None
            return self._image(data["camera"]) if data["camera"] else None
        key = data["portrait"] if data["motion"] == "portrait" else None
        if key != self.face:
            self.portrait = self._portrait(key) if key else None
            self.face = key
        return self.portrait

    def _portrait(self, key):
        if not re.fullmatch(FACE, key):
            raise ValueError()
        source = self.root / ("p01.png" if key == "p01" else "team.png")
        if source.is_symlink() or not source.is_file() or not 0 < source.stat().st_size <= 8 * 1024 * 1024:
            raise ValueError()
        # Reject a different file type or oversized decoded image before
        # invoking the decoder. These are the two original public PNGs.
        data=source.read_bytes()
        if (data[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
                or data[16:24] != (1254).to_bytes(4,"big")*2):
            raise ValueError()
        pixels = cv2.imdecode(np.frombuffer(data,np.uint8),cv2.IMREAD_COLOR)
        if pixels is None or pixels.shape != (1254, 1254, 3):
            raise ValueError()
        if key != "p01":
            y, x = divmod(int(key[1:])-2, 4)
            tile = pixels.shape[0]/4
            pixels = pixels[math.ceil(tile*y)+1:math.floor(tile*(y+1))-1,
                            math.ceil(tile*x)+1:math.floor(tile*(x+1))-1]
        return cv2.cvtColor(pixels, cv2.COLOR_BGR2BGRA)

    @staticmethod
    def _image(frame):
        # Checked 1280x720 baseline JPEG. No files or network on behalf of a worker.
        data = np.frombuffer(b64decode(frame, validate=True), np.uint8)
        pixels = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
        if pixels is not None and pixels.shape == (720, 1280, 3):
            return cv2.cvtColor(pixels, cv2.COLOR_BGR2BGRA)

    def _presentation(self, packet, now):
        deck = packet.data["deck"]
        if self.order != packet.order[1] or deck is None:
            if self.clip:
                self.clip.close()
            self.clip = self.slide = None
            self.order = packet.order[1]
            if deck and "clip" in deck:
                self.clip = Clip(self.root / "clips" / (deck["clip"]+".webm"))
        if "frame" in packet.data:
            frame = packet.data["frame"]
            if frame is None:
                self.slide = None
                return
            if not self.slide or self.slide[0] != frame:
                self.slide = frame, self._image(frame)
            return self.slide[1]
        seconds = max(0,now-packet.deck_start)
        if not deck or seconds >= 80:
            return
        if self.clip:
            frame = self.clip.at(seconds)
            return frame.to_ndarray(format="bgra") if frame else None
        index, fraction = divmod(seconds, 8)
        index = int(index)
        if index >= len(deck["steps"]):
            return
        items = deck["steps"][index].get("items",[])
        active = int(len(items)*fraction/8)
        if not self.slide or self.slide[:2] != (index,active):
            self.slide = index,active,paint.slide(deck,index,active)
        pixels = self.slide[2].copy()
        span = 1184/len(deck["steps"])
        left = 54+int(index*span)
        pixels[641:653,left:left+int((span-12)*fraction/8)] = paint.color(paint.GOLD)
        return pixels

    def render(self, packet):
        now = time.monotonic()
        if packet.expired():
            raise ValueError()
        camera = self._camera(packet)
        slide = self._presentation(packet,now)
        inline = slide is not None and camera is not None
        output = paint.canvas()
        if slide is not None:
            _place(output, slide, 0, 90 if inline else 0, 960 if inline else 1280, 540 if inline else 640)
        if camera is not None:
            _place(output,camera,980 if inline else 0,222 if inline else 0,280 if inline else 1280,158 if inline else 720)
        key = (packet.data["name"], 280 if inline else 480, packet.data["motion"] == "portrait")
        if not self.label or self.label[0]!=key:
            self.label = key,paint.caption(key[0],key[1],portrait=key[2])
        x,y = (980,402) if inline else (20,640)
        output[y:y+76,x:x+key[1]] = self.label[1]
        return output
