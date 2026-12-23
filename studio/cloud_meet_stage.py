"""One optional, output-only visual stream belonging to one admitted Meet visit."""
import asyncio
from collections import deque
import contextlib
import json
import logging
import os
import struct
import time

from . import call_media, cloud_calendar, cloud_voice, org_attendance, org_store
from .attendee import AttendeeProvider, STAGE_ORIGIN

LOG = logging.getLogger(__name__)
TURN_WINDOW = 1.4


def speech_pose(pcm):
    """A coarse mouth shape for the current 24 kHz mono playout window."""
    count = len(pcm) // 2
    if not count:
        return 0
    energy = sum(x*x for x, in struct.iter_unpack("<h", pcm))
    rms = (energy / count)**.5 / 32768
    if rms < .01:
        return 0
    level = 3 if rms >= .14 else 2 if rms >= .05 else 1

    # Match the browser. Average to 8 kHz, then compare the energy in
    # first and second differences. No samples survive this window.
    if count < 240:
        return level
    power = slope = bend = last = delta = 0
    for i, (a, b, c) in enumerate(struct.iter_unpack("<hhh", memoryview(pcm)[:count//3*6])):
        value = a + b + c
        step = value - last
        power += value * value
        if i:
            slope += step * step
        if i > 1:
            bend += (step - delta)**2
        last, delta = value, step
    # A pure tone has nearly equal ratios. Use its amplitude instead.
    if not slope:
        return level
    brightness = slope / power
    upper = bend / slope
    if upper <= brightness + .04:
        return level
    if upper > .9 + .5 * brightness:
        return 2
    return 3 if brightness > .13 else 1


@contextlib.asynccontextmanager
async def open_stage(api, lobby, invite):
    # Only the paired participant appliance has this renderer. Keep ordinary
    # Meet hosts and alternate providers on their existing admission path.
    if (os.getenv("STUDIO_MEET_STAGE") != "1" or not isinstance(api, AttendeeProvider)
            or getattr(lobby, "origin", None) != STAGE_ORIGIN
            or getattr(lobby, "stage_ready", False) is not True):
        yield None
        return
    async with lobby.slot(stage=True) as (url, connected):
        stage = Stage(invite, url, connected)
        try:
            yield stage
        finally:
            stage.stop()
            if stage.task:
                await asyncio.gather(stage.task, return_exceptions=True)


def current_visit(db, service, invite, bot, revision):
    """Shared check for incoming screens and the outgoing stage."""
    now = int(time.time())
    call, _ = cloud_voice.current(db, service, invite.ticket, now, revision=revision)
    cloud_calendar.verify(db, invite.actor, invite.address, config=service.config)
    if (call["channel"] == "Meet" and call["actor"] == invite.actor and call["room"] == invite.room
            and org_attendance.allowed(db, invite.ticket, now)
            and db.execute("""SELECT 1 FROM org_attendance
                WHERE ticket=? AND actor=? AND room=? AND binding=? AND bot=?""",
                (invite.ticket, invite.actor, invite.room, invite.binding, bot)).fetchone()):
        return call


class Stage:
    """An output-only screen and camera. No sound, transcripts or owner capture.

    The page keeps its own approved assets. Send the speaking state of frames
    actually forwarded to Attendee and the latest committed demonstration.
    """
    def __init__(self, invite, url, connected):
        self.invite = invite
        self.url = url
        self.connected = connected
        self.camera = self.present = self.worker = False
        self.articulated = False
        self.levels = deque()
        self.ack_until = self.play_until = self.attending_until = 0
        self.changed = asyncio.Event()
        self.task = self.deck = self.request = None
        self.sequence = self.camera_order = 0
        self.visible = False
        self.latest = None
        self.camera_request = self.gesture = None

    def permission(self, db):
        from . import org_arrival_mail
        options = call_media.media_options(db, self.invite.actor)
        self.worker = self.invite.actor in org_arrival_mail.external(db)
        self.camera = bool(options["camera"] and options["motion"])
        self.present = options["present"]
        self.portrait, self.binding = options["portrait"], options["binding"]
        self.grants = options["grants"]


    def offer(self, profile):
        if self.present or self.camera:
            call_media.offer(profile, camera=self.camera, share=self.present, worker=self.worker)

    def start(self, service, bot, name, authorize):
        self.task = asyncio.create_task(self._stream(service, bot, name, authorize))

    def stop(self):
        self.ack_until = self.attending_until = 0
        self.articulated = False
        self.levels.clear()
        self.deck = self.latest = None
        if self.task:
            self.task.cancel()

    @property
    def ready(self):
        return self.ack_until > time.monotonic()

    def permitted(self, options, *, camera=False, stop=False):
        # Check the particular output, including revocations between polls.
        output = "camera" if camera else "present"
        return (self._permitted(options, output) and (stop or self.ready))

    def _permitted(self, options, output):
        return (options["binding"] == self.binding and getattr(self, output) and options[output]
                and self.grants[output] == options["grants"][output])

    def listening(self):
        """A turn edge for this visible performance, with no speaker data."""
        if self.visible and self.articulated:
            now = time.monotonic()
            if now >= self.attending_until:
                self.changed.set()  # First sound, never every partial caption.
            self.attending_until = now + TURN_WINDOW

    def _heard_at(self):
        # Timestamp the turn, not the refresh carrying it. Use the same clock as the speech cues.
        if not self.attending_until:
            return 0
        elapsed = time.monotonic() - (self.attending_until - TURN_WINDOW)
        return int((time.time() - elapsed) * 1000)

    def played(self, until, frame):
        now = time.monotonic()
        if now >= self.play_until:
            self.changed.set()
        self.play_until = max(now + .25, until)
        if not self.articulated:
            return
        # Floor.claim_frame reserves 180 ms of quiet after the last queued
        # sample. Only keep coarse levels, never the forwarded 24 kHz PCM.
        start = until - .18 - len(frame) / 48000
        for offset in range(0, len(frame), 2400):
            at = start + offset / 48000
            if at > now + 10 or len(self.levels) >= 200:
                break
            level = speech_pose(frame[offset:offset+2400])
            # Coalesce shorter deltas into ~50 ms windows.
            if self.levels and at - self.levels[-1][0] < .049:
                at, prior = self.levels.pop()
                level = max(level, prior)
            self.levels.append((at, level))

    def _upcoming(self, expires):
        now = time.monotonic()
        while self.levels and self.levels[0][0] < now - .1:
            self.levels.popleft()
        clock = time.time() - now
        return [[round((clock + at) * 1000), level] for at, level in self.levels
                if at < now + .5 and clock + at < expires]

    def image(self, data):
        """The newest frame belongs only to this visible camera and this grant."""
        if self.visible and self.camera:
            from . import client_media
            with contextlib.suppress(ValueError):
                if isinstance(data, str) and len(data) <= 245760 and client_media._jpeg(data):
                    self.latest = (time.monotonic(), data)

    def show_camera(self, visible, request, gesture=None):
        if request != self.camera_request and (not visible or self.camera and self.ready):
            self.camera_request = request
            self.latest = None
            self.gesture = gesture if visible else None
            self.camera_order += 1
            if self.visible != visible:
                self.visible = visible
                self.attending_until = 0
                self.levels.clear()
                self.articulated = False
            self.changed.set()

    def show(self, deck, request):
        if request != self.request and (self.present and self.ready or deck is None):
            self.request = request
            self.deck = deck
            self.sequence += 1
            self.changed.set()

    def _current(self, service, bot, authorize):
        invite = self.invite
        if authorize:
            authorize()
        revision = service.vault.metadata()["revision"]
        with org_store.database(service.swarm.db_path) as db:
            call = current_visit(db, service, invite, bot, revision)
            if call is None:
                raise org_store.Conflict("The Meet visit changed.")
            attendance = db.execute("SELECT expires FROM org_attendance WHERE ticket=?",
                                    (invite.ticket,)).fetchone()
            return call_media.media_options(db, invite.actor), min(attendance[0], call["expires"])

    async def _stream(self, service, bot, name, authorize):
        try:
            peer = await asyncio.shield(self.connected)
            while True:
                self.changed.clear()
                # Snapshot the deck *before* checking permission. A replacement
                # that arrives during a read always needs its own check.
                deck, number, request = self.deck, self.sequence, self.request
                camera_order = self.camera_order
                start = time.time()
                opts, end = await asyncio.to_thread(self._current, service, bot, authorize)
                self.camera = self._permitted(opts, "camera")
                self.present = self._permitted(opts, "present")
                if not self.present:
                    deck = self.deck = None
                expires = min(end, start + 3)
                if not (self.camera or self.present) or time.time() >= expires:
                    return
                if camera_order != self.camera_order or number != self.sequence:
                    continue
                if not self.camera and self.visible:
                    self.show_camera(False, None)
                motion = self.visible and self.camera and opts.get("motion")
                self.articulated = bool(motion and "articulation" in motion)
                if not self.articulated:
                    self.levels.clear()
                live = bool(motion and "stream" in motion)
                packet = dict(name=name, portrait=self.portrait if motion and not live else "", camera_order=self.camera_order,
                              motion="stream" if live else "articulation" if self.articulated else bool(motion),
                              sequence=number, deck=deck, expires=int(expires * 1000))
                sharing = deck == {"screen": True}
                if sharing:
                    from . import cloud_screen
                    try:
                        packet["frame"] = await asyncio.to_thread(
                            cloud_screen.read, service, self.invite.ticket, request, meeting=True)
                    except ValueError:
                        # A stop or replacement can overtake this frame's read.
                        # Drop the picture and recheck both grants on the next poll.
                        packet["frame"] = None
                    if self.changed.is_set():
                        continue
                if self.articulated and self.gesture:
                    packet["gesture"] = self.gesture
                # Use the same authorized snapshot between polls, with its
                # original deadline. A changed deck must pass a new check.
                while True:
                    if live:
                        packet["camera"] = (self.latest[1] if self.latest and
                                            time.monotonic()-self.latest[0] < .5 else None)
                    packet["speaking"] = time.monotonic() < self.play_until
                    if self.articulated:
                        packet["levels"] = self._upcoming(expires)
                        packet["heard_at"] = self._heard_at()
                    async with asyncio.timeout(2):
                        await peer.send(json.dumps(packet, ensure_ascii=False))
                        status = await peer.recv()
                        if status not in ("waiting", "rendered"):
                            return
                    self.ack_until = time.monotonic() + min(2, expires - time.time()) if status == "rendered" else 0
                    delay = self.play_until-time.monotonic() if packet["speaking"] else 1
                    rapid = live or self.articulated and packet["speaking"]
                    if sharing:
                        delay = min(.2,delay)
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(self.changed.wait(), 1/25 if live else
                                               .05 if rapid else min(1, max(.05, delay)))
                    if not rapid or self.changed.is_set() or time.time() >= min(start+(.2 if sharing else 1), expires):
                        break
        except Exception:
            # No provider or browser error bodies, URLs or credentials in logs.
            LOG.warning("Meet visuals stopped. Audio and receipts continue.")
        finally:
            self.articulated = False
            self.levels.clear()
            self.deck = None
            self.ack_until = 0
            if self.connected.done() and not self.connected.cancelled():
                await self.connected.result().close()
