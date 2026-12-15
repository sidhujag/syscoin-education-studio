"""Ephemeral attendance for one Meet observer. Exposes a count and a self-speech check."""
from http.client import HTTPException
import time
from urllib.parse import parse_qs, urlencode, urlsplit


_INTERVAL = 2
_BUDGET = .4
_PAGES = 4
_OTHER = {"speech_start", "speech_stop", "screenshare_start", "screenshare_stop", "update"}


def _name(value):
    if not isinstance(value, str):
        return ""
    return " ".join(value.casefold().split()).removesuffix(" (guest)")


def _event(row):
    if not isinstance(row, dict):
        raise ValueError
    ident, kind = row["id"], row["event_type"]
    uid, stamp = row["participant_uuid"], row["timestamp_ms"]
    if (not isinstance(ident, str) or not ident.strip() or not isinstance(uid, str) or not uid.strip()
            or type(stamp) is not int or not 0 <= stamp < 2**63
            or (kind not in ("join", "leave") and kind not in _OTHER)):
        raise ValueError
    return ident, kind, uid, stamp, _name(row.get("participant_name"))


class Roster:
    """Follow Attendee's creation-order cursor. /participants includes past attendees."""

    def __init__(self, api, route, clock):
        self.api, self.clock = api, clock
        self.path = route + "/participant_events"
        self._checked = None
        self._count = None
        self._guests = ()
        self._studio = set()
        self._reset()

    def _reset(self):
        self._page = self.path
        self._prefix = []
        self._visited = set()
        self._active = {}
        self._seen = {}

    def _next(self, url):
        # Never follow an absolute URL or pass through any other query parameters.
        if not isinstance(url, str) or not 0 < len(url) <= 4096:
            raise ValueError
        parts = urlsplit(url)
        if parts.path not in ("", self.path, "/api/v1/bots" + self.path):
            raise ValueError
        cursor, = parse_qs(parts.query, max_num_fields=8)["cursor"]
        return self.path + "?" + urlencode({"cursor": cursor})

    def _read(self, page):
        if not isinstance(page, dict) or "next" not in page or not isinstance(page.get("results"), list):
            raise ValueError
        rows = page["results"]
        if len(rows) > 25 or (not rows and (self._page != self.path or page["next"] is not None)):
            raise ValueError
        # The last page has no next cursor. Recheck its prefix and process
        # only appended events; timestamp_ms is not the API's created_at.
        events = [_event(row) for row in rows]
        if events[:len(self._prefix)] != self._prefix:
            raise ValueError
        for ident, kind, uid, stamp, name in events[len(self._prefix):]:
            if kind in _OTHER:
                continue
            if ident in self._seen:
                if self._seen[ident] != (kind,uid,stamp):
                    raise ValueError
                continue
            self._seen[ident] = (kind,uid,stamp)
            if kind == "join":
                self._active[uid] = name
            else:
                del self._active[uid]  # A missing join means the history is incomplete.
        if page["next"] is None:
            self._prefix = events
            return True
        self._visited.add(self._page)
        self._page = self._next(page["next"])
        if self._page in self._visited:
            raise ValueError
        self._prefix = []
        return False

    def _others(self, guests):
        # Attendee omits the observer. Names bind admitted guests to their
        # meeting device IDs, never to a speaker by a partial name match.
        if not self._seen or len(set(guests)) != len(guests) or "" in guests:
            return None
        complete = True
        for name in guests:
            ids = [uid for uid, label in self._active.items() if label == name]
            if len(ids) == 1:
                self._studio.add(ids[0])
            else:
                complete = False
        if not complete:
            return None
        return sum(uid not in self._studio and name != "aster venn" for uid, name in self._active.items())

    def poll(self, guest_names: tuple[str, ...], *, force=False) -> int | None:
        guests = tuple(_name(name) for name in guest_names)
        now = self.clock()
        if (not force and guests == self._guests and self._checked is not None
                and 0 <= now - self._checked < _INTERVAL):
            return self._count
        self._checked, self._guests, self._count = now, guests, None
        deadline = time.monotonic() + _BUDGET
        try:
            for _ in range(_PAGES):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                page = self.api(self._page, timeout=remaining)
                if self._read(page):
                    if time.monotonic() <= deadline and 0 <= self.clock() - now < _INTERVAL:
                        self._count = self._others(guests)
                    break
        except (OSError, HTTPException, RuntimeError):
            pass  # Retry this page later. Never reuse a count after a failed read.
        except (ValueError, TypeError, KeyError):
            self._reset()
        return self._count

    def is_studio(self, row: dict) -> bool:
        """Suppress only known participant UUIDs, including delayed captions after exit."""
        if not isinstance(row, dict):
            return False
        uid = row.get("speaker_uuid") or row.get("sender_uuid")
        return isinstance(uid, str) and uid in self._studio
