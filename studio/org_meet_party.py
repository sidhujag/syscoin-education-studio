"""One supervised Attendee participant per invited guest. Only Aster reads captions."""
from dataclasses import dataclass, field
import re
import threading
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .org_meet import _Guest


_JOINED = ("joined_recording", "joined_not_recording")
_FINISHED = ("ended", "error", "uncertain")
_LEFT = ("leaving", "ended", "post_processing", "data_deleted", "fatal_error")
_STATUS_TIMEOUT = .5


@dataclass
class _Seat:
    guest: "_Guest"
    key: str
    state: str = "joining"
    route: str = ""
    polled: int = 0
    departed: bool = False
    done: bool = False
    io: threading.Lock = field(default_factory=threading.Lock)


class Party:
    """The caller authorizes the live roster. Workers own both creation and final cleanup."""

    def __init__(self, api, code, session, end, clock):
        self.api, self.code, self.session, self.clock = api, code, session, clock
        self.end = min(end, session.grant.until)
        self._condition = threading.Condition()
        self._seats: dict[str, _Seat] = {}
        self._round = 0
        self._closed = False
        self._settled = False

    def _active(self):
        return (not self._closed and not self.session.cancel.is_set() and self.clock() < self.end
                and self.session.grant.allow_guests is True and self.session.grant.code == self.code)

    def _live(self, seat):
        return self._active() and seat.state not in _FINISHED

    def invite(self, seats):
        """Reserve the actor before any IO. Ended seats are tombstones until the session ends."""
        with self._condition:
            if not self._active() or not re.fullmatch("[a-z]{3}-[a-z]{4}-[a-z]{3}", self.code):
                return
            for guest in seats:
                if not guest.actor or guest.actor == "coordinator" or guest.actor in self._seats:
                    continue
                key = f"studio-aster-guest-{self.session.session}-{guest.actor}"
                # A new seat must not spend its first status read on a pre-invite poll.
                seat = self._seats[guest.actor] = _Seat(guest._replace(since=0), key, polled=self._round)
                try:
                    threading.Thread(target=self._run, args=(seat,), daemon=True,
                                     name="Studio Meet guest").start()
                except RuntimeError:
                    seat.state, seat.done = "error", True

    def _join(self, seat):
        with self._condition:
            remaining = int(self.end - self.clock())
            if remaining < 1 or not self._live(seat):
                return False
        body = {"meeting_url": "https://meet.google.com/" + self.code, "bot_name": seat.guest.name,
                "deduplication_key": seat.key, "metadata": {"studio_shared_chat": "no"},
                "recording_settings": {"format": "none"},
                "transcription_settings": {"meeting_closed_captions": {}},
                "automatic_leave_settings": {"max_uptime_seconds": remaining,
                    "waiting_room_timeout_seconds": min(300, remaining),
                    "only_participant_in_meeting_timeout_seconds": min(120, remaining)}}
        try:
            bot = self.api("", body, timeout=min(4, remaining))
        except Exception:
            # A lost create response may leave a participant behind. Never retry it.
            bot = None
        ident = bot.get("id") if isinstance(bot, dict) else None
        route = "/" + ident if isinstance(ident, str) and re.fullmatch(r"bot_[\w-]+", ident) else ""
        with self._condition:
            primary = getattr(self.session, "_participant", None)
            if (not route or (primary and route == primary[1])
                    or any(s.route == route for s in self._seats.values())
                    or bot.get("deduplication_key", seat.key) != seat.key):
                self.session.leave_failed = True
                seat.state = "uncertain"
                return False
            # Publish even a late route to this worker's finally block.
            seat.route = route
            self._condition.notify_all()
            return self._live(seat)

    def _run(self, seat):
        try:
            if not self._join(seat):
                return
            while True:
                with self._condition:
                    while self._live(seat) and seat.polled >= self._round:
                        self._condition.wait(timeout=.25)
                    if not self._live(seat):
                        return
                    requested = self._round
                with seat.io:
                    self._observe(seat)
                with self._condition:
                    seat.polled = requested
                    self._condition.notify_all()
        finally:
            with self._condition:
                if seat.state not in _FINISHED:
                    seat.state = "ended"
                self._condition.notify_all()
            # This is the one and only leave path, including discard during a slow POST.
            if seat.route and not seat.departed:
                try:
                    self.api(seat.route + "/leave", {}, timeout=.7)
                except Exception:
                    self.session.leave_failed = True
                    with self._condition:
                        seat.state = "uncertain"
            with self._condition:
                seat.done = True
                self._condition.notify_all()

    def _observe(self, seat):
        """A create receipt or waiting room is never evidence of admission."""
        with self._condition:
            remaining = self.end - self.clock()
            if remaining <= 0 or not self._live(seat):
                return False
        try:
            info = self.api(seat.route, timeout=min(_STATUS_TIMEOUT, remaining))
        except Exception:
            info = None
        state = None
        if (isinstance(info, dict) and info.get("id", seat.route[1:]) == seat.route[1:]
                and info.get("deduplication_key", seat.key) == seat.key):
            state = info.get("state")
        with self._condition:
            if state in _LEFT:
                seat.departed = True
                seat.state = "error" if state == "fatal_error" else "ended"
            elif not self._live(seat):
                return False
            elif state in _JOINED:
                if seat.state != "joined":
                    seat.guest = seat.guest._replace(since=int(self.clock()*1000))
                seat.state = "joined"
            elif state in ("ready", "connecting", "joining", "waiting_room"):
                if seat.state == "joined":
                    seat.state = "ended"  # Losing admission requires a new supervised session.
                else:
                    seat.state = "waiting" if state == "waiting_room" else "joining"
            else:
                seat.state = "uncertain"
            self._condition.notify_all()
            return seat.state == "joined"

    def poll(self):
        """Perform status reads in parallel. Do not return a previous round's stale membership."""
        with self._condition:
            if not self._active():
                self._condition.notify_all()
                return {}
            self._round += 1
            requested = self._round
            self._condition.notify_all()
            # Allow one parallel status read plus time for workers to wake and publish.
            self._condition.wait_for(
                lambda: not self._active() or all(
                    s.polled >= requested or s.state in _FINISHED for s in self._seats.values()),
                timeout=min(_STATUS_TIMEOUT + .05, self.end - self.clock()))
            return {actor: s.guest for actor, s in self._seats.items()
                    if s.state == "joined" and s.polled >= requested and self._active()}

    def status(self):
        with self._condition:
            rows = []
            inactive = not self._active()
            for actor, seat in self._seats.items():
                pending = inactive and not seat.done and not seat.departed
                stale = seat.state == "joined" and seat.polled < self._round
                state = "uncertain" if pending or stale else seat.state
                rows.append(dict(id=actor, name=seat.guest.name, state=state))
            return rows

    def output(self, actor, body, *, permitted=None):
        """Verify admission immediately before this one audio handoff. Never use another route."""
        with self._condition:
            seat = self._seats.get(actor)
            if (not seat or seat.state != "joined" or not self._live(seat)
                    or not isinstance(body, dict) or set(body) != {"type", "data"}
                    or body.get("type") != "audio/mp3"
                    or not isinstance(body.get("data"), str) or not body["data"].strip()):
                return False
        if not seat.io.acquire(blocking=False):
            return False
        try:
            if not self._observe(seat):
                return False
            # The status request can outlast a Stop or a roster change.
            # No database transaction may span the request itself.
            if permitted is not None and not permitted(seat.guest):
                self.discard(actor)
                return False
            with self._condition:
                remaining = self.end - self.clock()
                if remaining <= 0 or not self._live(seat) or seat.state != "joined":
                    return False
            try:
                self.api(seat.route + "/output_audio", body, timeout=min(2, remaining))
            except Exception:
                with self._condition:
                    seat.state = "uncertain"
                    self._condition.notify_all()
                return False
            return True
        finally:
            seat.io.release()

    def discard(self, actor):
        """A retired or changed member cannot regain this seat by being invited again."""
        with self._condition:
            seat = self._seats.get(actor)
            if seat and seat.state not in _FINISHED:
                seat.state = "ended"
                self._condition.notify_all()

    def close(self):
        """Bound the controller's wait even if the connector stalls during creation."""
        with self._condition:
            if self._closed:
                self._condition.wait_for(lambda: self._settled, timeout=.85)
                return
            self._closed = True
            for seat in self._seats.values():
                if seat.state not in _FINISHED:
                    seat.state = "ended"
            self._condition.notify_all()
            # A slow create still belongs to its worker. Give it a short grace
            # period, then report uncertainty even while cleanup continues.
            deadline = time.monotonic() + .8
            self._condition.wait_for(
                lambda: all(s.done or s.route for s in self._seats.values()), timeout=.35)
            self._condition.wait_for(
                lambda: all(s.done or not s.route for s in self._seats.values()),
                timeout=max(0, deadline - time.monotonic()))
            if any(not s.done and not s.departed for s in self._seats.values()):
                self.session.leave_failed = True
            self._settled = True
            self._condition.notify_all()
