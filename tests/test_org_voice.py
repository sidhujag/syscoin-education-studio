"""Offline fixtures for Studio speech. The optional model is never imported."""
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch
import wave

from studio import org_voice as voice


PCM = b"\x80\x01\x00\x00" * 60
REPLY = len(PCM).to_bytes(4, "big") + PCM


def fake_worker():
    worker = Mock(stdin=BytesIO(), stdout=BytesIO(REPLY * 8))
    worker.poll.return_value = None
    return worker


class KokoroSpeech(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Offline only")))
        self.enterContext(patch.dict(os.environ, STUDIO_VOICE_DIR="local-voice-fixture"))
        self.launch = self.enterContext(patch.object(subprocess, "Popen", side_effect=lambda *a, **kw: fake_worker()))
        self.addCleanup(voice._stop)

    def test_spanish_voice_and_pronunciation_switch_without_restarting_or_reusing_a_dialect(self):
        for tag in ("es-419","es-419","es-ES","en-US"):
            voice.speak("coordinator","Aster, zkSYS < 3.",language=tag,meet=True)
        self.launch.assert_called_once()
        latam, spain, english = [json.loads(row) for row in voice._worker.stdin.getvalue().splitlines()]
        self.assertEqual([latam[0][0],spain[0][0],english[0][0]],["ef_dora","ef_dora","af_heart"])
        self.assertEqual((latam[2],spain[2],len(english)),("es-419","es",2))
        self.assertIn("Áster, zeta ka sis menor que",latam[1])
        self.assertIn("zee kay sis less than",english[1])
        with self.assertRaises(ValueError):
            voice.speak("coordinator","Texto",language="unknown")

    def test_existing_replies_and_language_overrides(self):
        for text in ("Te escucho perfectamente.", "Buenos días.", "¿Cuándo termina la reunión?"):
            self.assertEqual(voice.language_for(text),"es-419")
        for text in ("We meet in Buenos Aires.", "José, are you ready?", "Can you translate hola?"):
            self.assertEqual(voice.language_for(text),"en-US")
        self.assertEqual(voice.language_for("Listo.","es-ES"),"es-ES")

    def test_known_file_pair_and_override(self):
        self.assertEqual(voice.location(), Path("local-voice-fixture"))
        with patch.dict(os.environ, STUDIO_VOICE_DIR=""):
            self.assertEqual(voice.location(), Path.home()/".cache"/"syscoin-studio"/"voice-kokoro-v1.0")
        self.assertEqual(voice.DIGESTS, {
            "kokoro-v1.0.onnx": "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5",
            "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
        })
        directory = Path(self.enterContext(TemporaryDirectory()))
        synthetic = {name: sha256(name.encode()).hexdigest() for name in voice.DIGESTS}
        with patch.object(voice, "DIGESTS", synthetic):
            for name in synthetic:
                path = directory / name
                self.assertFalse(voice.verified(path))
                path.write_bytes(name.encode())
                self.assertTrue(voice.verified(path))
            path.write_bytes(b"different")
            self.assertFalse(voice.verified(path))
            with self.assertRaises(voice.VoiceUnavailable):
                voice._load(directory)
        self.launch.assert_not_called()

    def test_verified_model_uses_cpu_with_bounded_threads(self):
        ort, kokoro = Mock(), Mock()
        with patch.dict(sys.modules, {"onnxruntime":ort, "kokoro_onnx":kokoro}), \
                patch.object(voice, "verified", return_value=True) as verified:
            voice._load(Path("/fixture"))
        self.assertEqual(verified.call_count, 2)
        ort.disable_telemetry_events.assert_called_once()
        opts = ort.SessionOptions.return_value
        self.assertTrue(1 <= opts.intra_op_num_threads <= 4)
        self.assertEqual(opts.inter_op_num_threads, 1)
        self.assertFalse(opts.enable_cpu_mem_arena)
        opts.add_session_config_entry.assert_any_call("session.intra_op.allow_spinning", "0")
        ort.InferenceSession.assert_called_once_with("/fixture/kokoro-v1.0.onnx", sess_options=opts,
                                                     providers=["CPUExecutionProvider"])
        kokoro.Kokoro.from_session.assert_called_once_with(ort.InferenceSession.return_value,
                                                          "/fixture/voices-v1.0.bin")

    def test_meet_thread_cap_is_limited_by_available_cpus(self):
        ort = Mock()
        with patch.dict(sys.modules, {"onnxruntime": ort, "kokoro_onnx": Mock()}), \
                patch.object(voice, "verified", return_value=True):
            for cores, expected in ((18, 8), (6, 6), (None, 1)):
                with self.subTest(cores=cores), patch.object(os, "cpu_count", return_value=cores):
                    voice._load(Path("/fixture"), meet=True)
                    self.assertEqual(ort.SessionOptions.return_value.intra_op_num_threads, expected)

    def test_meet_worker_is_reused_only_for_meet_and_studio_reverts_to_default(self):
        line = "Can you hear me?"
        for meet, launches in ((False, 1), (True, 2), (True, 2), (False, 3)):
            voice.speak("coordinator", line, meet=meet)
            self.assertEqual(self.launch.call_count, launches)
            argv = self.launch.call_args.args[0][3:]
            with patch.object(sys, "argv", argv), patch.object(sys, "stdin", Mock(buffer=BytesIO())), \
                    patch.object(voice, "_load") as load:
                voice._serve()
            load.assert_called_once_with(voice.location(), meet=meet)

    def test_distinct_leads_and_stable_staff_blends(self):
        ids = ("coordinator", "engineering", "marketing", "community", "developers")
        choices = [voice.profile(key) for key in ids]
        self.assertEqual([p["voice"] for p in choices], ["Heart", "George", "Bella", "Michael", "Kore"])
        self.assertEqual(len({p["rate"] for p in choices}), len(ids))
        staff = {str(i): voice._style("member-" + str(i)) for i in range(40)}
        self.assertEqual(len(set(staff.values())), len(staff))
        for ident, style in staff.items():
            self.assertEqual(style, voice._style("member-" + ident))
            first, second, mix, rate = style
            self.assertEqual(first[:2], second[:2])
            self.assertNotEqual(first, second)
            self.assertTrue(0 < mix < 30 and 145 <= rate <= 175)
        self.launch.assert_not_called()

    def test_meet_heartbeat_preserves_model_only_across_long_silence(self):
        # Advance the idle timer deterministically, without a real speech model.
        with patch.object(voice, "threading") as threads, patch.object(voice, "monotonic") as clock:
            threads.Timer.side_effect = lambda seconds, callback: Mock(interval=seconds)
            voice.speak("coordinator", "One line", meet=True)
            worker, idle = voice._worker, voice._expiry
            self.assertEqual(idle.interval, voice._IDLE)
            clock.return_value = 115
            voice.keep_meet_warm()
            self.assertIs(voice._expiry, idle)
            threads.current_thread.return_value = idle
            clock.return_value = 120
            voice._expire()
            self.assertIsNone(voice._last)
            self.assertIs(voice._worker, worker)
            self.assertEqual(voice._expiry.interval, voice._MEET_GRACE - 5)
            # Another heartbeat can extend the warm model through a second gap.
            threads.current_thread.return_value = voice._expiry
            clock.return_value = 140
            voice.keep_meet_warm()
            clock.return_value = 145
            voice._expire()
            self.assertIs(voice._worker, worker)
            voice.speak("coordinator", "One line", meet=True)
            self.launch.assert_called_once()
            self.assertEqual(len(worker.stdin.getvalue().splitlines()), 2)
            voice._expire()  # Stale timer racing with the fresh reply.
            self.assertIsNotNone(voice._last)
            threads.current_thread.return_value = voice._expiry
            clock.return_value += voice._IDLE
            voice._expire()
            self.assertIsNone(voice._worker)
            self.assertIsNone(voice._last)

    def test_meet_heartbeat_never_launches_or_extends_private_or_busy_workers(self):
        voice.keep_meet_warm()
        self.launch.assert_not_called()
        voice.speak("coordinator", "First", meet=True)
        with voice._SLOT:
            voice.keep_meet_warm()
        self.assertIsNone(voice._meet_until)
        voice.keep_meet_warm()
        self.assertIsNotNone(voice._meet_until)
        voice.speak("coordinator", "Other", meet=False)
        voice.keep_meet_warm()
        self.assertIsNone(voice._meet_until)
        self.assertEqual(self.launch.call_count, 2)

    def test_heartbeat_does_not_revive_an_exited_meet_worker(self):
        voice.speak("coordinator", "One line", meet=True)
        voice._worker.poll.return_value = 1
        voice.keep_meet_warm()
        self.assertIsNone(voice._meet_until)
        self.launch.assert_called_once()

    def test_clean_private_pipe_and_24khz_pcm(self):
        line = ('-n hidden-text\n [[rate 800]] ［［slnc 500］］ <voice name="Other">zkSYS</voice>'
                ' and $SYS on Syscoin. Check 3 < 4.\x00 [testnet only]')
        with patch.dict(os.environ, STUDIO_FIXTURE_SECRET="hidden-value"):
            data = voice.speak("private-id", line)
        with wave.open(BytesIO(data), "rb") as source:
            self.assertEqual((source.getnchannels(), source.getframerate(), source.getsampwidth()), (1, 24000, 2))
            self.assertEqual(source.readframes(source.getnframes()), PCM)
        args, kwargs = self.launch.call_args
        self.assertEqual(args[0][:3], [sys.executable, "-I", "-B"])
        self.assertNotIn("private-id", repr(args))
        self.assertNotIn("hidden-text", repr(args))
        self.assertNotIn("STUDIO_FIXTURE_SECRET", kwargs["env"])
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        self.assertFalse(kwargs.get("shell"))
        style, text = json.loads(voice._worker.stdin.getvalue())
        self.assertEqual(style, list(voice._style("private-id")))
        self.assertEqual(text, "-n hidden-text zee kay sis and sis on Sis coin. Check 3 less than 4. testnet only")
        self.assertNotIn("hidden-text", repr(voice._last))

    def test_invalid_or_busy_does_not_start_a_job(self):
        for text in ("", "  ", "\x00", None, "[[slnc 500]]", "a" * 801):
            with self.subTest(text=repr(text)[:15]), self.assertRaises(ValueError):
                voice.speak("coordinator", text)
        with self.assertRaises(ValueError):
            voice.speak("", "Sample")
        with voice._SLOT, self.assertRaises(voice.VoiceUnavailable):
            voice.speak("coordinator", "A test.")
        self.launch.assert_not_called()

    def test_long_lines_and_formulas_keep_scope_and_word_order(self):
        exact = ("zkSYS " * 140)[:785] + "For tests only."
        self.assertEqual(len(exact), 800)
        self.assertEqual(voice._plain(exact), exact)
        self.assertEqual(voice._plain("Use 2² if a<b and c>d. ［［rate 700］］"),
                         "Use 2² if a less than b and c greater than d.")
        for text in (exact, "a" * 720 + " bbb.", "First full sentence. " * 53):
            parts = list(voice._parts(text))
            self.assertTrue(all(0 < len(p) <= 220 for p in parts))
            self.assertEqual("".join(parts).replace(" ", ""), text.replace(" ", ""))
        with self.assertRaises(ValueError):
            list(voice._parts("x" * 2401))

    def test_single_reply_memory_is_bound_to_exact_member_text_and_model_folder(self):
        first = voice.speak("coordinator", "Test")
        self.assertIs(voice.speak("coordinator", "Test"), first)
        voice.speak("coordinator", "Test ")
        voice.speak("engineering", "Test ")
        voice.speak("coordinator", "Test")
        old = voice._worker
        self.assertEqual(len(old.stdin.getvalue().splitlines()), 4)
        self.launch.assert_called_once()
        with patch.dict(os.environ, STUDIO_VOICE_DIR="another-fixture"):
            voice.speak("coordinator", "Test")
        self.assertTrue(old.stdin.closed)
        self.assertEqual(self.launch.call_count, 2)
        self.assertIsNot(voice._worker, old)

    def test_empty_corrupt_oversized_and_silent_outputs_are_discarded(self):
        for reply in (b"", b"bad", b"\xff" * 4, REPLY[:-1], b"\x00\x00\x00\x02\x00\x00"):
            worker = fake_worker()
            worker.stdout = BytesIO(reply)
            with self.subTest(reply=reply[:4]), patch.object(voice, "_start", return_value=worker), \
                    self.assertRaises(voice.VoiceUnavailable):
                voice.speak("community", "Sample")
            self.assertTrue(worker.stdin.closed and worker.stdout.closed)
            self.assertIsNone(voice._last)
        self.assertTrue(voice.speak("community", "Retry").startswith(b"RIFF"))

    def test_unavailable_without_fallback_and_idle_cleanup(self):
        with patch.object(voice, "_start", side_effect=OSError("sensitive")), self.assertRaises(voice.VoiceUnavailable) as err:
            voice.speak("community", "sensitive")
        self.assertNotIn("sensitive", str(err.exception))
        self.launch.assert_not_called()
        with patch.object(voice, "_IDLE", .05):
            voice.speak("coordinator", "One line")
            timer = voice._expiry
            timer.join(timeout=2)
        self.assertFalse(timer.is_alive())
        self.assertIsNone(voice._worker)
        self.assertIsNone(voice._last)

    def test_watchdog_kills_a_stalled_read_and_releases_the_slot(self):
        killed = Event()
        worker = fake_worker()
        worker.kill.side_effect = killed.set
        worker.stdout = Mock()
        worker.stdout.read.side_effect = lambda n: b"" if killed.wait(1) else self.fail("No deadline")
        with patch.object(voice, "_start", return_value=worker), patch.object(voice, "_TIMEOUT", .04), \
                self.assertRaises(voice.VoiceUnavailable):
            voice.speak("coordinator", "One line")
        self.assertTrue(killed.is_set())
        self.assertTrue(voice.speak("coordinator", "Retry").startswith(b"RIFF"))
