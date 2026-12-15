"""Guest lifecycle tests. Every connector operation is a local in-memory fixture."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event, Lock
import time
import unittest

from studio.org_meet import _Guest
from studio.org_meet_console import Permission, Session
from studio.org_meet_memory import Snapshot
from studio.org_meet_party import Party


NOW = 1_800_000_000
CODE = "abc-defg-hij"
KEIKO = _Guest("engineering", "Keiko Kim", "Engineering", 1)
ROMI = _Guest("marketing", "Romi Tejada", "Marketing")
AUDIO = {"type": "audio/mp3", "data": "YWJj"}


class Connector:
    def __init__(self):
        self.calls = []
        self.lock = Lock()
        self.routes = {KEIKO.name:"bot_k", ROMI.name:"bot_r"}
        self.states = {"/bot_k": "waiting_room", "/bot_r": "joining"}
        self.before = lambda path, body: None
        self.left = Event()

    def __call__(self, path, body=None, *, timeout):
        with self.lock:
            self.calls.append((path, body, timeout))
        self.before(path, body)
        if not path:
            return {"id": self.routes[body["bot_name"]], "deduplication_key": body["deduplication_key"]}
        if body is None:
            return {"id": path[1:], "state": self.states[path]}
        if path.endswith("/leave"):
            self.left.set()
        return {}

    def count(self, path):
        with self.lock:
            return sum(route == path for route, _, _ in self.calls)


class MeetPartyTest(unittest.TestCase):
    def setUp(self):
        self.api = Connector()
        self.now = NOW
        grant = Permission(1, True, NOW + 90, CODE, True, Snapshot(()), allow_guests=True)
        self.session = Session(None, grant)
        self.session.attach(self.api, "/bot_primary")
        self.party = Party(self.api, CODE, self.session, NOW + 3600, lambda:self.now)
        self.addCleanup(self.party.close)

    def states(self):
        return {row["id"]:row["state"] for row in self.party.status()}

    def joined(self):
        self.api.states["/bot_k"] = "joined_not_recording"
        self.party.invite((KEIKO,))
        self.assertIn(KEIKO.actor, self.party.poll())

    def block(self, path):
        entered, release = Event(), Event()
        self.addCleanup(release.set)

        def hold(route, body):
            if route == path:
                entered.set()
                if not release.wait(3):
                    raise TimeoutError()
        self.api.before = hold
        return entered, release

    def test_separate_members_admitted_only_on_confirmation(self):
        roster = (KEIKO, ROMI, KEIKO, _Guest("coordinator", "Aster Venn", "Coordinator"))
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(self.party.invite, [roster]*8))
        self.assertEqual(self.party.poll(), {})
        self.assertEqual(self.party.status(), [
            {"id": "engineering", "name": KEIKO.name, "state": "waiting"},
            {"id": "marketing", "name": ROMI.name, "state": "joining"}])
        for actor in (KEIKO.actor, ROMI.actor, "coordinator", "unknown"):
            self.assertFalse(self.party.output(actor, AUDIO))
        self.assertEqual(self.api.count(""), 2)
        for path, body, timeout in self.api.calls:
            if path:
                continue
            actor = KEIKO.actor if body["bot_name"] == KEIKO.name else ROMI.actor
            self.assertEqual(body["deduplication_key"], f"studio-aster-guest-{self.session.session}-{actor}")
            self.assertEqual(body["meeting_url"], "https://meet.google.com/" + CODE)
            self.assertEqual(body["metadata"], {"studio_shared_chat": "no"})
            self.assertEqual(body["recording_settings"], {"format": "none"})
            self.assertEqual(body["transcription_settings"], {"meeting_closed_captions": {}})
            self.assertEqual(body["automatic_leave_settings"], {
                "max_uptime_seconds": 90, "waiting_room_timeout_seconds": 90,
                "only_participant_in_meeting_timeout_seconds": 90})
            self.assertLessEqual(timeout, 4)
        self.now += 2.25
        self.api.states["/bot_k"] = "joined_not_recording"
        self.api.before = lambda route, body: setattr(self, "now", NOW + 2.5) if route == "/bot_k" else None
        first = KEIKO._replace(since=NOW*1000 + 2500)
        self.assertEqual(self.party.poll(), {KEIKO.actor:first})
        self.api.before = lambda *args: None
        self.now += 15
        self.api.states["/bot_r"] = "joined_recording"
        second = ROMI._replace(since=int(self.now*1000))
        self.assertEqual(self.party.poll(), {KEIKO.actor:first, ROMI.actor:second})
        for actor, route in ((KEIKO.actor, "/bot_k"), (ROMI.actor, "/bot_r")):
            self.assertTrue(self.party.output(actor, AUDIO))
            self.assertEqual([(path, body) for path, body, _ in self.api.calls[-2:]],
                             [(route, None), (route + "/output_audio", AUDIO)])
        self.party.close()
        self.party.close()
        self.assertEqual(self.api.count("/bot_k/leave"), 1)
        self.assertEqual(self.api.count("/bot_r/leave"), 1)
        self.assertEqual(self.states(), {KEIKO.actor:"ended", ROMI.actor:"ended"})
        self.assertFalse(self.session.leave_failed)
        self.assertFalse(any("primary" in p or "chat" in p or "transcript" in p for p, _, _ in self.api.calls))

    def test_guest_grant_code_and_expiry(self):
        grant = self.session.grant
        for update in ({"allow_guests": False}, {"code": "def-abcd-xyz"}, {}):
            self.session.grant = replace(grant, **update)
            if not update:
                self.now = grant.until
            self.party.invite((KEIKO,))
        self.assertEqual(self.party.poll(), {})
        self.assertEqual(self.party.status(), [])
        self.assertEqual(self.api.calls, [])

    def test_expiry_during_fresh_admission_check_prevents_output(self):
        self.joined()
        self.api.before = lambda *args: setattr(self, "now", NOW + 90)
        self.assertFalse(self.party.output(KEIKO.actor, AUDIO))
        self.assertEqual(self.api.count("/bot_k/output_audio"), 0)
        self.assertTrue(self.api.left.wait(1))
        self.assertEqual(self.party.poll(), {})

    def test_removal_detected_before_audio_no_reinvite(self):
        self.joined()
        self.api.states["/bot_k"] = "ended"
        self.assertFalse(self.party.output(KEIKO.actor, AUDIO))
        self.api.states["/bot_k"] = "joined_recording"
        self.party.invite((KEIKO,))
        self.assertEqual(self.party.poll(), {})
        self.party.close()
        self.assertEqual(self.api.count(""), 1)
        self.assertEqual(self.api.count("/bot_k/output_audio"), 0)
        self.assertEqual(self.api.count("/bot_k/leave"), 0)
        self.assertEqual(self.states()[KEIKO.actor], "ended")

    def test_loss_of_admission_is_terminal_and_fatal_error_does_not_affect_peer(self):
        self.joined()
        self.api.states["/bot_r"] = "fatal_error"
        self.party.invite((ROMI,))
        self.assertIn(KEIKO.actor, self.party.poll())
        self.assertEqual(self.states()[ROMI.actor], "error")
        self.assertTrue(self.party.output(KEIKO.actor, AUDIO))
        self.api.states["/bot_k"] = "waiting_room"
        self.assertEqual(self.party.poll(), {})
        self.api.states["/bot_k"] = "joined_recording"
        self.assertEqual(self.party.poll(), {})
        self.party.close()
        self.assertEqual(self.api.count("/bot_k/leave"), 1)
        self.assertEqual(self.api.count("/bot_r/leave"), 0)

    def test_cancel_and_close_while_create_in_flight(self):
        entered, release = self.block("")
        self.party.invite((KEIKO,))
        self.assertTrue(entered.wait(1))
        self.session.cancel.set()
        self.party.close()
        self.assertEqual(self.api.count("/bot_k/leave"), 0)
        self.assertTrue(self.session.leave_failed)
        self.assertEqual(self.states()[KEIKO.actor], "uncertain")
        release.set()
        self.assertTrue(self.api.left.wait(1))
        self.party.discard(KEIKO.actor)
        self.party.close()
        self.assertEqual([p for p, _, _ in self.api.calls], ["", "/bot_k/leave"])
        self.assertTrue(self.session.leave_failed)  # Unconfirmed at close, even if later cleaned up.

    def test_discard_during_join_without_cancelling_call(self):
        entered, release = self.block("")
        self.party.invite((KEIKO,))
        self.assertTrue(entered.wait(1))
        self.party.discard(KEIKO.actor)
        self.party.invite((KEIKO._replace(name="Replacement"),))
        release.set()
        self.assertTrue(self.api.left.wait(1))
        self.party.close()
        self.assertEqual(self.api.count(""), 1)
        self.assertEqual(self.api.count("/bot_k/leave"), 1)
        self.assertEqual(self.states()[KEIKO.actor], "ended")

    def test_discard_during_fresh_read_prevents_output(self):
        self.joined()
        entered, release = self.block("/bot_k")
        with ThreadPoolExecutor(1) as pool:
            output = pool.submit(self.party.output, KEIKO.actor, AUDIO)
            self.assertTrue(entered.wait(1))
            self.assertFalse(self.party.output(KEIKO.actor, AUDIO))
            self.party.discard(KEIKO.actor)
            release.set()
            self.assertFalse(output.result(timeout=1))
        self.party.close()
        self.assertEqual(self.api.count("/bot_k/output_audio"), 0)
        self.assertEqual(self.api.count("/bot_k/leave"), 1)

    def test_concurrent_close_and_late_create_within_grace(self):
        entered, release = self.block("")
        self.party.invite((KEIKO,))
        self.assertTrue(entered.wait(1))
        self.session.cancel.set()
        with ThreadPoolExecutor(4) as pool:
            closers = [pool.submit(self.party.close) for _ in range(4)]
            release.set()
            for closer in closers:
                closer.result(timeout=1)
        self.assertEqual(self.api.count("/bot_k/leave"), 1)
        self.assertEqual(self.states(), {KEIKO.actor:"ended"})
        self.assertFalse(self.session.leave_failed)

    def test_lost_audio_response_not_retried(self):
        self.joined()
        def fail(route, body):
            if route.endswith("/output_audio"):
                raise TimeoutError()
        self.api.before = fail
        self.assertFalse(self.party.output(KEIKO.actor, AUDIO))
        self.assertFalse(self.party.output(KEIKO.actor, AUDIO))
        self.party.invite((KEIKO,))
        self.assertEqual(self.party.poll(), {})
        self.party.close()
        self.assertEqual(self.states()[KEIKO.actor], "uncertain")
        self.assertEqual(self.api.count("/bot_k/output_audio"), 1)
        self.assertEqual(self.api.count("/bot_k/leave"), 1)

    def test_lost_create_response_no_retry(self):
        def fail(route, body):
            raise TimeoutError()
        self.api.before = fail
        self.party.invite((KEIKO,))
        self.assertEqual(self.party.poll(), {})
        self.party.invite((KEIKO,))
        self.party.close()
        self.assertTrue(self.session.leave_failed)
        self.assertEqual(self.states()[KEIKO.actor], "uncertain")
        self.assertEqual(self.api.count(""), 1)

    def test_malformed_and_primary_routes_are_never_used(self):
        self.api.routes = {KEIKO.name:"bot_primary", ROMI.name:"bot_bad/other"}
        self.party.invite((KEIKO, ROMI))
        self.assertEqual(self.party.poll(), {})
        self.assertFalse(self.party.output(KEIKO.actor, AUDIO))
        self.party.close()
        self.assertTrue(self.session.leave_failed)
        self.assertEqual(self.states(), {KEIKO.actor:"uncertain", ROMI.actor:"uncertain"})
        self.assertEqual([p for p, _, _ in self.api.calls], ["", ""])

    def test_cancel_is_sufficient_for_late_cleanup_even_before_close(self):
        entered, release = self.block("")
        self.party.invite((KEIKO,))
        self.assertTrue(entered.wait(1))
        self.session.cancel.set()
        release.set()
        self.assertTrue(self.api.left.wait(1))
        self.party.close()
        self.assertFalse(self.session.leave_failed)
        self.assertEqual(self.states()[KEIKO.actor], "ended")
        self.assertEqual([p for p, _, _ in self.api.calls], ["", "/bot_k/leave"])

    def test_second_guest_does_not_claim_or_leave_another_guest_route(self):
        self.joined()
        self.api.routes[ROMI.name] = "bot_k"
        self.party.invite((ROMI,))
        self.assertEqual(set(self.party.poll()), {KEIKO.actor})
        self.assertEqual(self.states()[ROMI.actor], "uncertain")
        self.assertFalse(self.party.output(ROMI.actor, AUDIO))
        self.assertEqual(self.api.count("/bot_k/leave"), 0)
        self.party.close()
        self.assertEqual(self.api.count("/bot_k/leave"), 1)
        self.assertTrue(self.session.leave_failed)

    def test_slow_successful_reads_confirm_admission_each_round(self):
        self.assertEqual(self.party.poll(), {})  # Aster already polled before the invitation.
        self.api.before = lambda path, body: time.sleep(.35) if path == "/bot_k" else None
        self.joined()
        time.sleep(.3)  # Normal interval between participant polls.
        self.assertIn(KEIKO.actor, self.party.poll())
        self.assertEqual(self.api.count("/bot_k"), 2)
        self.api.states["/bot_k"] = "leaving"
        self.assertEqual(self.party.poll(), {})
        self.assertFalse(self.party.output(KEIKO.actor, AUDIO))

    def test_withdrawal_during_poll_cannot_restore_admission(self):
        self.joined()
        entered, release = self.block("/bot_k")
        with ThreadPoolExecutor(1) as pool:
            roster = pool.submit(self.party.poll)
            self.assertTrue(entered.wait(1))
            self.party.discard(KEIKO.actor)
            release.set()
            self.assertEqual(roster.result(timeout=1), {})
        self.assertTrue(self.api.left.wait(1))
        self.assertEqual(self.party.poll(), {})
        self.assertFalse(self.party.output(KEIKO.actor, AUDIO))

    def test_slow_status_cannot_reuse_admission_or_hide_a_healthy_guest(self):
        self.joined()
        self.api.states["/bot_r"] = "joined_not_recording"
        self.party.invite((ROMI,))
        entered, release = self.block("/bot_k")
        self.assertEqual(set(self.party.poll()), {ROMI.actor})
        self.assertTrue(entered.is_set())
        self.assertEqual(self.states()[KEIKO.actor], "uncertain")
        self.assertFalse(self.party.output(KEIKO.actor, AUDIO))
        self.assertTrue(self.party.output(ROMI.actor, AUDIO))
        release.set()
        self.assertEqual(set(self.party.poll()), {KEIKO.actor, ROMI.actor})

    def test_non_audio_and_unexpected_body_fields_are_local_errors(self):
        self.joined()
        for body in (None, {}, dict(AUDIO, data=" "), dict(AUDIO, type="text"),
                     dict(AUDIO, extra="not part of the audio handoff")):
            self.assertFalse(self.party.output(KEIKO.actor, body))
        self.assertEqual(self.api.count("/bot_k/output_audio"), 0)
        self.assertTrue(self.party.output(KEIKO.actor, AUDIO))

    def test_lost_leave_response_reported_once(self):
        self.joined()
        def fail(route, body):
            if route.endswith("/leave"):
                raise TimeoutError()
        self.api.before = fail
        self.party.discard(KEIKO.actor)
        self.party.close()
        self.party.close()
        self.assertTrue(self.session.leave_failed)
        self.assertEqual(self.states()[KEIKO.actor], "uncertain")
        self.assertEqual(self.api.count("/bot_k/leave"), 1)


if __name__ == "__main__":
    unittest.main()
