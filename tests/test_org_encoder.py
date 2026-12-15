"""Fake pipe workers only. No Swift installation or model is needed for these tests."""

import base64
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import runpy
import struct
import subprocess
import sys
from threading import Event
import time
from unittest import TestCase
from unittest.mock import patch

from studio import org_encoder as encoder


WORKER = """
import base64, json, struct, sys
def vector(text):
    if not text or text.startswith("!"):
        return None
    lang, n = ("es", 640) if text.startswith("¿") else ("en", 512)
    buf = bytearray(n*4)
    struct.pack_into("<f",buf,4*(len(text)%n),1.0)
    return {"model":f"apple-nl-sentence:{lang}:r1:d{n}", "data":base64.b64encode(buf).decode()}
for line in sys.stdin:
    req = json.loads(line)
    assert 1 <= len(req["texts"]) <= 4
    print(json.dumps({"id":req["id"], "vectors":[vector(text) for text in req["texts"]]}))
"""


def command(program):
    return [sys.executable, "-I", "-S", "-B", "-u", "-c", program]


class EncoderTests(TestCase):
    def setUp(self):
        self.encoder = encoder.Encoder()
        self.addCleanup(self.encoder.close)

    def test_lazy_import_constructor_empty_and_unsupported_never_attempt_a_spawn(self):
        with patch.object(subprocess, "Popen", side_effect=AssertionError("unexpected worker")):
            module = runpy.run_path(encoder.__file__)
            client = module["Encoder"]()
            self.assertEqual(client.encode([]), [])
            self.assertEqual(client.encode(["", "  ", "\ud800", "x" * 4097, None]), [None] * 5)
            with patch.object(sys, "platform", "linux"):
                self.assertEqual(client.encode(["Some ordinary text"]), [None])
            client.close()
            client.close()

    def test_mac_command_only_includes_swift_helper_and_explicit_absolute_cache(self):
        path = str(Path(encoder.__file__).resolve().with_name("sentence_vectors.swift"))
        self.assertTrue(Path(path).is_file())
        with patch.object(sys, "platform", "darwin"), patch.dict(os.environ, {"CLANG_MODULE_CACHE_PATH": ""}):
            self.assertEqual(encoder._command(), ["/usr/bin/swift", path])
            os.environ["CLANG_MODULE_CACHE_PATH"] = "/tmp/test compiler modules"
            self.assertEqual(encoder._command(), ["/usr/bin/swift", "-module-cache-path",
                                                    "/tmp/test compiler modules", path])

    def test_reuses_process_across_batches_and_keeps_plaintext_out_of_arguments_and_environment(self):
        private = "A statement with \"quotes\"\nand one more line. " + "🌀" * 100
        texts = [private, "¿Cómo cancelo un pedido?", "!missing", " ", "\ud800"] + ["🌐" * 4096] * 25
        with patch.dict(os.environ, {"STUDIO_TEST_PRIVATE": private}), \
                patch.object(encoder, "_command", return_value=command(WORKER)) as cmd, \
                patch.object(subprocess, "Popen", wraps=subprocess.Popen) as start:
            items = self.encoder.encode(texts)
            self.assertEqual(len(items), len(texts))
            self.assertEqual(items[2:5], [None] * 3)
            for text, item in zip(texts, items):
                if not item:
                    continue
                language, n = ("es", 640) if text.startswith("¿") else ("en", 512)
                self.assertEqual(item[0], f"apple-nl-sentence:{language}:r1:d{n}")
                self.assertEqual(len(item[1]), 4*n)
                self.assertEqual(struct.unpack_from("<f", item[1], 4*(len(text)%n))[0], 1.0)
            self.assertEqual(sum(item is not None for item in items), len(items)-3)
            self.assertEqual(self.encoder.encode([private]), [items[0]])
            cmd.assert_called_once()
            start.assert_called_once()
            self.assertNotIn(private, repr(start.call_args))
            self.assertNotIn(private, repr(vars(self.encoder)))
            self.assertEqual(start.call_args.kwargs["stderr"], subprocess.DEVNULL)
            worker = self.encoder._worker
            self.encoder.close()
            self.assertEqual(worker.returncode, 0)
            self.assertTrue(worker.stdin.closed and worker.stdout.closed)
            self.assertEqual(self.encoder.encode([private]), [None])
            start.assert_called_once()

    def test_parallel_questions_keep_results_separate(self):
        with patch.object(encoder, "_command", return_value=command(WORKER)) as cmd, \
                ThreadPoolExecutor(max_workers=4) as pool:
            outputs = list(pool.map(self.encoder.encode, [["x" * i] for i in range(1, 14)]))
        cmd.assert_called_once()
        for i, result in enumerate(outputs, 1):
            self.assertEqual(struct.unpack_from("<f", result[0][1], 4*i)[0], 1.0)

    def test_partial_call_budget_keeps_completed_items_and_does_not_retire_a_healthy_worker(self):
        with patch.object(encoder, "_command", return_value=command(WORKER)) as cmd:
            with patch.object(encoder, "_COLD", 1.0):
                items = self.encoder.encode(["normal question"] * 8)
            self.assertTrue(all(items[:4]))
            self.assertEqual(items[4:], [None] * 4)
            self.assertTrue(self.encoder.encode(["another request"])[0])
            cmd.assert_called_once()

    def test_rejects_malformed_models_dimensions_and_nonunit_vectors(self):
        model = "apple-nl-sentence:en:r1:d512"
        binary = lambda value: base64.b64encode(struct.pack("<f", value) + bytes(511*4)).decode()
        for item in (True, [], {}, {"model": model, "data": "%%%"},
                     {"model": "other", "data": binary(1)}, {"model": model, "data": "YQ=="},
                     *({"model": model, "data": binary(value)} for value in [float("nan"), float("inf"), 0, 2])):
            with self.subTest(item_type=type(item)), self.assertRaises(ValueError):
                encoder._decode(item)

    def test_bad_protocol_crash_and_oversized_frames_fail_closed_then_retry_on_new_process(self):
        for reply in ('{"id":0,"vectors":[null]}', '{"id":true,"vectors":[null]}',
                      '{"id":1,"vectors":[]}', '{"id":1,"vectors":[{}]}', 'not json',
                      '{"id":1,"vectors":[null]}\\n{}', "A" * 4096, None):
            with self.subTest(length=len(reply) if reply else 0):
                client = encoder.Encoder()
                self.addCleanup(client.close)
                script = "input(); " + (f"print({reply!r})" if reply else "exit(2)")
                with patch.object(encoder, "_MAX_REPLY", 1024), \
                        patch.object(encoder, "_command", return_value=command(script)) as cmd:
                    self.assertEqual(client.encode(["first"]), [None])
                    self.assertIsNone(client._worker)
                    self.assertEqual(client.encode(["second"]), [None])
                    cmd.assert_called_once()
                client._retry = 0
                with patch.object(encoder, "_command", return_value=command(WORKER)):
                    self.assertTrue(client.encode(["third"])[0])
                client.close()

    def test_timeout_on_either_pipe_direction_stops_and_reaps_worker(self):
        for setup in ("", "input(); "):
            with self.subTest(read=bool(setup)):
                client = encoder.Encoder()
                self.addCleanup(client.close)
                children = []
                spawn = subprocess.Popen

                def launch(*args, **kw):
                    children.append(spawn(*args, **kw))
                    return children[-1]

                with patch.object(encoder, "_COLD", 0.2), patch.object(subprocess, "Popen", side_effect=launch), \
                        patch.object(encoder, "_command", return_value=command(setup + "import time; time.sleep(20)")):
                    started = time.monotonic()
                    self.assertEqual(client.encode(["\0"*4096] * 16), [None]*16)
                    self.assertLess(time.monotonic() - started, 2)
                self.assertEqual(len(children), 1)
                self.assertIsNotNone(children[0].returncode)
                self.assertIsNone(client._worker)

    def test_close_during_blocked_read_cancels_without_waiting_for_startup_deadline(self):
        ready = Event()
        spawn = subprocess.Popen

        def launch(*args, **kw):
            child = spawn(*args, **kw)
            ready.set()
            return child

        with patch.object(subprocess, "Popen", side_effect=launch), \
                patch.object(encoder, "_command", return_value=command("import time; time.sleep(20)")), \
                ThreadPoolExecutor(max_workers=1) as pool:
            running = pool.submit(self.encoder.encode, ["A normal question"])
            self.assertTrue(ready.wait(2))
            start = time.monotonic()
            self.encoder.close()
            self.assertLess(time.monotonic() - start, 2)
            self.assertEqual(running.result(timeout=1), [None])
            self.assertIsNone(self.encoder._worker)
