"""Exercise Meet owner controls with disposable SQLite, real worker threads and a local fake."""
from threading import Event, current_thread
from unittest import TestCase
from unittest.mock import Mock, call, patch

from studio import org_meet, org_meet_console as console, org_meet_memory
from tests import test_org_runtime as scripted


CODE = "abc-defg-hij"


class MeetConsole(TestCase):
    def setUp(self):
        self.f = scripted.OrganizationRuntime()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()  # Blocks sockets, DNS, subprocesses and model requests.
        self.f.stop()
        self.clock = lambda: self.f.now
        self.api = Mock(return_value={"results": []})
        self.workers = []
        self.started = Event()
        self.release = Event()
        self.entered = Event()
        self.ctl = console.Controller(self.f.swarm, clock=self.clock)
        self.configured = self.enterContext(patch.object(console.Controller, "_configured", return_value=True))
        self.check = self.enterContext(patch.object(console.Controller, "_check", return_value=None))
        self.connector = self.enterContext(patch.object(console.Controller, "_api", side_effect=self.connect))
        self.attend = self.enterContext(patch.object(org_meet, "attend"))
        for name in ("audio", "Attendee", "provider_ready"):
            blocked = self.enterContext(patch.object(org_meet, name, side_effect=AssertionError("Offline only")))
            self.addCleanup(blocked.assert_not_called)
        self.addCleanup(self.f.request.assert_not_called)
        self.addCleanup(self.shutdown)

    def connect(self):
        self.workers.append(current_thread())
        self.started.set()
        return self.api

    def shutdown(self):
        self.release.set()
        self.ctl.close()
        for worker in self.workers:
            worker.join(5)
            self.assertFalse(worker.is_alive())

    def request(self, **options):
        state = self.ctl.action({"action": "check"})
        self.assertTrue(state["ready"])
        request = dict(action="join", code=CODE, consent=True, request_id="synthetic-join",
                       revision=state["revision"], enabled=state["enabled"], epoch=state["epoch"])
        request.update(options)
        return request

    def finish(self):
        self.release.set()
        self.assertTrue(self.started.wait(5))
        self.workers[-1].join(5)
        self.assertFalse(self.workers[-1].is_alive())
        self.started.clear()
        state = self.ctl.state()
        self.assertFalse(state["active"])
        return state

    def lesson(self, body):
        return self.f.owner_action("remember", scope="personal", member_id="coordinator",
                                   title="Approved excerpt", kind="lesson", body=body,
                                   source=org_meet_memory.SOURCE)["note_id"]

    def test_stopped_owner_can_join_one_selected_meeting_without_starting_the_team(self):
        self.lesson("Keep the second estimate provisional.")
        self.assertFalse(self.ctl.state()["ready"])
        self.connector.assert_not_called()
        self.check.assert_not_called()
        self.attend.assert_not_called()
        request = self.request(code="https://meet.google.com/" + CODE)
        self.ctl.action(request)
        state = self.finish()
        self.assertEqual(state["state"], "ended")
        self.assertFalse(state["enabled"])
        self.assertEqual(state["rejoin_until"], 0)
        self.assertNotIn(CODE, str(state))
        room, api, code, _ = self.attend.call_args.args
        self.assertIs(api, self.api)
        self.assertEqual(code, CODE)
        self.assertTrue(room.rehearsal)
        self.assertFalse(room.one_on_one)
        self.assertFalse(self.attend.call_args.kwargs["shared_chat"])
        self.assertEqual(room.approved.bodies, ())
        self.assertEqual(self.f.usage()["calls"], 0)
        self.assertFalse(self.f.rows("SELECT 1 FROM org_receipts WHERE request_id=?", request["request_id"]))

    def test_follow_discussion_is_scoped_to_this_grant_with_local_timing_only(self):
        def joined(room, api, *args, **kwargs):
            room.approved.progress("joined")
            room.approved.voice_queued(3.25, .75)
            self.entered.set()
            self.release.wait(5)
        self.attend.side_effect = joined
        with self.assertRaises(ValueError):
            self.ctl.action(self.request(follow_discussion="true"))
        self.ctl.action(self.request(follow_discussion=True,allow_rejoin=True))
        self.assertTrue(self.entered.wait(5))
        self.assertTrue(self.attend.call_args.args[0].follow_discussion)
        self.assertTrue(self.ctl.rejoin.follow_discussion)
        state = self.ctl.state()
        self.assertTrue(state["follow_discussion"])
        self.assertEqual(state["voice_hint"], console._VOICE_HINTS["queued"])
        self.assertIn("Audio queued in 4.0s", state["voice_timing"])
        self.ctl.active.voice("listening")
        self.assertEqual(self.ctl.state()["voice_timing"], "")
        self.assertFalse(self.attend.call_args.kwargs["shared_chat"])
        ended = self.finish()
        self.assertFalse(ended["follow_discussion"])
        self.assertEqual(ended["voice_timing"], "")
        self.assertEqual(ended["voice_hint"], "")

    def test_last_call_used_between_preflight_and_join(self):
        self.f.update("UPDATE org_control SET budget=1")
        data = self.request()
        self.f.update("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,sent_at,finished_at,charged)
                       VALUES('coordinator',1,?,?, 'test','completed',?,?,1)""", *(self.f.now,)*4)
        state = self.ctl.state()
        self.assertFalse(state["ready"])
        self.assertEqual(state["remaining"],0)
        with self.assertRaises(console.Conflict):
            self.ctl.action(data)
        self.attend.assert_not_called()

    def test_leave_before_attach_closes_late_participant_once(self):
        def delayed(room, api, *args, **kwargs):
            self.entered.set()
            self.release.wait(5)
            try:
                room.approved.attach(api, "/bot_late")
            finally:
                room.approved.leave()

        self.attend.side_effect = delayed
        joined = self.ctl.action(self.request(allow_rejoin=True))
        self.assertTrue(self.entered.wait(5))
        with self.assertRaises(console.Conflict):
            self.ctl.action(dict(action="leave", session="stale"))
        self.assertTrue(self.attend.call_args.args[0].active())
        leaving = self.ctl.action(dict(action="leave", session=joined["session"]))
        self.assertEqual(leaving["state"], "leaving")
        self.assertFalse(self.attend.call_args.args[0].active())
        self.assertEqual(self.finish()["rejoin_until"], 0)
        self.assertEqual(self.api.call_args_list, [call(""), call("/bot_late/leave", {})])

    def test_voice_hints_are_fixed_and_end_with_session(self):
        def joined(room, api, *args, **kwargs):
            room.approved.progress("joined")
            self.entered.set()
            self.release.wait(5)
        self.attend.side_effect = joined
        self.ctl.action(self.request())
        self.assertTrue(self.entered.wait(5))
        session = self.attend.call_args.args[0].approved
        for event in ("thinking", "superseded", "listening", "pause", "queued"):
            session.voice(event)
            state = self.ctl.state()
            self.assertEqual(state["voice_hint"], console._VOICE_HINTS[event])
            self.assertEqual(state["state"], "joined")
        session.voice("private caption")
        self.assertNotIn("private caption", str(self.ctl.state()))
        self.assertEqual(self.finish()["voice_hint"], "")
        session.voice("thinking")
        self.assertEqual(self.ctl.state()["voice_hint"], "")

    def test_identical_retry_while_joined_and_after_end_never_repeats_admission(self):
        def connected(room, api, *args, **kwargs):
            room.approved.attach(api, "/bot_joined")
            room.approved.progress("joined")
            self.entered.set()
            self.release.wait(5)

        self.attend.side_effect = connected
        request = self.request(allow_rejoin=True)
        first = self.ctl.action(request)
        self.assertTrue(self.entered.wait(5))
        second = self.ctl.action(dict(request))
        self.assertEqual((second["state"], second["session"]), ("joined", first["session"]))
        with self.assertRaises(console.Conflict):
            self.ctl.action(dict(request, shared_chat=True))
        with self.assertRaises(console.Conflict):
            self.ctl.check()
        self.ctl.close()
        self.assertEqual(self.finish()["rejoin_until"], 0)
        self.assertFalse(self.ctl.action(request)["active"])
        self.assertEqual(self.api.call_args_list, [call(""), call("/bot_joined/leave", {})])
        self.assertEqual(self.attend.call_count, 1)

    def test_lost_leave_receipt_on_owner_stop_cannot_send_twice_or_rearm(self):
        self.api.side_effect = [{"results": []}, TimeoutError("lost receipt")]
        def connected(room, api, *args, **kwargs):
            room.approved.attach(api, "/bot_joined")
            self.entered.set()
            self.release.wait(5)
            room.approved.leave()  # worker cleanup after the owner request
        self.attend.side_effect = connected
        request = self.ctl.action(self.request(allow_rejoin=True))
        self.assertTrue(self.entered.wait(5))
        self.ctl.stop(request["session"])
        state = self.finish()
        self.assertEqual((state["state"], state["rejoin_until"]), ("error", 0))
        self.assertEqual(self.api.call_args_list, [call(""), call("/bot_joined/leave", {})])

    def test_participant_withdrawal_revokes_rejoin_even_if_cleanup_times_out(self):
        self.api.side_effect = [{"results": []}, TimeoutError("lost receipt")]
        def interrupted(room, api, *args, **kwargs):
            room.approved.attach(api, "/bot_joined")
            try:
                raise org_meet.org_runtime.Interrupted()
            finally:
                room.approved.leave()
        self.attend.side_effect = interrupted
        self.ctl.action(self.request(allow_rejoin=True))
        state = self.finish()
        self.assertEqual((state["state"], state["rejoin_until"]), ("error", 0))
        self.assertNotIn("lost receipt", state["detail"])
        self.assertEqual(self.api.call_count, 2)

    def test_join_requires_consent_current_check_epoch_and_options(self):
        request = self.request()
        for change in (dict(consent=False), dict(consent=1), dict(shared_chat="yes"),
                       dict(code="https://example.invalid/" + CODE), dict(request_id="")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.ctl.action(dict(request, **change))
        for change in (dict(enabled=True), dict(epoch=request["epoch"]+1), dict(revision="old")):
            with self.subTest(change=change), self.assertRaises(console.Conflict):
                self.ctl.action(dict(request, **change))
        self.configured.return_value = False
        with self.assertRaises(console.Conflict):
            self.ctl.action(request)
        self.configured.return_value = True
        self.f.now += 600
        self.assertFalse(self.ctl.state()["ready"])
        with self.assertRaises(console.Conflict):
            self.ctl.action(request)
        request = self.request()
        self.f.owner_action("start")
        self.f.owner_action("stop")
        with self.assertRaises(console.Conflict):
            self.ctl.action(request)
        self.connector.assert_not_called()

    def test_lesson_selection_must_match_at_join_and_withdrawal_revokes_live_grant(self):
        first = self.lesson("Use the smaller chart.")
        request = self.request(include_notes=True, approved_ids=[first])
        second = self.lesson("Keep the scale visible.")
        with self.assertRaises(console.Conflict):
            self.ctl.action(request)
        self.connector.assert_not_called()

        def waiting(room, *args, **kwargs):
            self.entered.set()
            self.release.wait(5)

        self.attend.side_effect = waiting
        self.ctl.action(dict(request, approved_ids=[second, first], allow_rejoin=True, shared_chat=True))
        self.assertTrue(self.entered.wait(5))
        room = self.attend.call_args.args[0]
        self.assertTrue(self.attend.call_args.kwargs["shared_chat"])
        self.lesson("An additional owner choice.")
        self.assertTrue(room.active())
        self.assertEqual(room.approved.bodies, ("Keep the scale visible.", "Use the smaller chart."))
        self.f.owner_action("withdraw", note_id=first)
        self.assertFalse(room.active())
        self.assertEqual(self.finish()["rejoin_until"], 0)

    def test_running_team_rejoin_is_bounded_and_lost_on_restart(self):
        self.f.owner_action("start")
        self.ctl.action(self.request(allow_rejoin=True))
        state = self.finish()
        self.assertFalse(self.attend.call_args.args[0].rehearsal)
        self.assertEqual(state["rejoin_until"], self.f.now + org_meet.DURATION)
        self.f.restart()
        fresh = console.Controller(self.f.swarm, clock=self.clock)
        self.assertEqual(fresh.state()["rejoin_until"], 0)
        self.assertFalse(fresh.state()["ready"])
        self.f.now = state["rejoin_until"] - 1
        self.assertEqual(self.ctl.state()["rejoin_until"], state["rejoin_until"])
        self.f.now += 1
        self.assertEqual(self.ctl.state()["rejoin_until"], 0)
        self.assertEqual(self.attend.call_count, 1)

    def test_old_forget_decision_cannot_clear_a_newer_permission(self):
        self.ctl.action(self.request(allow_rejoin=True))
        first = self.finish()
        self.ctl.action(self.request(request_id="second", allow_rejoin=True))
        second = self.finish()
        with self.assertRaises(console.Conflict):
            self.ctl.action(dict(action="forget", revision=first["revision"]))
        self.assertGreater(self.ctl.state()["rejoin_until"], self.f.now)
        cleared = self.ctl.action(dict(action="forget", revision=second["revision"]))
        self.assertEqual(cleared["rejoin_until"], 0)

    def test_participant_collision_at_join_blocks_duplicate_worker(self):
        self.api.return_value = {"results": [
            dict(deduplication_key="studio-aster-prior", state="waiting_room")]}
        self.ctl.action(self.request())
        self.assertEqual(self.finish()["state"], "error")
        self.attend.assert_not_called()

    def test_unexpected_backend_errors_do_not_disclose_meeting_details(self):
        self.check.side_effect = RuntimeError("Private error " + CODE)
        state = self.ctl.check()
        self.assertFalse(state["ready"])
        self.assertEqual(state["state"], "error")
        self.assertNotIn(CODE, str(state))
        self.check.side_effect = None
        self.attend.side_effect = RuntimeError("Private error " + CODE)
        self.ctl.action(self.request())
        state = self.finish()
        self.assertEqual(state["state"], "error")
        self.assertNotIn(CODE, str(state))
