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
