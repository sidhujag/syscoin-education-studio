"""Loopback transport to the participant container on the Meet host."""
import json
import re
import secrets
from abc import ABC, abstractmethod
from http.client import HTTPConnection, HTTPException
from urllib.parse import parse_qs, urlencode, urlsplit


STAGE_ORIGIN = "wss://studio-voice.internal:8443"


class Attendee:
    """Only the paired participant service. No redirects, cookies or automatic retries."""
    supports_roster = True
    supports_presentations = True
    def __init__(self, port, token):
        self.port = port
        self.token = token

    def __call__(self, path, body=None, *, timeout=None):
        # Optional chat must not stall caption polling for a full request timeout.
        conn = HTTPConnection("127.0.0.1", self.port, timeout=timeout or (.5 if path.endswith("/chat_messages") else 4))
        try:
            headers = {"Authorization": "Token " + self.token, "Content-Type": "application/json"}
            conn.request("GET" if body is None else "POST", "/api/v1/bots" + path,
                         None if body is None else json.dumps(body), headers)
            response = conn.getresponse()
            if not 200 <= response.status < 300:
                raise RuntimeError(f"Local participant service returned {response.status}")
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise RuntimeError("Unexpected participant response size")
            return json.loads(raw) if raw.strip() else {}
        finally:
            conn.close()


# Attendee edcbb5e BotEventManager.get_in_meeting_states_q_filter counts
# even leaving and post_processing against the project concurrency limit.
_OCCUPIED=("joining","joined_recording","joined_not_recording","waiting_room",
           "joined_recording_paused","joining_breakout_room","leaving_breakout_room",
           "joined_recording_permission_denied","leaving","post_processing",
           "connecting","connected","disconnecting")


class ParticipantProvider(ABC):
    """One trusted participant service. The watcher owns policy and media.

    A service supplies its own stable participant namespace, including on
    reconnect. Calls must never retry a create or redirect a departure.
    """
    namespace = ""
    supports_roster = False
    supports_presentations = False

    def owns(self, bot):
        return bool(isinstance(bot, str) and bot.partition("_")[0] == self.namespace
                    and re.fullmatch(r"[a-z0-9]+_[a-zA-Z0-9_-]+", bot))

    @abstractmethod
    def check_ready(self):
        """Check the authenticated project or raise."""

    @abstractmethod
    def openings(self, capacity, tickets):
        """Count remaining slots including local reservations."""

    @abstractmethod
    def create(self, *, ticket, link, name, remaining, audio, presentation):
        """Request admission once, without recording. Return the participant ID."""

    @abstractmethod
    def status(self, bot, *, timeout=None):
        """Return pending, joined, leaving, ended or failed."""

    @abstractmethod
    def leave(self, bot):
        """Only ended confirms departure."""

    def observations(self, bot, since):
        """Optional caption and participant events, normalized for the existing relay."""
        raise NotImplementedError

    def updates(self, bot, since, transcript_since):
        """Providers that read both feeds together use their common cursor."""
        return self.observations(bot, since)


def participants(api):
    """Both the paired server and the operator command speak Attendee."""
    return api if isinstance(api, ParticipantProvider) else AttendeeProvider(api)


class AttendeeProvider(ParticipantProvider):
    namespace = "bot"

    def __init__(self, api):
        self.api = api
        self.supports_roster = getattr(api, "supports_roster", False) is True
        self.supports_presentations = getattr(api, "supports_presentations", False) is True

    def check_ready(self):
        # A health endpoint alone cannot verify the project. Do not list visits.
        page=self.api("?deduplication_key=studio-readiness-"+secrets.token_hex(16))
        if page.get("results")!=[] or page.get("next"):
            raise ValueError()

    def openings(self, capacity, tickets):
        page=self.api("?"+"&".join("states="+state for state in _OCCUPIED))
        rows=page["results"]
        if not isinstance(rows,list) or any(row["state"] not in _OCCUPIED for row in rows):
            raise ValueError()
        if page.get("next"):
            return 0
        pending={"studio-"+ticket for ticket in tickets}
        for row in rows:
            pending.discard(row.get("deduplication_key"))
        return max(0,capacity-len(rows)-len(pending))

    def create(self, *, ticket, link, name, remaining, audio, presentation, stage=None):
        from . import cloud_presentation
        plan=dict(bot_name=name,meeting_url=link,
                  deduplication_key="studio-"+ticket,
                  recording_settings={"format":"none"},
                  websocket_settings={"audio":{"url":audio,"sample_rate":24000}},
                  automatic_leave_settings={"max_uptime_seconds":remaining,
                      "waiting_room_timeout_seconds":min(300,remaining),
                      "only_participant_in_meeting_timeout_seconds":120})
        if self.supports_roster:
            # A quiet audience or a long screenshare is not a departure.
            # Do not let the adapter's default silence policy end the visit.
            plan["automatic_leave_settings"]["silence_timeout_seconds"]=remaining
            plan["recording_settings"]["record_participant_speech_start_stop_events"]=True
        if presentation:
            plan["websocket_settings"]["per_participant_video"]=cloud_presentation.settings(presentation)
        if stage:
            if not re.fullmatch(r"https://studio-voice\.internal:8443/studio-stage/[a-zA-Z0-9_-]{43}", stage):
                raise ValueError("Expected a private Meet stage.")
            plan["voice_agent_settings"] = {"url": stage}
        return self.api("",plan)["id"]

    @staticmethod
    def _state(state):
        if state in ("joined_recording","joined_not_recording"):
            return "joined"
        if state in ("post_processing","ended","data_deleted"):
            return "ended"
        return {"leaving":"leaving","fatal_error":"failed"}.get(state,"pending")

    def status(self, bot, *, timeout=None):
        result=self.api("/"+bot,timeout=timeout) if timeout is not None else self.api("/"+bot)
        return self._state(result["state"])

    def leave(self, bot):
        result=self.api("/"+bot+"/leave",{}) or {}
        return self._state(result.get("state"))

    def observations(self, bot, since):
        return self.updates(bot, since, since)

    def updates(self, bot, since, transcript_since):
        # A caption interruption must not hide a host exit. Keep that cursor
        # behind so a later fetch can still reconcile the missing words.
        path="/"+bot
        query="?"+urlencode({"updated_after":transcript_since}) if transcript_since else ""
        try:
            rows=self.api(path+"/transcript"+query,timeout=.7)
            if not isinstance(rows,list) or any(not isinstance(row,dict) for row in rows):
                rows=None
        except (OSError, HTTPException, ValueError, RuntimeError):
            rows=None
        # Rebuild the route on the original participant even when paged.
        events=[]
        params={"after":since} if since else {}
        for _ in range(12):
            query="?"+urlencode(params) if params else ""
            page=self.api(path+"/participant_events"+query,timeout=.7)
            if not isinstance(page,dict) or not isinstance(page.get("results"),list):
                raise ValueError("Missing participants.")
            events.extend(page["results"])
            if not page.get("next"):
                return rows,events
            cursor,=parse_qs(urlsplit(page["next"]).query)["cursor"]
            if not cursor or len(cursor)>512:
                raise ValueError("Invalid participant cursor.")
            params["cursor"]=cursor
        raise ValueError("Incomplete participant history.")
