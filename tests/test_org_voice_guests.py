"""Offline checks at the Kokoro worker boundary. No models or devices needed."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import org_voice as voice
from tests.test_org_voice import fake_worker


class GuestSpeech(TestCase):
    def setUp(self):
        self.worker = fake_worker()
        self.launch = self.enterContext(patch.object(voice, "_start", return_value=self.worker))
        self.addCleanup(voice._stop)

    def packets(self):
        return [json.loads(row) for row in self.worker.stdin.getvalue().splitlines()]

    def test_same_greeting_keeps_three_distinct_voices_in_one_meet_worker(self):
        line = "Hi, how’s it going?"
        for member in ("coordinator", "marketing", "engineering-tools", "coordinator"):
            audio = voice.speak(member, line, meet=True)
            self.assertIs(voice.speak(member, line, meet=True), audio)
        self.launch.assert_called_once()
        packets = self.packets()
        self.assertEqual([p[1] for p in packets], [line] * 4)
        self.assertEqual([p[0][0] for p in packets], ["af_heart", "af_bella", "bf_emma", "af_heart"])
        self.assertEqual(packets[0], packets[-1])
        self.assertTrue(all(p[0][1] is None for p in packets))
        self.assertEqual(voice.profile("engineering-tools")["voice"], "Emma")

    def test_guests_use_regional_spanish_without_losing_their_own_voice(self):
        for speaker in ("marketing", "engineering-tools"):
            for tag in ("es-419", "es-ES", "en-US"):
                voice.speak(speaker, "Aster, ¿3 < 4?", language=tag)
        packets = self.packets()
        for offset, name in ((0, "af_bella"), (3, "bf_emma")):
            latam, spain, english = packets[offset:offset+3]
            self.assertEqual([p[0][0] for p in (latam, spain, english)], [name] * 3)
            self.assertEqual((latam[2], spain[2]), ("es-419", "es"))
            self.assertEqual(latam[1], "Áster, ¿3 menor que 4?")
            self.assertEqual(english[1], "Aster, ¿3 less than 4?")
            self.assertEqual(len(english), 2)

    def test_us_glides_use_single_tokens_and_preserve_stress_and_pauses(self):
        line = "Hey, team. Hi, how’s it going?"
        phonemes = "hˈeɪ, tˈiːm. hˈaɪ, hˌaʊz ɪt ɡˈoʊɪŋ?"
        vocab = set(phonemes + "IAWO")
        with patch.object(voice, "_phonemizer") as backend:
            backend.return_value.phonemize.return_value = [phonemes]
            self.assertEqual(voice._pronunciation(line, "en-us", vocab), "hˈA, tˈim. hˈI, hˌWz ɪt ɡˈOɪŋ?")
            backend.return_value.phonemize.assert_called_once_with([line])
            for language in ("en-gb", "es", "es-419"):
                self.assertEqual(voice._pronunciation(line, language, vocab), phonemes)
