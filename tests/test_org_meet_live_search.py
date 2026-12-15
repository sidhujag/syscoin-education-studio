"""Private Recall against a local fixture, with no model, connector or persisted transcript."""
import json
from unittest import TestCase
from unittest.mock import Mock

from studio import org_meet_history as history
from tests.test_org_meet_history import NOW, START, SESSION, bot, caption, event, message

SESSION_ID = SESSION.replace("-", "")
EARLIER = START - 900


def live(**fields):
    defaults = dict(key=SESSION_ID, state="joined_not_recording", metadata={"studio_shared_chat": "yes"},
                    events=[event("joined_meeting", START)])
    return bot("bot_current", **{**defaults, **fields})


class PrivateLiveSearch(TestCase):
    def setUp(self):
        self.chat = [message("The Studio code I posted in the meeting was 9821.")]
        self.speech = [caption("What is the Studio code?", START+20), caption("4617.", START+22)]
        self.bots = [bot("bot_last", EARLIER), live()]
        self.pages = {"": self.bots, "/bot_current/chat_messages": self.chat,
                      "/bot_current/transcript": self.speech,
                      "/bot_last/chat_messages": [message("The Studio code was 6721.", EARLIER+5)],
                      "/bot_last/transcript": [caption("The number I said was 3421.", EARLIER+7)]}
        self.get = Mock(side_effect=self.pages.__getitem__)

    def search(self, text="What was the Studio code in this call?", session=SESSION_ID):
        self.get.reset_mock()
        items = history.search(self.get, NOW, text, active_session=session, active_chat=True)
        self.assertLessEqual(len(items), 5)
        self.assertLessEqual(len(json.dumps(items, ensure_ascii=False).encode()), 4000)
        self.assertNotIn(SESSION_ID, str(items))
        return items

    def test_only_the_exact_session_can_include_joined_rows(self):
        for state in ("joined_not_recording", "joined_recording"):
            self.bots[1] = live(state=state)
            for invalid in ("", None, "0"*32, SESSION, SESSION_ID.upper(), SESSION_ID+"x"):
                self.assertEqual(self.search(session=invalid), [])
                self.assertNotIn("transcript", str(self.get.call_args_list))
            self.assertEqual(self.search()[0]["text"], "4617.")
            self.assertNotIn("bot_last", str(self.get.call_args_list))
        self.assertNotIn("4617", str(history.recall(self.get, NOW)))
        self.assertNotIn("4617", str(history.search(self.get, NOW, "What code did I say?")))

    def test_admission_and_unexpired_window_are_required_with_no_exit(self):
        joined = event("joined_meeting", START)
        for candidate in (live(state="joining"), live(state="waiting_room"), live(state="ended"),
                          live(events=[]), live(events=[joined,joined]), live(events=[{}]),
                          live(events=[dict(joined,created_at="not a time")]),
                          live(events=[event("joined_meeting", NOW+1)]),
                          live(events=[event("joined_meeting", NOW-1800)]),
                          live(events=[joined,event("leave_requested", NOW-5)]),
                          live(events=[joined,event("left_meeting", NOW-2)]),
                          live(meeting_url="https://example.invalid/abc-defg-hij")):
            with self.subTest(candidate=candidate):
                self.bots[1] = candidate
                self.assertFalse(self.search())
                self.assertNotIn("bot_current", str(self.get.call_args_list))
        self.bots[1:] = [live(), live()]
        self.assertFalse(self.search())

    def test_same_audience_and_time_filters_cover_current_transcript(self):
        self.bots[1] = live(metadata={})
        self.speech.extend([caption("Code 4011.", START-1), caption("Code 4012.", NOW),
                            caption("Code 4013.", NOW-1, duration_ms=1001),
                            caption("Code 4014.", NOW-5, via="chat", to="everyone"),
                            caption("Code 4015.", NOW-2, to="participant"),
                            caption("My verification code is 4016.", NOW-8)])
        self.chat.append(message("Code 4017.", to="participant"))
        items = self.search()
        self.assertEqual(items[0]["text"], "4617.")
        self.assertNotIn("chat_messages", str(self.get.call_args_list))
        self.assertNotIn("401", str(items))
        self.bots[1] = live()
        self.assertNotIn("401", str(self.search()))
        self.speech.clear()
        self.chat.clear()
        self.assertEqual(self.search(), [])

    def test_current_chat_needs_both_the_grant_and_adapter_opt_in(self):
        for options in ({}, {"active_chat": False}, {"active_chat": 1}, {"active_chat": "yes"}):
            self.get.reset_mock()
            result = history.search(self.get, NOW, "What code did I post on this call?",
                                    active_session=SESSION_ID, **options)
            self.assertNotIn("9821", str(result))
            self.assertNotIn("chat_messages", str(self.get.call_args_list))
        self.assertIn("9821", self.search("What code did I post on this call?")[0]["text"])

    def test_voice_only_never_supplies_a_numeric_post_instead(self):
        self.speech.clear()
        self.chat.append(message("8765", START+30))
        for question in ("What number did I say on this call?", "¿Qué código dije en esta reunión?"):
            self.assertFalse(self.search(question))
            self.assertNotIn("chat_messages", str(self.get.call_args_list))

    def test_explicit_current_request_never_substitutes_an_older_call(self):
        self.bots.pop()
        for query in ("What was the code on this call?", "What did we discuss in the current meeting?",
                      "What is the reference in this Google Meet?", "¿Qué código dije en esta llamada?",
                      "¿Qué número dije en la reunión actual?"):
            self.assertFalse(self.search(query))
            self.assertNotIn("bot_last", str(self.get.call_args_list))
        self.assertIn("3421", str(self.search("What number did I say in the last meeting?")))

    def test_latest_spoken_value_and_question_beat_older_posts_and_later_echoes(self):
        self.speech.extend(caption("What was the Studio code again?", START+60+i) for i in range(70))
        self.chat.extend(message("The latest post about a Studio code.", START+60+i) for i in range(30))
        for question in ("What was the Studio code?", "What code did I give you on the call?", "What number did I tell you in the meeting?",
                         "What was the code I said?", "¿Cuál era el código que dije?",
                         "¿Qué número te dije en la reunión?"):
            with self.subTest(question=question):
                answer, prompt, *_ = self.search(question)
                self.assertEqual((answer["text"], answer["via"]), ("4617.", "captions"))
                self.assertEqual(prompt["text"], "What is the Studio code?")
        self.assertIn("9821", self.search("What number did I post in the chat?")[0]["text"])
        self.assertIn("9821", self.search("¿Qué código escribí en el chat?")[0]["text"])

    def test_spoken_correction_and_bare_spanish_reply_survive_unrelated_counts(self):
        self.speech.extend([caption("El código era 1234.", START+40),
                            caption("¿Qué número dijiste?", START+60), caption("1444", START+64)])
        self.speech.extend(caption(f"We reviewed {i} articles.", START+75+i) for i in range(60))
        self.chat.append(message("The Studio code is 8822.", START+160))
        result = self.search("¿Qué número dije en esta llamada?")
        self.assertEqual([p["text"] for p in result[:2]], ["1444", "¿Qué número dijiste?"])
        self.assertEqual(self.search("What number did I say out loud?")[0]["text"], "1444")

    def test_unrelated_numbers_never_win_topic_or_count_searches(self):
        self.speech.append(caption("Valencia hosts the event.", START+50))
        self.assertEqual(self.search("Where is the event?")[0]["text"], "Valencia hosts the event.")
        self.speech[:] = [caption("4617.", START+40)]
        self.chat.clear()
        self.bots[:] = [live()]
        for question in ("What do we know about pelicans?", "Review the source code.",
                         "What was the number of articles?", "¿Cuál es el número de los artículos?"):
            self.assertFalse(self.search(question))

    def test_talk_so_far_and_correction_keep_the_subject_and_speaker(self):
        self.speech[:] = [caption("We present on Friday.",START+20),
                          caption("The demo number is 4617.", START+30),
                          caption("Sorry, I meant 9247.", START+34)]
        for query in ("What did I tell you a minute ago?", "What have we talked about so far?",
                      "Can you remind me what we decided in the call?"):
            self.assertIn("Friday",str(self.search(query)))
        self.speech.extend(caption(f"Ticket number {7200+i} is closed.",START+40+i,
                                   speaker_name="Morgan") for i in range(8))
        for query in ("What was the last demo number I said on the call?",
                      "Which demo number did Casey say on this call?"):
            self.assertIn("9247",self.search(query)[0]["text"])
