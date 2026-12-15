"""Technical Meet speech and screening with fake turns and no audio devices."""
from unittest import TestCase
from unittest.mock import Mock

from studio import org_meet, org_meet_history, org_meet_memory, org_voice
from tests import test_org_runtime as scripted
from tests.test_org_meet_discussion import caption


class EngineeringSpeech(TestCase):
    def test_source_question_and_reply_survive_caption_and_chat(self):
        f = scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        epoch = f.one("SELECT epoch FROM org_control")[0]
        question = "Aster, ¿qué cambia en src/amount.cpp?"
        answer = "Revisa src/amount.cpp y test_amount.py, nunca el consenso."

        def reply(name, model, context, schema, instructions, *, before_send, **options):
            before_send()
            self.assertEqual(context["discussion"][-1]["text"], question)
            return {"action": "answer", "line": answer}, scripted.USAGE

        f.request.side_effect = reply
        for via in ("caption", "chat"):
            with self.subTest(via=via):
                f.now += 15
                room = org_meet.Conversation(f.path, epoch, f.now + 60, "", clock=lambda: f.now,
                                             follow_discussion=True)
                row = dict(caption(question, (f.now-3)*1000), via=via)
                render, output = Mock(return_value=b"audio"), Mock()
                for _ in range(2):
                    room.consider(lambda: [row], render, output, finalized=True)
                render.assert_called_once_with(answer)
                output.assert_called_once()
        self.assertEqual(f.usage()["calls"], 2)

    def test_only_standalone_source_references_pass_the_domain_filter(self):
        for ref in ("src/core/amount.cpp", "amount.hpp", "test_amount.py", "amount_test.py",
                    "tests/formatter.py", "src/main.rs"):
            line = f"Check {ref}."
            self.assertEqual(org_meet_memory.safe_body(line), line)
        for other in ("https://src/amount.cpp", "//src/amount.cpp", "www.amount.cpp",
                      "amount.cpp/path", "amount.cpp:8000", "test_amount.py?x=1",
                      "test_amount.py.example", "team.example/src/amount.cpp", "build.py", "info.rs",
                      "info.cc", "user@amount.cpp", "mailto:team", "tel:555", "API_KEY=demo",
                      "src/api_key.cpp", "test_secret.py", "src/abc-defg-hij.cpp", "Speaker 1: text"):
            with self.subTest(other=other):
                self.assertFalse(org_meet_memory.safe_body(f"Check src/amount.cpp and {other}."))
        for private in ("123-555-0198", "12 Cedar Road", "Mi contraseña es ficticia."):
            self.assertFalse(org_meet_history._safe(f"Test test_amount.py and {private}."))

    def test_type_arguments_mapping_and_comparison_survive_speech_markup(self):
        line = ('[[rate 80]] <voice name="other">std::optional<CAmount></voice> '
                '120000000 -> 1.20000000 SYS > 1.2 SYS.')
        self.assertEqual(org_voice._plain(line),
                         "std::optional of CAmount 120000000 arrow 1.20000000 sis greater than 1.2 sis.")
        self.assertEqual(org_voice._plain(line, spanish=True),
                         "std::optional de CAmount 120000000 flecha 1.20000000 sis mayor que 1.2 sis.")
        self.assertEqual(org_voice._plain("std::pair<int, std::string> if a<b and c>=d"),
                         "std::pair of int, std::string if a less than b and c at least d")
        self.assertEqual(org_voice._plain("Use<voice> std::vector<std::optional<CAmount>>.</voice>"),
                         "Use std::vector of std::optional of CAmount.")

    def test_legacy_spanish_directions_still_defer_to_an_explicit_tag(self):
        line = "Revisa únicamente el formateador."
        self.assertEqual(org_voice.language_for(line), "es-419")
        self.assertEqual(org_voice.language_for(line, "es-ES"), "es-ES")
        self.assertEqual(org_voice.language_for(line, "en-US"), "en-US")
        self.assertEqual(org_voice.language_for("The Spanish form uses revisa el campo."), "en-US")
