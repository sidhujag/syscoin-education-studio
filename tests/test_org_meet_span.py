"""Caption timing and playback checks using only simulated conversation rows."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import org_meet as meet, org_runtime
from tests.test_org_meet_playback import fragment


class SplitRequest(TestCase):
    def setUp(self):
        self.decide = self.enterContext(patch.object(meet, "decide", return_value="Tomorrow."))
        self.start_room()

    def start_room(self):
        self.now = 100.0
        self.events = []
        self.room = meet.Conversation(None, 1, 600, "", clock=lambda: self.now,
                                      approved=SimpleNamespace(voice=self.events.append))
        self.room.active = Mock(return_value=True)
        self.rows = [fragment("Aster,", 90000), fragment("when is the release?", 91000, 8000)]
        self.output = Mock()

    def poll(self, during_render=None):
        def render(_):
            if during_render:
                during_render()
            return b"voice"
        self.room.consider(lambda: self.rows, render, self.output)

    def test_overlapping_final_caption_same_speaker(self):
        self.rows[0]["duration_ms"] += 500
        self.poll()
        self.poll()
        self.decide.assert_called_once()
        self.assertTrue(self.decide.call_args.args[2]["addressed"])
        self.output.assert_called_once()

    def test_overlap_does_not_join_other_speakers_nested_or_distant_rows(self):
        for first, duration in ((fragment("Aster,", 90000, 1200, uuid="guest"), 8000),
                                (fragment("Aster,", 90000, 1200, uuid=""), 8000),
                                (fragment("Aster,", 90000, 1501), 8000),
                                (fragment("Aster,", 91000, 200), 8000),
                                (fragment("Aster,", 90000, 1400), 300)):
            self.rows = [first, fragment("When?", 91000, duration)]
            self.poll()
        self.decide.assert_not_called()
        self.output.assert_not_called()

    def test_overlapping_leave_during_render_has_priority(self):
        def leave():
            self.now += 3
            self.rows.extend([fragment("Aster, please", 100000, 1200),
                              fragment("leave the meeting.", 101000)])
        with self.assertRaises(org_runtime.Interrupted):
            self.poll(leave)
        self.output.assert_not_called()

    def test_split_request_survives_anchor_aging_out_while_rendering(self):
        self.rows[1:] = [fragment("when is", 91000), fragment("the release?", 92100, 6900)]
        self.poll(lambda: setattr(self, "now", 113.0))
        self.poll()
        self.decide.assert_called_once()
        self.output.assert_called_once()

    def test_changed_or_missing_old_fragment_still_supersedes(self):
        for first in (None, fragment("Aster, instead", 90000),
                      fragment("Aster,", 90000, uuid="other"),
                      fragment("Aster,", 90001), fragment("Aster,", 90000, 24000)):
            with self.subTest(first=first):
                self.start_room()
                def revise():
                    self.now = 113.0
                    self.rows[:1] = [] if first is None else [first]
                self.poll(revise)
                self.output.assert_not_called()
                self.assertIn("superseded", self.events)

    def test_fresh_turn_never_reuses_stale_anchor(self):
        self.now = 113.0
        self.poll()
        self.decide.assert_not_called()
        self.output.assert_not_called()

    def test_newer_speaker_still_supersedes_after_anchor_expires(self):
        def interrupt():
            self.now = 113.0
            self.rows.append(fragment("One second.", 111000, uuid="someone else"))
        self.poll(interrupt)
        self.output.assert_not_called()
        self.assertIn("superseded", self.events)

    def test_final_fragment_deadline_still_applies(self):
        self.poll(lambda: setattr(self, "now", 119.1))
        self.output.assert_not_called()
        self.assertIn("expired", self.events)
