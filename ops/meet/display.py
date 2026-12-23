"""Render approved media on one visit's playback clock. No capture devices."""
from base64 import b64decode
from dataclasses import dataclass
from pathlib import Path
import math
import random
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
    def __init__(self, path, loop=False):
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 8 * 1024 * 1024:
            raise ValueError()
        self.source = path.open("rb")
        self.video = None
        self.loop = loop
        try:
            self.video = av.open(self.source, "r", format="webm")
            stream, = self.video.streams
            if (stream.type != "video" or stream.codec_context.name not in ("vp8","vp9")
                    or not 0 < stream.width <= 2560 or not 0 < stream.height <= 1440):
                raise ValueError()
            stream.thread_count = 1
            self.offset = self.end = 0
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

    def begin_take(self, seconds):
        # Every take begins at a keyframe. WebM timestamps have ms precision.
        self.video.seek(round((seconds + .002) * av.time_base))
        self.offset = self.end = 0
        self.last = None
        self.next = self.first()
        if abs(self.start-seconds) > .002:
            raise ValueError("Missing keyframe at take boundary")

    def at(self, seconds):
        # Limit catch-up after a slow frame. Discard old material instead of
        # putting it on another call's clock or retaining a frozen picture.
        for _ in range(60):
            if self.next is None:
                return self.last if seconds < self.end else None
            when = self.next.time - self.start + self.offset
            if when > seconds:
                if self.last is not None and seconds - self.previous > 2:
                    raise ValueError()
                return self.last
            self.previous = when
            self.last, self.next = self.next, next(self.frames, None)
            if self.next is None:
                end = self.offset + (self.video.duration or 0) / av.time_base
                self.end = max(when + .04, min(end, when + 2))
                if not self.loop:
                    return self.last if seconds < self.end else None
                self.video.seek(0)
                self.offset = self.end
                self.next = self.first()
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
    camera_start: float
    deck_start: float

    def expired(self):
        return time.monotonic() >= self.deadline or self.data["expires"] <= time.time() * 1000

    @classmethod
    def accept(cls, data, prior=None):
        # Never inherit approval from an expired update, including after a
        # wall clock change. A stopped deck cannot return on a heartbeat.
        if not isinstance(data, dict) or (prior and prior.expired()):
            raise ValueError()
        now = time.monotonic()
        order = (data["camera_order"], data["sequence"])
        motion, portrait, deck = data["motion"], data["portrait"], data["deck"]
        heard = data.get("heard_at", 0)
        if "gesture" in data and (motion != "articulation" or type(data["gesture"]) is not int
                                  or not 1 <= data["gesture"] < 8):
            raise ValueError()
        if (not _number(data["expires"]) or not _number(heard) or heard >= data["expires"]
                or not all(map(_number, order))
                or not paint._text(data["name"],128) or type(data["speaking"]) is not bool
                or (type(motion) is not bool and motion not in ("articulation", "stream"))
                or (not re.fullmatch(FACE,portrait) if motion and motion!="stream" else portrait != "")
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
        levels = data.get("levels", [])
        if not isinstance(levels, list) or len(levels) > 16:
            raise ValueError()
        for at, level in levels:
            if not _number(at) or not _number(level) or level > 3 or at >= data["expires"]:
                raise ValueError()
        camera_start = deck_start = now
        if prior:
            if any(x < y for x,y in zip(order,prior.order)):
                raise ValueError()
            if order[1]==prior.order[1]:
                if deck is not None and deck != prior.data["deck"]:
                    raise ValueError()
                deck_start = prior.deck_start
            if order[0]==prior.order[0]:
                if motion and (portrait,motion,data.get("gesture")) != (
                        prior.data["portrait"],prior.data["motion"],prior.data.get("gesture")):
                    raise ValueError()
                camera_start = prior.camera_start
        return cls(data, now + remaining, order, camera_start, deck_start)

    def heard_at(self):
        """A repeat of the same packet cannot turn into another listening event."""
        stamp = self.data.get("heard_at")
        return self.deadline + (stamp - self.data["expires"]) / 1000 if stamp else float("-inf")

    def level(self):
        if not self.data["speaking"]:
            return 0
        now = int(time.time()*1000)
        for at,level in reversed(self.data.get("levels", [])):
            if 0 <= now-at < 100:
                return level
        return 0


def _place(output, pixels, left, top, width, height):
    h, w = pixels.shape[:2]
    ratio = min(width/w, height/h)
    if ratio != 1:
        w,h = max(1,round(w*ratio)), max(1,round(h*ratio))
        pixels = cv2.resize(pixels,(w,h),interpolation=cv2.INTER_LINEAR)
    x,y = left+(width-w)//2,top+(height-h)//2
    output[y:y+h,x:x+w] = pixels


# Same editorial order and timing as portal/presence.js. Source positions
# select complete, independently performed takes in one silent video.
TAKE = 64 / 24


def _choice(part, prior, now, heard, spoke, chance):
    if heard > spoke and now - heard < 1.4:
        choices = (1, 3, 6, 3, 6, 7)
    elif now - spoke < .62:
        choices = (1, 4, 5, 5, 7, 6)
    elif heard > spoke and now - heard < 4.2:
        choices = (2, 2, 6, 1, 7)
    else:
        choices = (1, 1, 6, 7, 7, 2, 3)
    options = [i for i in choices if i not in (part, prior)]
    return options[int(chance * len(options))]


class Performance:
    """Turn timing stays here, scoped to one camera and visit."""

    def __init__(self, clip, now):
        if abs((clip.video.duration or 0) / av.time_base - TAKE * 8) > .05:
            raise ValueError("Invalid performance duration")
        self.clip = clip
        self.part, self.prior = 0, -1
        self.played = None
        self.start, self.rate = now, 1.
        self.spoke = float("-inf")
        self.jaw = None

    def at(self, packet, now):
        level = packet.level()
        if level:
            self.spoke = now
        elapsed = (now - self.start) * self.rate
        if elapsed >= TAKE:
            cue = packet.data.get("gesture") if self.played != packet.order[0] else None
            self.played = packet.order[0]
            part = cue if cue and cue != self.part else _choice(
                self.part, self.prior, now, packet.heard_at(), self.spoke, random.random())
            self.prior, self.part = self.part, part
            self.clip.begin_take(part * TAKE)
            self.rate = .93 + .14 * random.random()
            self.start, elapsed = now, 0
        frame = self.clip.at(elapsed).to_ndarray(format="bgra")
        image = frame[:360]
        if not packet.data["speaking"] or now - self.spoke > .15:
            self.jaw = None
            return image
        # Ease the opening of the jaw. Favor the recorded shapes closest to
        # that opening, so teeth and facial hair travel with the lip contour.
        if self.jaw is None:
            self.opening = 0.
            self.tick = now - 1/24
        keep = math.exp(-min(.05, max(0., now - self.tick)) / .05)
        self.tick = now
        # The release view has a small opening before the mouth settles.
        opening = level or (1 if now - self.spoke < .05 else 0)
        self.opening = keep * self.opening + (1-keep) * opening
        weights = [max(.001, abs(i-self.opening))**-3 for i in range(4)]
        total = sum(weights)
        self.jaw = [w/total for w in weights] + [0.]
        if not level:
            self.jaw[4], self.jaw[1] = self.jaw[1], 0.
        # The outer gutter is the same skin in each aligned crop.
        target = image[128:252,250:398]
        total = self.jaw[0]
        for index, weight in enumerate(self.jaw[1:]):
            if weight < 1/255:
                continue
            total += weight
            left = index*160 + 6
            lips = frame[374:498,left:left+148]
            alpha = weight / total
            cv2.addWeighted(lips, alpha, target, 1-alpha, 0, dst=target)
        return image


class Display:
    """The media track is the sole owner of decoders and slide buffers."""
    def __init__(self, root=ROOT):
        self.root = root
        self.cameras = []
        self.performance = None
        self.clip = self.label = self.slide = None
        self.order = self.face = None

    def close(self):
        for camera in self.cameras:
            camera.close()
        self.cameras.clear()
        self.performance = None
        if self.clip:
            self.clip.close()
        self.clip = self.order = self.face = self.slide = self.label = None

    def _camera(self, packet, now):
        data = packet.data
        # A new cue on the same camera must not interrupt the current take.
        key = (data["portrait"], data["motion"], None if data["motion"] == "articulation" else data["camera_order"])
        if key != self.face:
            for video in self.cameras:
                video.close()
            self.cameras.clear()
            self.face = key
            self.performance = None
            if key[1] and key[1] != "stream":
                names = ("articulation",) if key[1]=="articulation" else ("listening","speaking")
                for state in names:
                    path = self.root / "motion" / f"{key[0]}-{state}.webm"
                    clip = Clip(path, loop=True)
                    self.cameras.append(clip)
                    if state == "articulation" and (clip.next.width, clip.next.height) == (640, 512):
                        self.performance = Performance(clip, now)
        if key[1] == "stream":
            return self._image(data["camera"]) if data["camera"] else None
        if not self.cameras:
            return
        if self.performance:
            return self.performance.at(packet, now)
        frames = [clip.at(now-packet.camera_start) for clip in self.cameras]
        if key[1] != "articulation":
            return frames[int(data["speaking"])].to_ndarray(format="bgra")
        grid = frames[0].to_ndarray(format="bgra")
        h,w = np.array(grid.shape[:2])//2
        row,column = divmod(packet.level(),2)
        return grid[row*h:(row+1)*h,column*w:(column+1)*w]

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
        camera = self._camera(packet,now)
        slide = self._presentation(packet,now)
        inline = slide is not None and camera is not None
        output = paint.canvas()
        if slide is not None:
            _place(output, slide, 0, 90 if inline else 0, 960 if inline else 1280, 540 if inline else 640)
        if camera is not None:
            _place(output,camera,980 if inline else 0,222 if inline else 0,280 if inline else 1280,158 if inline else 720)
        key = (packet.data["name"], 280 if inline else 480)
        if not self.label or self.label[0]!=key:
            self.label = key,paint.caption(*key)
        x,y = (980,402) if inline else (20,640)
        output[y:y+76,x:x+key[1]] = self.label[1]
        return output
