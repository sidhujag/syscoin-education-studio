"""Offline owner controls. Real sessions with a blocked, synthetic participant."""
from dataclasses import replace
from unittest import TestCase

from studio import org_meet_console as console
from tests import test_org_meet_console as controls


class MeetGuestOptIn(TestCase):
    def setUp(self):
        f = self.fixture = controls.MeetConsole()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.runtime = f.f
        self.ctl = f.ctl

        def joined(room, *args, **kwargs):
            room.approved.progress("joined")
            f.entered.set()
            f.release.wait(5)

        f.attend.side_effect = joined

    def active(self):
        self.assertTrue(self.fixture.entered.wait(5))
        self.assertEqual(self.ctl.state()["state"], "joined")
        return self.fixture.attend.call_args.args[0].approved

    def end(self):
        state = self.fixture.finish()
        self.fixture.entered.clear()
        self.fixture.release.clear()
        self.assertFalse(state["allow_guests"])
        return state

    def test_legacy_and_explicitly_disabled_calls_do_not_authorize_guests(self):
        for request_id, options in (("first", {}), ("next", {"allow_guests": False})):
            self.ctl.action(self.fixture.request(request_id=request_id, **options))
            self.assertIs(self.active().grant.allow_guests, False)
            self.assertEqual(self.active().meet_guests, {})
            self.assertFalse(self.ctl.state()["allow_guests"])
            self.end()

    def test_guest_choice_requires_boolean_consent_and_current_meeting_setup(self):
        request = self.fixture.request(allow_guests=True, participant_mode='separate')
        self.assertTrue(self.ctl.state()["supports_guests"])
        for value in ("true", 1, 0, None, [], {}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.ctl.action(dict(request, allow_guests=value))
        for consent in (False, "yes", 1):
            with self.assertRaises(ValueError):
                self.ctl.action(dict(request, consent=consent))
        with self.assertRaises(console.Conflict):
            self.ctl.action(dict(request, revision="old"))
        self.runtime.now += 600
        with self.assertRaises(console.Conflict):
            self.ctl.action(request)
        self.fixture.connector.assert_not_called()
        self.fixture.attend.assert_not_called()

    def test_cached_shared_tile_permission_cannot_authorize_new_connections(self):
        with self.assertRaisesRegex(ValueError, "separate Meet"):
            self.ctl.action(self.fixture.request(allow_guests=True))
        self.fixture.attend.assert_not_called()

    def test_duplicate_join_cannot_change_or_replay_a_guest_grant(self):
        request = self.fixture.request(allow_guests=True, participant_mode='separate')
        self.ctl.action(request)
        session = self.active()
        self.assertIs(session.grant.allow_guests, True)
        self.assertTrue(self.ctl.action(dict(request))["allow_guests"])
        self.assertFalse(session.grant.shared_chat)
        self.assertFalse(session.grant.allow_search)
        self.assertIsNone(self.ctl.rejoin)
        with self.assertRaises(console.Conflict):
            self.ctl.action(dict(request, allow_guests=False))
        self.end()
        self.assertFalse(self.ctl.action(request)["active"])
        self.assertEqual(self.fixture.attend.call_count, 1)
        self.assertEqual(self.runtime.usage()["calls"], 0)

    def test_same_meeting_return_keeps_deadline_but_requires_new_guest_permission(self):
        self.ctl.action(self.fixture.request(allow_guests=True, participant_mode='separate', allow_rejoin=True, shared_chat=True,
                                        follow_discussion=True, use_memory=True, allow_search=True))
        first = self.active()
        first.meet_guests = {"member": "Example Speaker"}
        state = self.end()
        self.assertEqual(state["rejoin_until"], first.grant.until)
        self.ctl.perform("rejoin", state)
        second = self.active()
        self.assertIsNot(first, second)
        self.assertEqual(second.meet_guests, {})
        self.assertIs(second.grant.allow_guests, False)
        self.assertEqual(second.grant, replace(first.grant, allow_guests=False))
        self.assertFalse(self.ctl.state()["allow_guests"])
        self.end()
        self.assertEqual(self.fixture.attend.call_count, 2)

    def test_leave_revokes_guest_and_return_permissions_before_next_admission(self):
        self.ctl.action(self.fixture.request(allow_guests=True, participant_mode='separate', allow_rejoin=True))
        first = self.active()
        first.meet_guests["member"] = "Example Speaker"
        leaving = self.ctl.action({"action": "leave", "session": first.session})
        self.assertFalse(leaving["allow_guests"])
        self.assertEqual(leaving["rejoin_until"], 0)
        self.end()
        self.ctl.action(self.fixture.request(request_id="second", code="xyz-wxyz-xyz"))
        second = self.active()
        self.assertNotEqual(first.grant.code, second.grant.code)
        self.assertFalse(second.grant.allow_guests)
        self.assertEqual(second.meet_guests, {})
        self.end()
