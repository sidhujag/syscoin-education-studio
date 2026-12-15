"""Scripted team mode with a synthetic wall clock. No network, device or model."""
from unittest import TestCase

from studio import org_meet as meet
from tests import test_org_meet_conversation as fixture


class FloorFlow(TestCase):
    def setUp(self):
        self.f = fixture.ConversationMode()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def test_first_unnamed_mic_check_is_local_and_waits_for_quiet(self):
        f = self.f
        for phrase in ("Can you hear me?", "¿Me escuchas?"):
            f.say(phrase, ago=0)
            f.poll()
            self.assertEqual(f.signals[-1], "pause")
            f.poll(.4)
            f.poll(3)
        self.assertEqual(f.output.call_count, 2)
        f.decide.assert_not_called()
        f.decide.return_value = None
        f.say("Sam, can you hear me?", ago=1)
        f.poll()
        self.assertFalse(f.context()["addressed"])
        self.assertEqual(f.output.call_count, 2)

    def test_unnamed_unpunctuated_questions_bypass_ambient_pacing(self):
        f = self.f
        f.decide.return_value = None
        f.say("We have the build.")
        f.poll()
        for i, phrase in enumerate(("Who is next", "A quién le toca", "Can we test now", "Cómo seguimos")):
            f.now += 2
            f.say(phrase, ago=.5, actor=str(i))
            f.poll()
            self.assertEqual(f.context()["discussion"][-1]["text"], phrase)
            self.assertFalse(f.context()["addressed"])
        f.output.assert_not_called()

    def test_speaker_continues_after_replies_until_interrupted(self):
        f = self.f
        f.decide.side_effect = ["Which one?", "Ready.", "Tomorrow.", None, None]
        for phrase, speaker, addressed in (
                ("Is the app ready?", "a", False), ("The wallet.", "a", True),
                ("And when is the demo", "a", True), ("I have an idea.", "b", False),
                ("What did you mean?", "a", False)):
            f.say(phrase, actor=speaker)
            f.poll()
            self.assertEqual(f.context()["addressed"], addressed)
            f.now += 5
        self.assertEqual(f.output.call_count, 3)

    def test_missing_uuid_needs_a_specific_name_and_short_gap(self):
        f = self.f
        for index, (name, direct) in enumerate((("Sam", False), ("Sam", True), ("Sam", False),
                                                 ("", False), ("", False), ("Guest", False), ("Guest", False))):
            f.say("What about topic " + str(index), actor="")
            f.rows[-1]["speaker_name"] = name
            f.decide.return_value = f"Answer {index}."
            f.poll()
            self.assertEqual(f.context()["addressed"], direct)
            f.now += 12 if index == 1 else 4

    def test_new_addressee_does_not_inherit_a_direct_exchange(self):
        f = self.f
        f.say("Aster, is the diagram ready?")
        f.poll()
        f.now += 4
        f.say("Rina, can you take the next item?")
        f.decide.return_value = None
        f.poll()
        self.assertFalse(f.context()["addressed"])
        f.output.assert_called_once()

    def test_cosmetic_caption_changes_do_not_spend_and_drop_a_reply(self):
        f = self.f
        f.say("We are on step three", ago=8)
        f.say("What do we need")
        def finalize(_line):
            f.rows[0]["transcription"]["transcript"] = "We are on step three."
            f.rows[1]["transcription"]["transcript"] = "what do we need?"
            return b"voice"
        f.render.side_effect = finalize
        f.poll()
        f.poll(2)
        f.output.assert_called_once()
        f.decide.assert_called_once()

    def test_equal_answers_to_different_questions_and_late_repeat_are_valid(self):
        f = self.f
        for phrase, speaker, delay in (("When are we leaving?", "a", 4),
                                       ("And when is the demo?", "b", 4),
                                       ("And when is the demo?", "b", 90)):
            f.now += delay
            f.say(phrase, actor=speaker)
            f.poll()
            f.poll(1)
        self.assertEqual(f.output.call_count, 3)
        self.assertEqual(f.decide.call_count, 3)

    def test_chat_timeout_holds_audio_until_full_source_recheck(self):
        f = self.f
        f.post("The diagram is red.", ago=8)
        f.say("What color is the diagram?")
        f.decide.return_value = "Red."
        replies = iter((f.chats, TimeoutError(), f.chats))
        def api(path):
            if path.endswith("/transcript"):
                return f.rows
            result = next(replies)
            if isinstance(result, Exception):
                raise result
            return result
        def poll():
            f.room.consider(lambda: meet.discussion(api, "/bot_demo", 100000), f.render, f.output)
        poll()
        f.output.assert_not_called()
        f.now += .3
        poll()
        f.output.assert_called_once()
        f.decide.assert_called_once()

    def test_transient_read_cannot_revive_a_deleted_source(self):
        f = self.f
        f.post("The diagram is red.", ago=8)
        f.say("What color is the diagram?")
        f.decide.return_value = "Red."
        def render(_line):
            f.chats.clear()
            return b"voice"
        f.render.side_effect = render
        def snapshots():
            yield meet.discussion(lambda path: f.rows if path.endswith("/transcript") else f.chats,
                                  "/bot_demo", 100000)
            raise TimeoutError
        f.room.consider(snapshots().__next__, f.render, f.output)
        f.poll(.3)
        f.poll(2)
        f.output.assert_not_called()
        f.decide.assert_called_once()
