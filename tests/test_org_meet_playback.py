"""Offline rolling-caption checks. No API, microphones, or browser required."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import org_meet as meet, org_runtime
from tests.test_org_meet_discussion import caption


def fragment(text, start=98000, duration=1000, uuid="host"):
    return dict(caption(text, start, duration), speaker_uuid=uuid)


class RollingCaptions(TestCase):
    def setUp(self):
        self.now = 100.0
        self.signals = []
        self.room = meet.Conversation(None, 1, 600, "", clock=lambda: self.now,
                                      approved=SimpleNamespace(voice=self.signals.append))
        self.room.active = Mock(return_value=True)
        self.decide = self.enterContext(patch.object(meet, "decide", return_value="Tomorrow."))
        self.rows = [fragment("Aster, when is the release?")]
        self.render = Mock(return_value=b"voice")
        self.output = Mock()

    def poll(self):
        self.room.consider(lambda: self.rows, self.render, self.output)

    def extend(self, duration):
        def revise(_):
            self.rows[-1]["duration_ms"] = duration
            return b"voice"
        self.render.side_effect = revise

    def test_timing_correction_when_quiet_is_not_a_new_answer(self):
        self.extend(1400)
        self.poll()
        self.poll()
        self.output.assert_called_once()
        self.decide.assert_called_once()
        self.assertEqual(self.signals, ["queued"])

    def test_timing_update_defers_audio_until_quiet_without_regenerating(self):
        self.extend(1900)
        self.poll()
        self.output.assert_not_called()
        self.now += .3
        self.poll()
        self.poll()
        self.output.assert_called_once()
        self.render.assert_called_once()
        self.decide.assert_called_once()
        self.assertEqual(self.signals, ["pause", "queued"])

    def test_new_speaker_suppresses_deferred_audio(self):
        self.extend(1900)
        self.poll()
        self.now += 2
        self.rows.append(fragment("One second.", 100000, uuid="someone else"))
        self.poll()
        self.output.assert_not_called()
        self.assertEqual(self.signals[-1], "superseded")

    def test_stop_during_pause_suppresses_deferred_audio(self):
        self.extend(1900)
        self.poll()
        self.now += 1
        self.room.active.return_value = False
        self.poll()
        self.output.assert_not_called()

    def test_leave_during_pause_precedes_playback(self):
        self.extend(1900)
        self.poll()
        self.now += 2
        self.rows.append(fragment("Aster, leave.", 100000))
        with self.assertRaises(org_runtime.Interrupted):
            self.poll()
        self.output.assert_not_called()

    def test_no_replay_after_output_timeout_on_deferred_voice(self):
        self.extend(1900)
        self.poll()
        self.now += 2
        self.output.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.poll()
        self.now += 6
        self.poll()
        self.output.assert_called_once()
        self.decide.assert_called_once()

    def test_cut_across_three_captions_same_speaker_can_address_aster(self):
        self.rows = [fragment("Aster,", 95000), fragment("when is", 96100), fragment("the release?")]
        self.poll()
        self.assertTrue(self.decide.call_args.args[2]["addressed"])
        self.output.assert_called_once()
        self.now += 7
        self.rows.append(fragment("Great.", 99000))
        self.poll()
        self.decide.assert_called_once()

    def test_no_carry_across_other_speaker_chat_filtered_or_discontinuous_text(self):
        for first in (fragment("Aster,", 97000, uuid="unrelated"),
                      fragment("Aster,", 97000, uuid=""), fragment("Aster,", 94500),
                      fragment("Aster, https://example.invalid", 97000),
                      dict(fragment("Aster,", 97000), via="chat")):
            self.rows = [first,fragment("What next?")]
            self.poll()
        self.decide.assert_not_called()

    def test_rolled_over_mid_reply_can_finish_one_question(self):
        self.rows = [fragment("Aster, can you translate")]
        def follow(_):
            self.now += 4
            self.rows.append(fragment("this short phrase?", 99000, 1300))
            return b"voice"
        self.render.side_effect = follow
        self.poll()
        self.output.assert_not_called()
        self.render.side_effect = None
        self.now += 1.1
        self.poll()
        self.poll()
        self.output.assert_called_once()
        self.assertEqual(self.decide.call_count, 2)

    def test_retraction_of_address_cancels_generated_voice(self):
        self.rows = [fragment("Aster,", 97000),fragment("where are we?")]
        def retract(_):
            self.rows[0] = fragment("Sam,", 97000)
            return b"voice"
        self.render.side_effect = retract
        self.poll()
        self.output.assert_not_called()
        self.assertEqual(self.signals, ["superseded"])

    def test_correction_of_either_half_rechecks_once_before_playback(self):
        for half in (0, 1):
            with self.subTest(half=half):
                self.now += 10
                start = int(self.now * 1000)
                self.rows = [fragment("Aster, translate", start-3000), fragment("this.", start-2000)]
                self.output.reset_mock()
                self.decide.reset_mock()
                self.decide.return_value = f"Answer {half}"
                def correct(_):
                    self.rows[half]["transcription"]["transcript"] = (
                        "Aster, please clarify" if half == 0 else "that other phrase.")
                    return b"old"
                self.render.side_effect = correct
                self.poll()
                self.output.assert_not_called()
                self.render.side_effect = None
                self.poll()
                self.poll()
                self.output.assert_called_once()
                self.assertEqual(self.decide.call_count, 2)

    def test_listen_then_corrected_final_fragment(self):
        self.rows = [fragment("Aster,", 97000),fragment("tell us about")]
        self.decide.side_effect = [None, "Tomorrow."]
        self.poll()
        self.rows[-1] = fragment("tell us about the release.")
        self.poll()
        self.poll()
        self.output.assert_called_once()
        self.assertEqual(self.decide.call_count, 2)

    def test_split_leave_preempts_a_later_question(self):
        self.rows = [fragment("Aster, please", 96000), fragment("leave the meeting.", 97000),
                     fragment("Aster, are you there?", 98000, uuid="another")]
        with self.assertRaises(org_runtime.Interrupted):
            self.poll()
        self.decide.assert_not_called()
        self.output.assert_not_called()

    def test_no_stitching_through_malformed_or_different_speaker(self):
        self.rows = [fragment("Aster, please", 96000), fragment("leave the meeting.", 97000,
                                                                  uuid="another")]
        self.poll()
        self.rows = [fragment("Aster,", 96000), dict(fragment("Hold", 97000), transcription=None),
                     fragment("Can you hear me?")]
        self.poll()
        self.decide.assert_not_called()
        self.output.assert_not_called()


class SharedChat(TestCase):
    def setUp(self):
        self.now = 100.1
        self.room = meet.Conversation(None, 1, 1800, "", clock=lambda: self.now)
        self.room.active = Mock(return_value=True)
        self.rows = []
        self.messages = [self.message(100, "Aster, can you read this?")]
        self.decide = self.enterContext(patch.object(meet, "decide", return_value="Tomorrow."))
        self.render = Mock(return_value=b"voice")
        self.output = Mock()

    @staticmethod
    def message(at, text, **kw):
        return {"text": text, "timestamp_ms": int(at*1000), "sender_name": "Demo",
                "sender_uuid": "person-one", "to": "everyone", **kw}

    def poll(self):
        def read(path):
            return self.rows if path.endswith("transcript") else {"results": list(reversed(self.messages))}
        self.room.consider(lambda: meet.discussion(read, "/bot_demo", 95000), self.render, self.output)

    def start(self):
        self.poll()
        self.output.assert_called_once()
        self.output.reset_mock()
        self.decide.assert_not_called()
        self.now += 21

    def test_21_seconds_same_person_one_unnamed_follow_up_even_after_speech(self):
        self.start()
        self.rows = [fragment("Good morning", 115000, uuid="another")]
        self.messages.append(self.message(121, "Traduce esto al inglés por favor"))
        self.poll()
        self.poll()
        self.output.assert_called_once()
        self.decide.assert_called_once()
        payload = self.decide.call_args.args[2]
        self.assertTrue(payload["shared_chat_follow_up"])
        self.assertEqual([t["via"] for t in payload["discussion"]], ["chat","chat"])
        self.assertNotIn("person-one", str(payload))
        self.assertNotIn("Demo", str(payload))
        self.now += 5
        self.messages.pop()
        self.messages.append(self.message(126, "Unrelated conversation"))
        self.poll()
        self.decide.assert_called_once()

    def test_deleted_parent_during_generation_suppresses_follow_up(self):
        self.start()
        self.messages.append(self.message(121, "What day?"))
        def retract(line):
            self.messages.pop(0)
            return b"voice"
        self.render.side_effect = retract
        self.poll()
        self.decide.assert_called_once()
        self.output.assert_not_called()

    def test_other_person_or_private_or_filtered_message_cannot_prompt(self):
        self.start()
        for kwargs in (dict(sender_uuid="other"), dict(sender_uuid=None), dict(to="someone")):
            self.messages[1:] = [self.message(121, "What day?", **kwargs)]
            self.poll()
        self.messages[1:] = [self.message(121, "https://example.invalid")]
        self.poll()
        self.decide.assert_not_called()
        self.output.assert_not_called()

    def test_similar_display_name_does_not_claim_follow_up(self):
        self.start()
        self.messages.append(self.message(121, "What day?", sender_uuid="another"))
        self.poll()
        self.now += 1
        self.messages[1:] = [self.message(122, "What day?")]
        self.poll()
        self.decide.assert_not_called()

    def test_expiry_and_missing_original(self):
        self.start()
        anchor = self.messages.pop()
        self.messages.append(self.message(121, "What day?"))
        self.poll()
        self.now += 30
        self.messages[:] = [anchor, self.message(151, "What day?")]
        self.poll()
        self.decide.assert_not_called()

    def test_direct_chat_after_two_seconds_does_not_wait_for_group_voice_delay(self):
        self.poll()
        self.now += 2
        self.messages.append(self.message(102, "Aster, when do we start?"))
        self.poll()
        self.poll()
        self.decide.assert_called_once()
        self.assertEqual(self.output.call_count, 2)

    def test_other_chat_and_unsafe_content_do_not_inherit_address(self):
        self.start()
        self.messages.extend([self.message(115, "https://example.invalid"), self.message(121, "When?")])
        self.poll()
        self.decide.assert_not_called()

    def test_changed_parent_cannot_authorize_follow_up(self):
        self.start()
        self.messages[0]["text"] = "Aster, are you speaking?"
        self.messages.append(self.message(121, "What day?"))
        self.poll()
        self.decide.assert_not_called()

    def test_deleted_then_restored_message_does_not_reopen_follow_up(self):
        self.start()
        anchor = self.messages.pop()
        self.poll()
        self.messages[:] = [anchor, self.message(121, "What day?")]
        self.poll()
        self.decide.assert_not_called()

    def test_follow_up_fails_closed_if_chat_is_unavailable_at_playback(self):
        self.start()
        self.messages.append(self.message(121, "When?"))
        def remove(_):
            self.messages = None
            return b"voice"
        self.render.side_effect = remove
        def read(path):
            if path.endswith("transcript"):
                return []
            if self.messages is None:
                raise TimeoutError
            return self.messages
        self.room.consider(lambda: meet.discussion(read, "/bot_demo", 95000), self.render, self.output)
        self.decide.assert_called_once()
        self.output.assert_not_called()

    def test_message_id_replacement_and_whole_second_ties(self):
        self.messages[0]["id"] = "first"
        self.start()
        self.messages[0]["id"] = "substitute"
        self.messages.append(self.message(121, "Any details?"))
        self.poll()
        self.decide.assert_not_called()
        self.messages[:] = [self.message(122, "Aster, can you read this?")]
        self.now += 1
        self.poll()
        self.now += 2
        self.messages.insert(0, self.message(122, "Wait", sender_uuid="other"))
        self.messages.append(self.message(124, "Any details?"))
        self.poll()
        self.decide.assert_not_called()

    def test_busy_does_not_carry_permission_over_a_follow_up_edit(self):
        self.start()
        self.messages.append(self.message(121, "Tomorrow?"))
        self.decide.side_effect = [meet._BUSY, "Obsolete"]
        self.poll()
        self.messages[-1]["text"] = "Tomorrow!"
        self.now += 1
        self.poll()
        self.decide.assert_called_once()
        self.output.assert_not_called()

    def test_meet_speech_heartbeat_tracks_admission(self):
        self.room.approved = None
        self.room.path = None
        states = iter(["waiting_room", "joined_recording", "joined_recording", "ended"])
        def api(path, body=None):
            if not path:
                return {"id":"bot_demo"}
            if path == "/bot_demo" and not body:
                return {"state": next(states)}
            return []
        def tick(_):
            self.now += 9
        with patch.object(meet, "_report"), patch.object(meet.org_voice, "keep_meet_warm") as warm:
            meet.attend(self.room, api, "abc-defg-hij", self.render, sleep=tick)
        self.assertEqual(warm.call_count, 2)


class SpokenFollowUps(TestCase):
    def setUp(self):
        self.now = 100
        self.room = meet.Conversation(None, 1, 1900, "", clock=lambda: self.now)
        self.room.active = Mock(return_value=True)
        self.decide = self.enterContext(patch.object(meet, "decide", side_effect=["First.", "Second."]))
        self.rows = []
        self.output = Mock()
        self.render = Mock(return_value=b"voice")

    def speak(self, text, at=100, member="one", via="caption"):
        self.now = at
        self.rows.append(dict(fragment(text, (at-2)*1000, uuid=member), via=via))
        self.poll()

    def poll(self):
        self.room.consider(lambda: self.rows, self.render, self.output)

    def test_spoken_alias_then_room_mic_check_uses_local_audio(self):
        self.speak("Could we ask Astra for an update?")
        self.speak("Can you hear me?", 117, member="two")
        self.decide.assert_called_once()
        self.assertIn("captions", self.render.call_args.args[0])
        self.assertEqual(self.output.call_count, 2)
        self.speak("Which build?", 124, member="two")
        self.decide.assert_called_once()

    def test_alias_mic_check_without_punctuation_and_no_model(self):
        self.speak("Astor is my mic working")
        self.decide.assert_not_called()
        self.output.assert_called_once()

    def test_chat_product_mentions_and_stale_checks_do_not_prompt(self):
        self.speak("Are you using GPT-6.3 Astra?")
        self.speak("Astor, can you hear me?", 112, via="chat")
        self.speak("Is my mic working?", 152)
        self.decide.assert_not_called()
        self.output.assert_not_called()

    def test_continuation_is_limited_to_one_spoken_question(self):
        self.speak("Aster, tell us about the wallet.")
        self.speak("When can we test it?", 118)
        self.speak("One more thing?", 126)
        self.assertEqual(self.decide.call_count, 2)
        self.assertEqual(self.output.call_count, 2)

    def test_interruption_ends_the_spoken_exchange(self):
        self.speak("Aster, tell us about the wallet.")
        self.speak("I can explain.", 108, "two")
        self.speak("When can we test it?", 116)
        self.decide.assert_called_once()
        self.output.assert_called_once()

    def test_spoken_follow_up_correction_replaces_unplayed_answer_once(self):
        self.decide.side_effect = ["First.", "Old answer.", "Corrected."]
        self.speak("Aster, what is next?")
        def edit(_):
            self.rows[-1]["transcription"]["transcript"] = "And the next day?"
            return b"stale"
        self.render.side_effect = edit
        self.speak("And tomorrow?", 108)
        self.output.assert_called_once()
        self.render.side_effect = None
        self.poll()
        self.poll()
        self.assertEqual(self.output.call_count, 2)
        self.assertEqual(self.render.call_args.args, ("Corrected.",))

    def test_spoken_alias_split_exit_has_priority_over_new_question(self):
        self.rows = [fragment("Astra", 96000), fragment("please leave the call.", 97000)]
        with self.assertRaises(org_runtime.Interrupted):
            self.speak("Aster, what is next?", member="two")
        self.decide.assert_not_called()
        self.output.assert_not_called()
