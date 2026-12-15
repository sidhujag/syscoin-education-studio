"""Synthetic, local conversation tests. No meeting, model, or audio service."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import org_meet as meet, org_runtime
from tests.test_org_meet_playback import fragment


class ConversationMode(TestCase):
    def setUp(self):
        self.now = 900.0
        self.signals = []
        self.queued = Mock()
        self.room = meet.Conversation(None, 1, 1900, "", clock=lambda: self.now,
                                      approved=SimpleNamespace(voice=self.signals.append, voice_queued=self.queued),
                                      follow_discussion=True)
        self.room.active = Mock(return_value=True)
        self.decide = self.enterContext(patch.object(meet, "decide", return_value="Tomorrow."))
        self.rows, self.chats = [], []
        self.render = Mock(return_value=b"voice")
        self.output = Mock()

    def say(self, text, ago=2, actor="private-identifier", length=1):
        self.rows.append(fragment(text, int((self.now-ago-length)*1000), int(length*1000), uuid=actor))

    def post(self, text, ago=1, actor="private-author", audience="everyone"):
        self.chats.append(dict(to=audience, text=text, timestamp_ms=int((self.now-ago)*1000),
                               sender_name="Private name", sender_uuid=actor, id=str(len(self.chats))))

    def poll(self, after=0):
        self.now += after
        def read():
            return meet.discussion(lambda url: self.rows if url.endswith("/transcript") else self.chats,
                                   "/bot_demo", 100000)
        self.room.consider(read, self.render, self.output, finalized=True)

    def context(self):
        return self.decide.call_args.args[2]

    def test_conversation_without_name_and_a_language_change(self):
        self.say("What day are we presenting?")
        self.poll()
        self.assertFalse(self.context()["addressed"])
        self.assertTrue(self.context()["follow_discussion"])
        self.decide.return_value = meet.org_voice.Spoken("Mañana.", "es-419")
        self.now += 3
        self.say("Y en español por favor", ago=1)
        self.poll()
        self.assertEqual(self.context()["previous_response"], "Tomorrow.")
        self.assertEqual(self.output.call_count, 2)
        self.assertEqual(self.render.call_args.args[0].language, "es-419")
        self.poll(6)
        self.assertEqual(self.decide.call_count, 2)

    def test_open_questions_bypass_ambient_pacing_without_claiming_a_direct_address(self):
        self.decide.return_value = None
        self.say("The team is ready for the demonstration.")
        self.poll()
        self.now += 1.5
        self.say("Our slot is short.", ago=.9, length=.5)
        self.poll()
        self.decide.assert_called_once()
        self.now += 1
        self.say("¿Qué mostramos?", ago=.5, actor="second", length=.4)
        self.poll()
        self.assertEqual(self.decide.call_count, 2)
        self.assertFalse(self.context()["addressed"])
        self.assertIn("Our slot", repr(self.context()))
        self.assertNotIn("private-identifier", repr(self.context()))
        self.assertNotEqual(self.context()["discussion"][-1]["speaker"], self.context()["discussion"][-2]["speaker"])
        self.output.assert_not_called()

    def test_final_question_can_start_immediately_but_never_speaks_over_someone(self):
        self.say("Is the build ready, Aster?", ago=0)
        self.poll()
        self.decide.assert_called_once()
        self.output.assert_not_called()
        self.poll(.4)
        self.output.assert_called_once()
        self.queued.assert_called_once()
        self.assertTrue(all(isinstance(n,float) and n>=0 for n in self.queued.call_args.args))
        self.now += 1
        self.say("Aster, and next week?", ago=.4, length=.4)
        self.poll()
        self.assertEqual(self.decide.call_count, 2)

    def test_earlier_speaker_still_holds_the_floor(self):
        self.say("We need to test the venue.", ago=0, length=7)
        self.say("Which one?", ago=1, actor="second")
        self.poll()
        self.output.assert_not_called()
        self.poll(.5)
        self.output.assert_called_once()
        self.decide.assert_called_once()

    def test_long_call_retains_early_subject_adjacent_answer_and_interpreting_changes(self):
        for i in range(90):
            self.say({11:"Please interpret in English and Spanish.",
                      26:"Where is the Valencia demonstration?", 27:"In the east hall.",
                      39:"We are done translating now.", 52:"My verification code is secret.",
                      60:"Contact me at https://example.invalid/"}.get(i, f"Checking item {i}."),
                     ago=700-7*i)
        self.post("Never forward this direct message.", audience="private")
        self.post("Conflicting channel.", ago=4)
        self.chats[-1]["via"] = "caption"
        self.say("Which hall for Valencia?")
        self.poll()
        current = self.context()
        earlier = repr(current["earlier_in_call"])
        for expected in ("east hall", "Please interpret", "done translating", "Valencia demonstration"):
            self.assertIn(expected, earlier)
        for private in ("secret", "Conflicting channel", "example.invalid", "private-identifier", "direct message"):
            self.assertNotIn(private, repr(current))
        self.assertLessEqual(len(current["discussion"]),12)
        self.assertLessEqual(len(current["earlier_in_call"]),8)
        self.output.assert_called_once()

    def test_earlier_aster_answer_survives_another_reply_without_taking_the_floor(self):
        self.say("Where should we start?", ago=180)
        self.say("Start with the orchard.", ago=175, actor="aster-device")
        self.rows[-1]["speaker_name"] = "Aster Venn (Guest)"
        self.say("When should we start?")
        self.poll()
        self.assertEqual(self.output.call_count, 1)
        self.now += 4
        self.say("Tomorrow.", actor="aster-device")
        self.rows[-1]["speaker_name"] = "Aster Venn"
        self.poll()
        self.decide.assert_called_once()
        self.now += 5
        self.say("Aster, where did you suggest starting earlier in this call?")
        self.say("Aster, who goes next?", actor="aster-device")  # Late echo at the same timestamp.
        self.rows[-1]["speaker_name"] = "Aster Venn"
        self.decide.return_value = "At the orchard."
        self.poll()
        self.poll(1)
        context = self.context()
        self.assertEqual(context["previous_response"], "Tomorrow.")
        self.assertIn({"speaker":"Aster", "via":"caption", "text":"Start with the orchard."},
                      context["discussion"])
        self.assertTrue(context["discussion"][-1]["text"].startswith("Aster, where"))
        self.assertNotIn("aster-device", repr(context))
        self.assertNotIn("who goes next", repr(context))
        self.assertEqual((self.decide.call_count, self.output.call_count), (2, 2))

    def test_edited_studio_history_blocks_playback_and_stays_in_this_admission(self):
        self.say("Prior call answer.", ago=810)
        self.rows[-1]["speaker_name"] = "Aster"
        for i in range(60):
            self.say("The rehearsal is in Mestre." if i == 17 else f"Item {i}.", ago=600-8*i)
            if i == 17:
                self.rows[-1]["speaker_name"] = "Aster"
        self.say("Aster, what did you say about the rehearsal?")
        def correct(_):
            self.rows[18]["transcription"]["transcript"] = "The rehearsal is in Venice."
            return b"obsolete"
        self.render.side_effect = correct
        self.poll()
        self.assertIn("Mestre", repr(self.context()["earlier_in_call"]))
        self.assertNotIn("Prior call", repr(self.context()))
        self.output.assert_not_called()
        self.assertIn("superseded", self.signals)

    def test_echoed_clarification_does_not_break_the_human_lookup_pair(self):
        self.room.approved.grant = SimpleNamespace(allow_search=True)
        self.decide.side_effect = ["Which city?", "Warm."]
        self.say("Aster, what is the temperature?")
        self.poll()
        self.now += 7
        self.say("Which city?", ago=4, actor="aster-device")
        self.rows[-1]["speaker_name"] = "Aster"
        self.say("Vancouver")
        self.poll()
        self.assertEqual(self.context()["_lookup"], "what is the temperature in Vancouver?")
        self.assertEqual(self.context()["discussion"][-2]["speaker"], "Aster")
        self.assertEqual(self.output.call_count, 2)

    def test_revised_earlier_context_cancels_obsolete_answer(self):
        self.say("The launch is in the north room.", ago=280)
        self.say("Which room is the launch in?")
        def revise(line):
            self.rows[0]["transcription"]["transcript"] = "The launch moved to the south room."
            return b"stale"
        self.render.side_effect = revise
        self.poll()
        self.output.assert_not_called()
        self.assertIn("superseded", self.signals)

    def test_unrelated_chat_cannot_hide_a_spoken_question_or_direct_message(self):
        self.say("Where is the rehearsal?")
        self.post("Coffee is here.")
        self.poll()
        self.output.assert_called_once()
        self.now += 9
        self.decide.return_value = "Two."
        self.post("Aster, how many slides?", ago=3)
        self.post("Tea is here.", actor="another")
        self.poll()
        self.assertEqual(self.output.call_count, 2)
        self.assertEqual(self.context()["discussion"][-1]["via"], "chat")

    def test_repeat_is_allowed_on_a_new_request_only(self):
        self.say("When is our demo?")
        self.poll()
        for request in ("Can you repeat that please?", "Áster, repítelo por favor."):
            self.now += 8
            self.say(request)
            self.poll()
            self.poll(2)
        self.now += 8
        self.say("Do not repeat that.")
        self.poll()
        self.assertEqual(self.output.call_count, 3)
        self.assertEqual(self.decide.call_count, 4)

    def test_a_pair_of_public_messages_in_one_poll_has_one_answer(self):
        self.post("Aster, where is the demo?", ago=4)
        self.post("Which room?", ago=2)
        self.poll()
        self.poll(3)
        self.assertTrue(self.context()["shared_chat_follow_up"])
        self.assertIn("where is the demo", repr(self.context()))
        self.output.assert_called_once()
        self.decide.assert_called_once()

    def test_public_follow_up_cannot_bypass_screening(self):
        self.post("Aster, where is the demo?")
        self.poll()
        self.now += 8
        self.post("My verification code is fictional.")
        self.poll()
        self.decide.assert_called_once()

    def test_stale_instructions_do_not_trigger_and_leave_preempts_new_question(self):
        self.say("Please interpret in Spanish.", ago=24)
        self.poll()
        self.say("Áster, sal de la reunión.", ago=3)
        self.say("What's next?", ago=1)
        with self.assertRaises(org_runtime.Interrupted):
            self.poll()
        self.decide.assert_not_called()
