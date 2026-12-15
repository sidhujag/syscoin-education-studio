"""Synthetic turns only. The optional local engine is never required here."""
import base64
from hashlib import sha256
import math
import os
from pathlib import Path
import random
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

from studio import org_transcribe as speech


def encode(raw):
    return base64.b64encode(raw).decode("ascii")


def tone(amplitude, pitch=lambda n: 200):
    return struct.pack("<8000h", *(int(amplitude(n) * math.sin(n * math.pi * pitch(n) / 8000))
                                  for n in range(8000)))


TURN = tone(lambda n: 600 + n / 2, lambda n: 200 if n < 4000 else 600)
PCM = encode(TURN)


def response(data=b"TDraft for review.", code=0):
    return subprocess.CompletedProcess([], code, data)


class LocalTranscription(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Offline only")))
        self.enterContext(patch.dict(os.environ, STUDIO_TRANSCRIBE_DIR="synthetic-model"))
        self.run = self.enterContext(patch.object(subprocess, "run", return_value=response()))

    def test_lightweight_capability_and_exact_files_verified_at_use(self):
        self.assertEqual(speech.location(), Path("synthetic-model"))
        with patch.dict(os.environ, STUDIO_TRANSCRIBE_DIR=""):
            self.assertEqual(speech.location(), Path.home() / ".cache" / "syscoin-studio" / "whisper-small")
        self.assertEqual(set(speech.DIGESTS),
                         {"small-encoder.int8.onnx", "small-decoder.int8.onnx", "small-tokens.txt"})
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, STUDIO_TRANSCRIBE_DIR=str(root)))
        files = {name: sha256(name.encode()).hexdigest() for name in speech.DIGESTS}
        self.enterContext(patch.object(speech, "DIGESTS", files))
        self.enterContext(patch.object(speech, "_SIZES", {name: len(name) for name in files}))
        spec = self.enterContext(patch.object(speech.util, "find_spec", return_value=True))
        version = self.enterContext(patch.object(speech.metadata, "version", return_value="2.0.4"))
        self.assertFalse(speech.available())
        self.assertFalse(speech.verified(root/"other"))
        for name in files:
            path = root / name
            self.assertFalse(speech.verified(path))
            path.write_bytes(name.encode())
            self.assertTrue(speech.verified(path))
        self.assertTrue(speech.available())
        spec.return_value = None
        self.assertFalse(speech.available())
        spec.return_value = True
        version.return_value = "2.0.3"
        self.assertFalse(speech.available())
        version.side_effect = speech.metadata.PackageNotFoundError
        self.assertFalse(speech.available())
        version.side_effect = None
        version.return_value = "2.0.4"
        path.write_bytes(b"!" * len(name))
        self.assertTrue(speech.available())  # Size and dependencies only.
        self.assertFalse(speech.verified(path))
        with self.assertRaises(speech.TranscriptionUnavailable):
            speech._recognize(TURN)
        path.write_bytes(b"")
        self.assertFalse(speech.available())
        with self.assertRaises(speech.TranscriptionUnavailable):
            speech.transcribe(PCM)
        self.run.assert_not_called()

    def test_verified_multilingual_cpu_recognizer_for_one_stream(self):
        engine, numpy = Mock(), MagicMock()
        create = engine.OfflineRecognizer.from_whisper
        rec = create.return_value
        stream = rec.create_stream.return_value
        stream.result.text = "¿Qué sigue?"
        with patch.dict(sys.modules, {"numpy": numpy, "sherpa_onnx": engine}), \
                patch.object(speech, "available", return_value=True), \
                patch.object(speech, "verified", return_value=True) as verified:
            self.assertEqual(speech._recognize(TURN), "¿Qué sigue?")
        self.assertEqual([call.args[0].name for call in verified.call_args_list], list(speech.DIGESTS))
        create.assert_called_once_with(
            encoder="synthetic-model/small-encoder.int8.onnx", decoder="synthetic-model/small-decoder.int8.onnx",
            tokens="synthetic-model/small-tokens.txt", language="", task="transcribe",
            provider="cpu", num_threads=2, debug=False)
        numpy.frombuffer.assert_called_once_with(TURN, dtype="<i2")
        self.assertEqual(stream.accept_waveform.call_args.args[0], 16000)
        rec.decode_stream.assert_called_once_with(stream)

    def test_noncanonical_oversize_and_container_input_do_not_start_worker(self):
        # Change only the unused pad bits. A permissive decoder gives the same bytes.
        alias = PCM[:-3] + chr(ord(PCM[-3]) + 1) + "=="
        self.assertEqual(base64.b64decode(alias), TURN)
        values = [None, "", [], 3, PCM.encode(), "abcd", "x", "éééé", "!!!!", PCM + "\n",
                  alias, PCM + "====", encode(TURN + b"X"), encode(TURN * 60 + b"\0\0")]
        values.extend(encode(prefix + TURN) for prefix in (b"RIFF", b"OggS", b"fLaC", b"\0\0\0\x10ftyp"))
        for i, value in enumerate(values):
            with self.subTest(case=i), self.assertRaisesRegex(ValueError, "16 kHz"):
                speech.transcribe(value)
        self.run.assert_not_called()

    def test_quiet_dc_impulse_and_noise_do_not_start_worker(self):
        rng = random.Random(42)
        noise = [rng.randrange(-4000, 4000) for _ in range(16020)]
        filtered = struct.pack("<16000h", *(sum(noise[n:n+20]) // 20 for n in range(16000)))
        for i, raw in enumerate([bytes(32000), b"\xff\x7f" * 16000, bytes(32000) + b"\xff\x7f",
                                 tone(lambda n: 60), tone(lambda n: 1000), tone(lambda n: 600 + n / 2),
                                 filtered, TURN[:-2], rng.randbytes(32000)]):
            with self.subTest(case=i), self.assertRaisesRegex(ValueError, "No clear speech"):
                speech.transcribe(encode(raw))
        self.run.assert_not_called()

    @patch.object(speech, "available", return_value=True)
    def test_boundary_turn_uses_private_pipe_with_deadline(self, _available):
        raw = TURN * 60
        self.assertEqual(len(raw), 30 * 16000 * 2)
        text = "何を確認しますか。" * 120
        self.assertGreater(len(text), 800)
        self.run.return_value = response(b"T" + text.encode())
        with patch.dict(os.environ, STUDIO_FIXTURE_SECRET="private"):
            self.assertEqual(speech.transcribe(encode(raw)), text)
        args, kwargs = self.run.call_args
        self.assertEqual(args[0], [sys.executable, "-I", "-B", str(Path(speech.__file__).absolute())])
        self.assertEqual(kwargs["input"], raw)
        self.assertEqual(kwargs["env"]["HOME"], "/dev/null")
        self.assertNotIn("STUDIO_FIXTURE_SECRET", kwargs["env"])
        self.assertTrue(kwargs["close_fds"])
        self.assertFalse(kwargs.get("shell"))
        self.assertEqual(kwargs["cwd"], "/")
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        self.assertEqual(kwargs["stdout"], subprocess.PIPE)
        self.assertTrue(0 < kwargs["timeout"] <= 30)

    @patch.object(speech, "available", return_value=True)
    def test_busy_timeout_launch_error_and_recovery(self, _available):
        def busy(*args, **kwargs):
            with self.assertRaisesRegex(speech.TranscriptionUnavailable, "Another turn"):
                speech.transcribe(PCM)
            return response()
        self.run.side_effect = busy
        self.assertEqual(speech.transcribe(PCM), "Draft for review.")
        self.run.assert_called_once()
        for error in (OSError("private"), subprocess.TimeoutExpired(["private"], 30)):
            self.run.side_effect = error
            with self.assertRaises(speech.TranscriptionUnavailable) as caught:
                speech.transcribe(PCM)
            self.assertNotIn("private", str(caught.exception))
        self.run.side_effect = None
        self.assertEqual(speech.transcribe(PCM), "Draft for review.")

    @patch.object(speech, "available", return_value=True)
    def test_worker_errors_do_not_return_partial_or_unreviewable_text(self, _available):
        for reply in (response(b"Tprivate", 1), response(b"Tprivate", -9), response(None),
                      response(b"private"), response(b"T\xff"), response(b"Tprivate\x00"),
                      response(b"T" + b"a" * 1201), response(b"T" + b"a" * 5000)):
            self.run.return_value = reply
            with self.assertRaises(speech.TranscriptionUnavailable) as caught:
                speech.transcribe(PCM)
            self.assertNotIn("private", str(caught.exception))
        for data in (b"T", b"T  ", b"T...", b"T[music]", b"T(eerie music)", b"T<|nospeech|>"):
            self.run.return_value = response(data)
            with self.assertRaisesRegex(ValueError, "No clear speech"):
                speech.transcribe(PCM)
        self.run.return_value = response(b"", 3)
        with self.assertRaisesRegex(ValueError, "too long"):
            speech.transcribe(PCM)
