"""Verify both Meet recall readers against one synthetic connector."""

from unittest import TestCase
from unittest.mock import Mock

from studio import org_meet_continuity as continuity, org_meet_history as history
from tests import test_org_meet_one_memory as scripted
from tests.test_org_meet_history import NOW, START, SESSION, bot, caption, event, message


class SpeakerEvidence(TestCase):
    def setUp(self):
        self.speech, self.chat = [], []
        self.pages = {"": [bot(key=SESSION, metadata={"studio_shared_chat":"yes"})],
                      "/bot_test/transcript": self.speech, "/bot_test/chat_messages": self.chat}
        self.api = Mock(side_effect=self.pages.__getitem__)

    def room(self, query, **options):
        return continuity.room_recall(self.api, NOW, "abc-defg-hij", query, shared_chat=True, **options)

    def readers(self, query="What number did I say on the last call?"):
        return history.search(self.api, NOW, query), self.room(query)

    def test_self_captions_and_sender_flags_do_not_supply_or_echo_a_reference(self):
        self.speech.append(caption("The number is 7031.", speaker_is_host=True))
        for fields in ({"speaker_name":" Aster Venn (Guest)"}, {"speaker_name":"ASTER"},
                       {"speaker_is_bot":True}, {"is_self":True}, {"participant":{"is_bot":True}}):
            self.speech.append(caption("5624.", START+len(self.speech)+10, **fields))
        self.chat.extend([message("5624.", START+20, sender_name="Aster Venn"),
                          message("5624.", START+21, sender_is_self=True)])
        for items in self.readers("What was the last number?"):
            self.assertEqual([r["text"] for r in items], ["The number is 7031."])
        self.speech.clear()
        for items in self.readers("What number did we post in chat?"):
            self.assertEqual(items, [])

    def test_unconfirmed_later_numeric_echoes_never_win_even_as_fallbacks(self):
        for text in ("Was the number 5624", "Hey Aster, is the number 5624",
                     "The number was 5624, right", "Maybe the number is 5624.",
                     "The number is 5624, I think.", "The number is not 5624.",
                     "The number wasn't 5624.", "My guess is number 5624.",
                     "¿Era el número 5624?", "El número no es 5624.", "Creo que el número es 5624.",
                     "I think the number was five six two four."):
            with self.subTest(text=text):
                self.speech[:] = [caption("The number is 7031."), caption(text, START+10)]
                self.chat[:] = [message(text, START+15)]
                for items in self.readers("What was the last number?"):
                    self.assertEqual([r["text"] for r in items], ["The number is 7031."])
                self.speech.pop(0)
                for items in self.readers("What was the last number?"):
                    self.assertEqual(items, [])

    def test_repeated_questions_and_aster_echoes_do_not_replace_a_decision(self):
        self.speech.extend([caption("Welcome.", START+1),
                            caption("We chose green as the cover color.", START+2),
                            caption("The cover color was blue.", START+3, speaker_name="Aster Venn")])
        self.speech.extend(caption("Was the cover color blue", START+i) for i in range(4,80))
        for query in ("What was the cover color?", "What did I say about the cover color?"):
            for items in self.readers(query):
                self.assertEqual(items[0]["text"], "We chose green as the cover color.")
                self.assertNotIn("The cover color was blue.", str(items))
        self.speech.pop(1)
        for query in ("What was the cover color?", "What did I say about the cover color?"):
            for items in self.readers(query):
                self.assertEqual(items, [])

    def test_active_call_private_lookup_keeps_unwritten_correction_and_its_source(self):
        fixture = scripted.OneAster()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        f = fixture.f
        fixture.poll("We chose Cedar for the project name.")
        fixture.poll("Actually, make that Juniper instead.")
        fixture.pages[""]["results"] = [bot("bot_today", START, key=fixture.ctl.active.session,
            state="joined_recording", events=[event("joined_meeting", START)])]
        fixture.pages["/bot_today/transcript"] = fixture.rows
        fixture.pages["/bot_today/chat_messages"] = []
        f.request.side_effect = fixture.provider
        f.owner_action("ask", member_id="coordinator", body="What did I say on this call about the project name?")
        self.assertTrue(f.tick(after=5, answer="Juniper.", meet_action="none"))
        rows = f.sent[-1]["private_recollection"]
        self.assertIn("Juniper", rows[0]["text"])
        self.assertIn("Cedar", rows[1]["text"])
        self.assertGreater(rows[0]["at"], rows[1]["at"])
        self.assertFalse(f.rows("SELECT id FROM org_notes WHERE source='Meet takeaway'"))

    def test_chained_corrections_follow_a_topic_in_voice_or_approved_chat(self):
        for data, make in ((self.speech, caption), (self.chat, message)):
            self.speech.clear()
            self.chat.clear()
            data.extend([make("Actually, let's use Spruce instead.", START+20),
                         make("We chose Cedar for the project name.", START+2),
                         make("Actually, make that Juniper instead.", START+9)])
            data.extend(make("An unrelated update.", START+i) for i in range(21,100))
            private, group = self.readers("What was the project name?")
            for rows in (private, group):
                self.assertIn("Spruce", rows[0]["text"])
                self.assertIn("Cedar", rows[1]["text"])
                self.assertIn("Juniper", rows[2]["text"])
            self.assertNotIn("private-id", str(private))
            self.assertNotIn("Riley", str(group))
            self.assertNotIn("Casey", str(group))
            self.assertTrue(all(set(item)=={"calls_ago","via","text"} for item in group))

    def test_corrections_stop_at_a_speaker_change_gap_or_unrelated_topic(self):
        line = "Actually, make that Juniper instead."
        for start, end, gap in (
                ({"speaker_uuid":"one"}, {"speaker_uuid":"two"}, []),
                ({}, {"speaker_name":"Morgan"}, []),
                ({"speaker_name":None}, {"speaker_name":None}, []),
                ({}, {"at":START+100}, []),
                ({}, {}, [caption("The display uses neutral colors.", START+7)]),
                ({}, {}, [caption("See https://example.invalid", START+7)]),
                ({}, {}, [caption("That's right.", START+7, speaker_name="Aster Venn")])):
            with self.subTest(start=start,end=end,gap=gap):
                self.speech[:] = [caption("We chose Cedar for the project name.", START+1, **start),
                                  *gap, caption(line, **{"at":START+10, **end})]
                for rows in self.readers("What was the project name?"):
                    self.assertIn("Cedar", rows[0]["text"])
                    self.assertNotIn("Juniper", str(rows))

    def test_answers_can_be_amended_by_the_same_speaker_in_the_same_medium(self):
        self.speech.extend([caption("Which venue was selected?", START+1, speaker_name="Morgan"),
                            caption("The south hall.", START+5, speaker_uuid="one"),
                            caption("Correction, the north hall.", START+10, speaker_uuid="one")])
        self.chat.append(message("Actually, make that the west hall.", START+15, sender_uuid="one"))
        for rows in self.readers("What venue was selected?"):
            self.assertIn("north hall", rows[0]["text"])
            self.assertIn("venue", str(rows))
            self.assertNotIn("west hall", str(rows))

    def test_newer_other_topic_does_not_replace_a_correction_or_short_answer(self):
        self.speech.append(caption("Ticket number 5624 is open."))
        older = START-600
        self.pages[""].append(bot("bot_prior", older, key="b"*32))
        for first, answer, query in (
                ("The demo number is 5671.", "Sorry, I meant 7031.", "What was the demo number?"),
                ("What was the demo code?", "7031.", "What demo code did I tell you?"),
                ("El número de la demo era 5671.", "Corrección, ahora usa 7031.",
                 "¿Cuál era el número de la demo?")):
            with self.subTest(answer=answer):
                self.pages["/bot_prior/transcript"] = [
                    caption(first, older+8), caption(answer, older+12),
                    caption("Ticket number 5647 is closed.", older+15)]
                self.assertEqual(self.room(query), [{"calls_ago":2, "via":"captions", "text":answer}])
        self.assertEqual(self.room("What was the saffron number?"), [])
        self.assertIn("5624", self.room("What number did I ask you to remember?")[0]["text"])

    def test_local_recency_uses_statement_time_without_a_second_fetch(self):
        self.speech.extend([caption("The demo number was 5624."),
                            caption("Correction, use 7031 instead.", START+25)])
        query = "What was our demo number?"
        self.assertEqual(self.room(query,include_time=True),
                         [{"calls_ago":1,"via":"captions","text":"Correction, use 7031 instead.",
                           "at":START+25}])
        self.assertEqual(self.api.call_count,3)
        self.assertNotIn("at", self.room(query)[0])

    def test_private_owner_and_next_room_both_ignore_aster_repeating_an_old_value(self):
        fixture = scripted.OneAster()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.pages.update(self.pages)
        self.speech.extend([caption("The demo number is 7031."),
                            caption("The demo number is 5624.", START+10, speaker_name="Aster Venn")])
        question = "What demo number did I say in the last meeting?"
        f = fixture.f
        f.owner_action("ask", member_id="coordinator", body=question)
        self.assertTrue(f.tick(after=5, answer="7031.", meet_action="none"))
        self.assertIn("7031", str(f.sent[-1]["private_recollection"]))
        self.assertNotIn("5624", str(f.sent[-1]))
        fixture.poll(question, line="7031.")
        self.assertIn("7031", str(fixture.sent[-1]))
        self.assertNotIn("5624", str(fixture.sent[-1]))
        fixture.audio.assert_called_once()
