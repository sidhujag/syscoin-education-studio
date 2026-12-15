"""Attendee event pages, entirely synthetic, including the loopback request wrapper."""
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from studio.org_meet import Attendee
from studio.org_meet_roster import Roster


ROUTE = "/bot_observer"
EVENTS = ROUTE + "/participant_events"
GUEST = "Keiko Tann"


def event(number, uid="device1", name="Reader", kind="join"):
    return dict(id=f"pe_{number}", participant_uuid=uid, participant_user_uuid=None,
                participant_is_host=False, participant_name=name, event_type=kind,
                timestamp_ms=1700000000000+number, event_data={})


def page(*events, cursor=None):
    link = None if cursor is None else "http://ignored.invalid/api/v1/bots" + EVENTS + "?cursor=" + cursor
    return dict(previous=None, next=link, results=list(events))


class MeetRoster(TestCase):
    def setUp(self):
        self.now = 1700000050
        self.api = Mock()
        self.roster = Roster(self.api, ROUTE, lambda:self.now)

    def test_silent_members_count_by_device_and_rejoins_do_not_inflate(self):
        self.api.return_value = page(event(1), event(2,"device2"), event(3,kind="speech_stop"),
                                     event(4,kind="screenshare_start"), event(5,kind="update"))
        self.assertEqual(self.roster.poll(()), 2)
        self.api.return_value["results"].append(event(6,kind="leave"))
        self.assertEqual(self.roster.poll(()), 2)
        self.api.assert_called_once()
        self.assertEqual(self.roster.poll((),force=True), 1)
        self.api.return_value["results"].extend([event(7), event(7)])
        self.now += 2
        self.assertEqual(self.roster.poll(()), 2)
        self.api.return_value["results"].extend([event(8,kind="leave"), event(9,"device2",kind="leave")])
        self.assertEqual(self.roster.poll((),force=True), 0)

    def test_no_confirmation_or_unavailable_never_reuses_a_previous_count(self):
        self.api.side_effect = [page(),page(event(1)),TimeoutError(),RuntimeError(),page(event(1))]
        self.assertIsNone(self.roster.poll(()))
        self.assertEqual(self.roster.poll((),force=True), 1)
        self.now += 2
        self.assertIsNone(self.roster.poll(()))
        self.assertIsNone(self.roster.poll(()))
        self.assertEqual(self.api.call_count, 3)
        self.assertIsNone(self.roster.poll((),force=True))
        self.assertEqual(self.roster.poll((),force=True), 1)

    def test_guests_need_one_exact_active_device_and_never_match_a_caption_by_name(self):
        self.api.return_value = page(event(1,"reader",GUEST+" Jr"),event(2,"aster","Aster Venn"))
        self.assertEqual(self.roster.poll(()), 1)
        self.assertIsNone(self.roster.poll((GUEST,)))
        self.api.return_value["results"].append(event(3,"guest","Keiko  Tann (Guest)"))
        self.assertEqual(self.roster.poll((GUEST,),force=True), 1)
        self.assertTrue(self.roster.is_studio({"speaker_uuid":"guest"}))
        self.assertTrue(self.roster.is_studio({"sender_uuid":"guest"}))
        for row in (None,{},{"speaker_name":GUEST},{"speaker_uuid":"reader","speaker_name":GUEST},
                    {"speaker_uuid":"guest2"},{"speaker_uuid":["guest"]}):
            self.assertFalse(self.roster.is_studio(row))
        self.api.return_value["results"].append(event(4,"guest",GUEST,"leave"))
        self.assertEqual(self.roster.poll(()), 1)
        self.assertTrue(self.roster.is_studio({"speaker_uuid":"guest"}))

    def test_two_devices_with_one_guest_name_cannot_be_disambiguated(self):
        self.api.return_value = page(event(1,"guest",GUEST),event(2,"reader",GUEST))
        self.assertIsNone(self.roster.poll((GUEST,)))
        self.assertFalse(self.roster.is_studio({"speaker_uuid":"reader"}))
        self.assertFalse(self.roster.is_studio({"speaker_uuid":"guest"}))

    def test_a_missing_second_guest_hides_the_count_but_known_captions_stay_suppressed(self):
        self.api.return_value = page(event(1,"guest",GUEST),event(2))
        self.assertIsNone(self.roster.poll((GUEST,"Another Guest")))
        self.assertTrue(self.roster.is_studio({"speaker_uuid":"guest"}))

    def test_malformed_or_disappearing_history_invalidates_the_count(self):
        for bad in ([],{},{"results":[]},page(None),page(event(1,kind="leave")),
                    page(event(1),event(2,kind="unknown")),page(event(1),event(2,uid="")),
                    page(event(1),dict(event(2),timestamp_ms=True)),page(event(1),cursor=""),
                    dict(page(event(1)),next="http://ignored.invalid/other?cursor=X")):
            with self.subTest(bad=bad):
                roster = Roster(Mock(return_value=bad), ROUTE, lambda:self.now)
                self.assertIsNone(roster.poll(()))
        self.api.side_effect = [page(event(1)),page(event(2)),page(event(2))]
        self.assertEqual(self.roster.poll(()), 1)
        self.assertIsNone(self.roster.poll((),force=True))
        self.assertEqual(self.roster.poll((),force=True), 1)

    def test_empty_continuations_and_conflicting_replays_are_incomplete(self):
        for tail in (page(),page(event(1,kind="leave"))):
            self.api.side_effect = [page(event(1),cursor="C"),tail]
            self.assertIsNone(self.roster.poll((),force=True))
        self.api.side_effect = [page(event(1)),page(event(1,kind="leave"))]
        self.assertEqual(self.roster.poll((),force=True),1)
        self.assertIsNone(self.roster.poll((),force=True))

    def test_large_histories_resume_after_a_bounded_poll_and_recheck_only_the_tail(self):
        pages = [page(event(n,str(n)),cursor=str(n)) for n in range(1,5)]
        self.api.side_effect = pages + [page(event(5,"5")),page(event(5,"5"),event(6,"1",kind="leave"))]
        self.assertIsNone(self.roster.poll(()))
        self.assertEqual(self.api.call_count, 4)
        self.now += 2
        self.assertEqual(self.roster.poll(()), 5)
        self.assertEqual(self.roster.poll((),force=True), 4)
        self.assertEqual([c.args[0] for c in self.api.call_args_list],
                         [EVENTS]+[EVENTS+"?cursor="+str(i) for i in (1,2,3,4,4)])

    def test_a_cycle_or_slow_poll_is_not_current(self):
        self.api.side_effect = [page(event(1),cursor="C"),page(event(2),cursor="C")]
        self.assertIsNone(self.roster.poll(()))
        self.api.side_effect = [page(event(1))]
        with patch("studio.org_meet_roster.time.monotonic",side_effect=[0,.1,.5]):
            self.assertIsNone(self.roster.poll((),force=True))
        self.assertAlmostEqual(self.api.call_args.kwargs["timeout"],.3)

    @patch("studio.org_meet.HTTPConnection")
    def test_real_connector_only_gets_the_opaque_cursor_on_its_local_events_route(self, connection):
        connection.return_value.getresponse.return_value.status = 200
        connection.return_value.getresponse.return_value.read.side_effect = [
            json.dumps(page(event(1),cursor="abc%2B%3D&other=lost")).encode(),
            json.dumps(page(event(2,"device2",GUEST))).encode()]
        roster = Roster(Attendee(8010,"fixture"), ROUTE, lambda:self.now)
        self.assertEqual(roster.poll((GUEST,)), 1)
        self.assertEqual(connection.call_count, 2)
        for call in connection.call_args_list:
            self.assertEqual(call.args, ("127.0.0.1",8010))
            self.assertTrue(0 < call.kwargs["timeout"] <= .4)
        self.assertEqual([c.args[:3] for c in connection.return_value.request.call_args_list],
                         [("GET","/api/v1/bots"+EVENTS+query,None) for query in ("","?cursor=abc%2B%3D")])
