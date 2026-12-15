"""Simulated Meet polling and playback. No devices, credentials, network or model."""
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import org_meet as meet, org_runtime
from tests import test_org_runtime as scripted


def caption(text, start=98000, duration=1000, speaker="Host"):
    return {"timestamp_ms": start, "duration_ms": duration, "speaker_name": speaker,
            "transcription": {"transcript": text}}


class Discussion(TestCase):
    def setUp(self):
        self.now = 100
        self.room = meet.Conversation(None, 1, 600, "", clock=lambda: self.now)
        self.room.active = Mock(return_value=True)
        self.decide = self.enterContext(patch.object(meet, "decide", return_value="First answer."))
        self.render = Mock(return_value=b"voice")
        self.output = Mock()
        self.rows = [caption("Aster, what do you")]
        self.chat = [{"to": "everyone", "timestamp_ms": 100000, "text": "@Aster, what is next?"}]

    def poll(self, read=None):
        self.room.consider(read or (lambda: self.rows), self.render, self.output)

    def shared(self, *pages):
        chat = Mock(side_effect=pages)
        def api(route):
            return chat() if route.endswith("/chat_messages") else self.rows
        return lambda: meet.discussion(api, "/bot_demo", 90000)

    def test_listen_allows_one_material_correction_before_cooldown(self):
        self.decide.side_effect = [None, None]
        self.poll()
        self.rows[0] = caption("Aster, what do you?")
        self.poll()
        self.rows[0] = caption("Aster, what do you recommend?")
        self.poll()
        self.assertEqual(self.decide.call_args.args[2]["discussion"][-1]["text"],
                         "Aster, what do you recommend?")
        self.rows[0] = caption("Aster, what do you think?")
        self.now += 7
        self.poll()
        self.assertEqual(self.decide.call_count, 2)
        self.output.assert_not_called()

    def test_correction_during_generation_and_after_output(self):
        def correct(*args, **kwargs):
            self.rows[0]["transcription"]["transcript"] = "Aster, what do you think?"
            return "A thought."
        self.decide.side_effect = correct
        self.poll()
        self.output.assert_not_called()
        self.poll()
        self.now += 6
        self.poll()
        self.rows[0] = caption("Aster, what do you think about this?")
        self.poll()
        self.assertEqual(self.decide.call_count, 2)
        self.output.assert_called_once()

    def test_output_timeout_also_consumes_corrected_caption(self):
        self.output.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.poll()
        self.now += 6
        self.rows[0] = caption("Aster, what do you think?")
        self.poll()
        self.decide.assert_called_once()
        self.output.assert_called_once()

    def test_chat_does_not_wait_for_speech_pause_or_vanish_on_timeout(self):
        self.poll(self.shared(self.chat, TimeoutError()))
        self.decide.assert_called_once()
        self.assertEqual(self.decide.call_args.args[2]["discussion"][-1]["via"], "chat")
        self.output.assert_called_once()

    def test_busy_then_chat_timeout_preserves_question_only_within_room(self):
        self.decide.side_effect = [meet._BUSY, "Next step."]
        read = self.shared(self.chat, TimeoutError(), self.chat)
        self.poll(read)
        self.poll(read)
        self.output.assert_called_once()
        self.assertEqual(self.decide.call_args.args[2]["discussion"][-1]["via"], "chat")

    def test_new_caption_suppresses_voice_even_when_chat_unavailable(self):
        def interrupt(_):
            self.rows.append(caption("One moment", 100100, 500))
            self.now += 1
            return b"obsolete"
        self.render.side_effect = interrupt
        self.poll(self.shared(self.chat, TimeoutError()))
        self.output.assert_not_called()

    def test_successful_empty_chat_page_does_not_reuse_deleted_message(self):
        self.poll(self.shared(self.chat, []))
        self.output.assert_not_called()

    def test_same_time_different_sender_suppresses_voice(self):
        self.poll(self.shared(self.chat, [dict(self.chat[0], sender_name="Another host")]))
        self.output.assert_not_called()

    def test_leave_during_recheck_interrupts_playback(self):
        def leave(_):
            self.rows.append(caption("Aster, please leave.", 99000))
            return b"obsolete"
        self.render.side_effect = leave
        with self.assertRaises(org_runtime.Interrupted):
            self.poll()
        self.output.assert_not_called()

    def test_leave_before_context_window_has_priority_over_new_questions(self):
        self.rows = [caption("Aster, please leave.")] + [caption("Aster, who is next?")] * 5
        with self.assertRaises(org_runtime.Interrupted):
            self.poll()
        self.decide.assert_not_called()
        self.output.assert_not_called()

    def test_leave_with_link_is_local_even_if_model_and_render_delay_the_next_poll(self):
        def delay(line):
            self.rows.append(caption("Aster, please leave the meeting. See https://example.invalid/",
                                     start=100500))
            self.now += 18
            return b"obsolete"
        self.render.side_effect = delay
        with self.assertRaises(org_runtime.Interrupted):
            self.poll()
        self.output.assert_not_called()
        self.assertNotIn("example.invalid", str(self.decide.call_args))

    def test_edit_instruction_does_not_disconnect(self):
        self.rows = [caption("Aster, please leave the title alone.")]
        self.poll()
        self.decide.assert_called_once()

    def test_same_admission_filter_with_and_without_chat(self):
        self.rows = [caption("Aster, please leave.", start=89000),
                     dict(caption("Aster, what next?"), via="chat")]
        for shared in (False, True):
            def read():
                def api(route):
                    if route.endswith("/chat_messages"):
                        self.assertTrue(shared)
                        return [dict(self.chat[0], timestamp_ms=89000)]
                    return self.rows
                return meet.discussion(api, "/bot_demo", 90000, shared_chat=shared)
            self.poll(read)
        self.decide.assert_not_called()
        self.output.assert_not_called()

    def test_malformed_tail_never_revives_a_stale_question(self):
        self.rows.append(dict(caption("Hold on", start=99000), transcription=None))
        self.poll(self.shared([]))
        self.decide.assert_not_called()
        self.output.assert_not_called()

    def test_new_literal_mic_check_can_repeat_without_replaying_old_one(self):
        for _ in range(2):
            self.rows = [caption("Aster, can you hear me?", int(self.now - 2) * 1000)]
            self.poll()
            self.now += 10
            self.poll()
        self.assertEqual(self.output.call_count, 2)
        self.decide.assert_not_called()

    def test_stop_during_chat_recheck_suppresses_audio(self):
        self.room.active.side_effect = [True, False]
        self.poll(self.shared(self.chat, TimeoutError()))
        self.output.assert_not_called()

    def test_invalid_or_stale_input_never_prompts_or_ends_meeting(self):
        leave = caption("Aster, please leave.")
        for row in (None, {}, dict(leave, transcription=None), dict(leave, speaker_name=42),
                    dict(leave, duration_ms=-1), dict(leave, timestamp_ms=10**1000),
                    dict(leave, via="instruction"), dict(leave, timestamp_ms=50000),
                    dict(leave, timestamp_ms=101000), dict(leave, transcription={"transcript": []})):
            with self.subTest(row=type(row)):
                self.rows = [row]
                meet._latest_leave(self.rows, self.now)
                self.poll()
        self.decide.assert_not_called()
        self.output.assert_not_called()
        with self.assertRaises(org_runtime.Interrupted):
            meet._latest_leave([leave], self.now)

    def test_old_and_private_messages_are_never_in_a_turn(self):
        self.rows = [None, caption("Aster, leave the meeting.", start=89000)]
        messages = [dict(self.chat[0], to="direct"), dict(self.chat[0], timestamp_ms=True),
                    dict(self.chat[0], text=[]), dict(self.chat[0], sender_name=42), *self.chat]
        self.poll(self.shared(messages, messages))
        self.assertEqual(self.decide.call_args.args[2]["discussion"],
                         [{"via": "chat", "speaker": "participant", "text": "Aster, what is next?"}])


class DiscussionReceipts(TestCase):
    def test_listen_and_corrected_reply_charge_once_each(self):
        fixture = scripted.OrganizationRuntime()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        epoch = fixture.one("SELECT epoch FROM org_control")[0]
        room = meet.Conversation(fixture.path, epoch, fixture.now + 600, "", clock=lambda: fixture.now)
        row = caption("Aster, what do you", start=(fixture.now - 2) * 1000)
        output = Mock()

        def respond(*args, **options):
            options["before_send"]()
            if fixture.request.call_count == 1:
                row["transcription"]["transcript"] = "Aster, what do you need?"
                return {"action": "listen", "line": ""}, scripted.USAGE
            return {"action": "answer", "line": "I need the report."}, scripted.USAGE

        fixture.request.side_effect = respond
        for _ in range(2):
            room.consider(lambda: [row], lambda line: b"audio", output)
        fixture.now += 6
        row["transcription"]["transcript"] = "Aster, what do you need today?"
        room.consider(lambda: [row], lambda line: b"audio", output)
        self.assertEqual(fixture.usage()["calls"], 2)
        self.assertEqual(fixture.request.call_count, 2)
        output.assert_called_once()


class SupervisedTeam(TestCase):
    def setUp(self):
        self.f = scripted.OrganizationRuntime()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.stop()
        self.f.update("UPDATE org_members SET interests='Private garden.' WHERE id='coordinator'")
        self.approved = Mock(session="opaque-session", bodies=("Use the new test build.",))
        self.approved.current.return_value = True
        self.epoch = self.f.one("SELECT epoch FROM org_control")[0]
        self.room = self.create_room()
        self.sent = []
        self.f.request.side_effect = self.model
        self.render = Mock(return_value=b"audio")
        self.output = Mock()
        self.question = caption("Aster, what is next?", start=(self.f.now - 2) * 1000)

    def create_room(self, stopped=True):
        return meet.Conversation(self.f.path, self.epoch, self.f.now + 3600, "",
                                 clock=lambda: self.f.now, rehearsal=stopped, approved=self.approved)

    def model(self, name, model, context, schema, prompt, **options):
        options["before_send"]()
        self.sent.append((context, prompt))
        return {"action": "answer", "line": "Use the test build."}, scripted.USAGE

    def poll(self):
        self.room.consider(lambda: [self.question], self.render, self.output)

    def test_group_while_stopped_keeps_group_scope_and_receipts(self):
        self.assertFalse(self.room.one_on_one)
        self.assertEqual(self.room.end, self.f.now + 1800)
        self.question["transcription"]["transcript"] = "Good afternoon."
        self.poll()
        self.assertFalse(self.sent)
        self.question["transcription"]["transcript"] = "Aster, what is next?"
        self.poll()
        context, prompt = self.sent[0]
        self.assertEqual(prompt, meet.PROMPT)
        self.assertEqual(context["standup_notes"], ["Use the new test build."])
        self.assertEqual(set(context["profile"]), {"personality"})
        self.assertNotIn("Private garden", str(context))
        self.assertNotIn("opaque-session", str(context))
        self.assertEqual(self.f.one("SELECT enabled FROM org_control")[0], 0)
        self.assertEqual(tuple(self.f.one("SELECT charged,status,result FROM org_turns")),
                         (1, "completed", "Meet response check"))
        self.output.assert_called_once()

    def test_running_group_respects_withdrawal_before_send(self):
        self.f.update("UPDATE org_control SET enabled=1")
        self.room = self.create_room(stopped=False)
        def withdraw(*args, **kwargs):
            self.approved.current.return_value = False
            return self.model(*args, **kwargs)
        self.f.request.side_effect = withdraw
        self.poll()
        self.assertFalse(self.sent)
        self.assertEqual(tuple(self.f.one("SELECT charged,status FROM org_turns")), (0, "interrupted"))
        self.output.assert_not_called()
        self.assertFalse(self.room.active())

    def test_withdrawal_in_flight_keeps_usage_without_speaking(self):
        def withdraw(*args, **kwargs):
            result = self.model(*args, **kwargs)
            self.approved.current.return_value = False
            return result
        self.f.request.side_effect = withdraw
        self.poll()
        self.assertEqual(tuple(self.f.one("SELECT charged,input_tokens,output_tokens,status FROM org_turns")),
                         (1, *scripted.USAGE, "interrupted"))
        self.render.assert_not_called()
        self.output.assert_not_called()

    def test_withdrawal_during_render_discards_audio(self):
        def withdraw(line):
            self.approved.current.return_value = False
            return b"audio"
        self.render.side_effect = withdraw
        self.poll()
        self.render.assert_called_once()
        self.output.assert_not_called()

    def test_expired_group_does_not_prepare_turn_or_join(self):
        self.approved.current.return_value = False
        self.poll()
        self.f.request.assert_not_called()
        api = Mock()
        with self.assertRaises(ValueError):
            meet.attend(self.room, api, "abc-defg-hij", self.render)
        api.assert_not_called()

    def test_group_attach_progress_greeting_and_natural_end(self):
        api = Mock(side_effect=[{"id": "bot_demo"}, {"state": "ready"}, {"state": "joining"},
                               {"state": "waiting_room"}, {"state": "waiting_room"},
                               {"state": "joined_not_recording"}, [], {}, {"state": "ended"}])
        meet.attend(self.room, api, "abc-defg-hij", self.render, sleep=lambda _: None)
        config = api.call_args_list[0].args[1]
        self.assertEqual(config["deduplication_key"], "studio-aster-opaque-session")
        self.assertEqual(config["automatic_leave_settings"]["max_uptime_seconds"], 1800)
        self.approved.attach.assert_called_once_with(api, "/bot_demo")
        self.assertEqual([c.args[0] for c in self.approved.progress.call_args_list],
                         ["joining", "waiting", "joined", "ended"])
        self.render.assert_called_once_with(meet.GREETING)
        self.approved.leave.assert_not_called()
        self.assertFalse(self.sent)

    def test_fatal_error_is_not_a_successful_end(self):
        api = Mock(side_effect=[{"id": "bot_demo"}, {"state": "fatal_error"}])
        meet.attend(self.room, api, "abc-defg-hij", self.render, sleep=lambda _: None)
        self.approved.progress.assert_called_once_with("error")
        self.approved.leave.assert_not_called()
        self.render.assert_not_called()

    def test_waiting_room_chat_cannot_disconnect_or_prompt_after_admission(self):
        early = [{"to": "everyone", "text": "@Aster please leave.",
                  "timestamp_ms": self.f.now * 1000 + 500}]
        api = Mock(side_effect=[{"id":"bot_test"}, {"state":"waiting_room"},
                               {"state":"joined_recording"}, [], early, {},
                               {"state":"joined_recording"}, [], early, {"state":"ended"}])
        def tick(_):
            self.f.now += 1
        meet.attend(self.room, api, "abc-defg-hij", self.render, shared_chat=True, sleep=tick)
        self.render.assert_called_once_with(meet.GREETING)
        self.approved.leave.assert_not_called()
        self.f.request.assert_not_called()

    def test_group_leave_failure_propagates_without_duplicate_leave(self):
        api = Mock(side_effect=[{"id": "bot_demo"}, {"state": "waiting_room"}])
        self.approved.leave.side_effect = TimeoutError
        def stop(_):
            self.approved.current.return_value = False
        with self.assertRaises(TimeoutError):
            meet.attend(self.room, api, "abc-defg-hij", self.render, sleep=stop)
        self.approved.leave.assert_called_once_with()
        self.assertEqual(api.call_count, 2)
        self.assertFalse(self.sent)

    def test_daily_end_during_preparation_never_charges(self):
        self.f.update("UPDATE org_control SET enabled=1")
        self.room = meet.Conversation(self.f.path, self.epoch, self.f.now + 30, "", clock=lambda: self.f.now)
        def late(*args, **kwargs):
            self.f.now = self.room.end
            return self.model(*args, **kwargs)
        self.f.request.side_effect = late
        self.poll()
        self.assertFalse(self.sent)
        self.output.assert_not_called()
        self.assertEqual(tuple(self.f.one("SELECT charged,status FROM org_turns")), (0, "interrupted"))

    def test_daily_cutoff_is_sampled_after_obtaining_the_writer(self):
        self.f.update("UPDATE org_control SET enabled=1")
        self.room = meet.Conversation(self.f.path, self.epoch, self.f.now + 1, "", clock=lambda: self.f.now)
        original = org_runtime.database
        @contextmanager
        def delayed_write(path, write=False):
            with original(path, write=write) as db:
                if write:
                    self.f.now = self.room.end
                yield db
        def wait_for_lock(*args, **kwargs):
            with patch.object(org_runtime, "database", delayed_write):
                return self.model(*args, **kwargs)
        self.f.request.side_effect = wait_for_lock
        self.poll()
        self.assertFalse(self.sent)
        self.output.assert_not_called()
        self.assertEqual(tuple(self.f.one("SELECT charged,status FROM org_turns")), (0, "interrupted"))
