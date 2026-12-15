"""Private, read-only Meet recall from synthetic adapter responses."""
import json
import struct
from unittest import TestCase
from unittest.mock import Mock

from studio import org_meet_history as history
from tests.test_org_meet_history import NOW, START, SESSION, bot, caption, message


class CallSearch(TestCase):
    def setUp(self):
        self.chat = []
        self.speech = []
        self.pages = {"": [bot()], "/bot_test/chat_messages": self.chat,
                      "/bot_test/transcript": self.speech}
        self.api = Mock(side_effect=self.pages.__getitem__)

    def search(self, query, index=None):
        matches = history.search(self.api, NOW, query, index)
        self.assertLessEqual(len(matches), 5)
        self.assertLessEqual(len(json.dumps(matches, ensure_ascii=False).encode()), 4000)
        return [m["text"] for m in matches]

    def test_early_question_and_reply_survive_later_speech_and_chat_in_both_calls(self):
        first = START - 600
        question = "Who will lead the saffron release?"
        answer = "Riley will, on Thursday."
        self.pages[""] += [bot("bot_older", first), bot("bot_expired", START - 86401),
                           bot("bot_third", first - 300)]
        for ident, start in (("bot_older", first), ("bot_test", START)):
            self.pages[f"/{ident}/chat_messages"] = [
                message("The calendar is unchanged. " * 4, start+i) for i in range(20, 110)]
            self.pages[f"/{ident}/transcript"] = [
                caption("Did you say we should call about the meeting?", start+i)
                for i in range(20, 110)]
        # Deliberately supply the answer first in the adapter response.
        self.pages["/bot_older/transcript"].extend([
            caption(answer, first+6, speaker_name="Morgan"), caption(question, first+1)])
        self.assertNotIn(answer, str(history.recall(self.api, NOW)))
        self.api.reset_mock()
        result = self.search("What did Casey say about saffron in our meeting?")
        self.assertEqual(result[:2], [question, answer])
        self.assertEqual(self.api.call_count, 5)
        self.assertNotIn("bot_third", str(self.api.call_args_list))
        self.assertNotIn("bot_expired", str(self.api.call_args_list))

    def test_unpunctuated_speech_and_reverse_lookup_of_the_reply(self):
        question = "When should we start the pilot"
        answer = "Thursday after lunch."
        self.speech.extend([caption(question), caption(answer, START + 12, speaker_name="Morgan")])
        self.assertEqual(self.search("What did we decide about the pilot?"), [question, answer])
        self.assertEqual(self.search("What was Thursday for?"), [answer, question])
        self.speech[1]["timestamp_ms"] = (START + 100) * 1000
        self.assertNotIn(answer, self.search("What was the pilot?"))

    def test_equal_timestamps_preserve_source_order_for_the_exchange(self):
        question = "¿Quién lleva la documentación?"
        answer = "Marta se encargará."
        self.speech.extend([caption(question), caption(answer, speaker_name="Alex")])
        self.assertEqual(self.search("¿Qué dijimos sobre la documentación?"), [question, answer])

    def test_written_reference_survives_later_posts_and_the_missing_encoder(self):
        self.chat.append(message("607121"))
        self.chat.extend(message("Another update to the weekly agenda. " * 3, START+i)
                         for i in range(15, 100))
        self.speech.extend(caption("Which number did Riley paste in the Meet chat?", START+i)
                           for i in range(12, 25))
        broken = Mock()
        broken.query.side_effect = OSError("unavailable")
        self.assertEqual(self.search("What number did Riley paste in the Meet chat?", broken)[0], "607121")

    def test_summary_uses_distinct_moments_in_the_latest_call_without_query_overlap(self):
        opening = "We settled on the yellow cover."
        closing = "Morgan takes the next shift."
        self.speech.extend([caption(opening), caption(closing, START+95)])
        self.speech.extend(caption("Another quick calendar check. " * 4, START+i)
                           for i in range(15, 90))
        self.chat.extend(message("Thanks!", START+i) for i in range(96, 113))
        self.pages[""].append(bot("bot_yesterday", START-7200))
        self.pages["/bot_yesterday/transcript"] = [caption("Yesterday was different.", START-7195)]
        self.pages["/bot_yesterday/chat_messages"] = []
        for question in ("What did we discuss?", "What did we talk about on the last call?",
                         "Aster, what did we just talk about?", "What was our conversation about?",
                         "Recap our meeting", "¿De qué hablamos?", "¿Qué discutimos en la reunión?",
                         "¿Puedes resumir la reunión?", "¿Qué hablamos en la última llamada?"):
            with self.subTest(question=question):
                items = self.search(question)
                self.assertIn(opening, items)
                self.assertIn(closing, items)
                self.assertNotIn("Yesterday was different.", items)
                self.assertEqual(len(items), len(set(items)))
        self.assertFalse(self.search("Call me."))
        self.assertFalse(self.search("Can we talk?"))
        self.chat.clear()
        self.assertFalse(self.search("What should we cook?"))
        self.assertFalse(self.search("What did we discuss about cooking?"))

    def test_only_safe_rows_reach_the_small_encoder_batch_or_an_adjacent_answer(self):
        self.chat.extend([message("Saffron private", to="participant"),
                          message("Saffron public", sender_name="private@example.invalid")])
        self.speech.extend([caption("Who leads saffron?", START+1),
                            caption("Saffron private", START+2, via="chat", to="everyone"),
                            caption("Saffron private", START+3, to="participant"),
                            caption("Saffron private password: sample", START+4),
                            caption("Saffron private", START+119, duration_ms=2000),
                            caption("Saffron private", START-1)])
        self.speech.extend(caption("Ordinary debrief line " + str(i), START+20+i//10)
                           for i in range(900))
        index = Mock()
        index.query.return_value = "toy", struct.pack("ff", 1, 0)
        index.encoder.encode.side_effect = lambda texts, query: [None] * len(texts)
        items = self.search("Who leads saffron?", index)
        self.assertEqual(items[0], "Who leads saffron?")
        index.encoder.encode.assert_called_once()
        batch, = index.encoder.encode.call_args.args
        self.assertIn("Who leads saffron?", batch)
        self.assertLessEqual(len(batch), 24)
        self.assertNotIn("private", str(batch + items))
        self.pages[""] = [bot(key=SESSION)]
        self.api.reset_mock()
        self.assertNotIn("Saffron public", self.search("What did we discuss?"))
        self.assertNotIn("chat_messages", str(self.api.call_args_list))

    def test_whole_unicode_excerpts_fit_both_budgets(self):
        lines = ["Saffron " + "🌼" * 300 + str(i) for i in range(9)]
        self.speech.extend(caption(line, START+i) for i, line in enumerate(lines))
        self.assertLessEqual(len(json.dumps(history.recall(self.api, NOW), ensure_ascii=False).encode()), 4000)
        items = self.search("Saffron?")
        self.assertTrue(items)
        self.assertTrue(set(items).issubset(lines))
