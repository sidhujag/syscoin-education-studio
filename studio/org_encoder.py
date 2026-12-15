"""Optional local sentence vectors. A failed read leaves keyword search available."""

import base64
import json
import math
import os
from pathlib import Path
import re
import selectors
import signal
import struct
import subprocess
import sys
import threading
import time


# Long notes take much longer than short queries. Keep even four full notes
# within a single warm response deadline and yield between batches.
_BATCH = 4
_MAX_REPLY = 256 * 1024
_COLD, _WARM, _BACKOFF = 8.0, 2.0, 30.0
_MODEL = re.compile(r"apple-nl-sentence:(?:en|es):r[1-9][0-9]{0,5}:d([1-9][0-9]{0,3})")


def _command():
    if sys.platform != "darwin":
        raise OSError("Apple sentence embeddings are unavailable")
    args = ["/usr/bin/swift"]
    cache = os.environ.get("CLANG_MODULE_CACHE_PATH")
    if cache and os.path.isabs(cache):
        args.extend(["-module-cache-path", cache])
    return [*args, str(Path(__file__).resolve().with_name("sentence_vectors.swift"))]


def _decode(item):
    if item is None:
        return None
    if (type(item) is not dict or set(item) != {"model", "data"}
            or type(item["model"]) is not str or type(item["data"]) is not str):
        raise ValueError()
    match = _MODEL.fullmatch(item["model"])
    data = base64.b64decode(item["data"], validate=True)
    if not match or int(match[1]) > 2048 or len(data) != int(match[1]) * 4:
        raise ValueError()
    norm = sum(x * x for x, in struct.iter_unpack("<f", data))
    if not math.isclose(norm, 1.0, abs_tol=1e-5):
        raise ValueError()
    return item["model"], data


class Encoder:
    """Serialize access to one lazy worker. Never keep text between calls."""

    def __init__(self):
        self._lock = threading.Lock()
        self._worker = None
        self._closed = False
        self._retry = 0.0
        self._sequence = 0

    def _stop(self):
        worker, self._worker = self._worker, None
        if worker is None:
            return
        worker.stdin.close()
        worker.stdout.close()
        try:
            worker.wait(timeout=0.25)
        except subprocess.TimeoutExpired:
            # The Swift driver may have launched a separate interpreter.
            try:
                os.killpg(worker.pid, signal.SIGKILL)
            except OSError:
                worker.kill()
            worker.wait()

    def close(self):
        self._closed = True
        with self._lock:
            self._stop()

    def _batch(self, texts, deadline):
        if self._worker is None:
            env = {k: os.environ[k] for k in ("HOME", "TMPDIR", "LANG") if k in os.environ}
            env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
            self._worker = subprocess.Popen(
                _command(), cwd="/", env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, bufsize=0, start_new_session=True)
            os.set_blocking(self._worker.stdin.fileno(), False)
            os.set_blocking(self._worker.stdout.fileno(), False)
        else:
            deadline = min(deadline, time.monotonic() + _WARM)
        worker = self._worker
        self._sequence += 1
        message = json.dumps({"id": self._sequence, "texts": texts}, ensure_ascii=False)
        pending = memoryview(message.encode("utf-8") + b"\n")
        frame = bytearray()
        # Bound both directions. A worker can block before it even reads stdin.
        with selectors.DefaultSelector() as selector:
            selector.register(worker.stdin, selectors.EVENT_WRITE)
            selector.register(worker.stdout, selectors.EVENT_READ)
            while not frame.endswith(b"\n"):
                left = deadline - time.monotonic()
                if left <= 0 or self._closed:
                    raise TimeoutError()
                for key, _ in selector.select(min(0.1, left)):
                    if key.fileobj is worker.stdin:
                        pending = pending[os.write(key.fd, pending[:4096]):]
                        if not pending:
                            selector.unregister(worker.stdin)
                    else:
                        chunk = os.read(key.fd, 32768)
                        if not chunk or len(frame) + len(chunk) > _MAX_REPLY:
                            raise ValueError()
                        frame.extend(chunk)
        reply = json.loads(frame)
        if (pending or type(reply) is not dict or type(reply.get("id")) is not int
                or reply["id"] != self._sequence or type(reply.get("vectors")) is not list
                or len(reply["vectors"]) != len(texts)):
            raise ValueError()
        return [_decode(item) if text else None for text, item in zip(texts, reply["vectors"])]

    def encode(self, texts: list[str], *, query=False) -> list[tuple[str, bytes] | None]:
        """Preserve order and missing values. Each successful vector is unit-length float32 LE."""
        result = [None] * len(texts)
        if not texts or self._closed or not self._lock.acquire(timeout=_WARM):
            return result
        try:
            if self._closed or time.monotonic() < self._retry:
                return result
            deadline = time.monotonic() + _COLD
            for i in range(0, len(texts), _BATCH):
                if self._closed or (i and time.monotonic() + _WARM > deadline):
                    break
                batch = [text.strip() if type(text) is str and len(text) <= 4096
                         and not re.search(r"[\ud800-\udfff]", text) else ""
                         for text in texts[i:i+_BATCH]]
                if any(batch):
                    result[i:i+len(batch)] = self._batch(batch, deadline)
        except (OSError, ValueError, TypeError, RecursionError, subprocess.SubprocessError):
            self._stop()
            self._retry = time.monotonic() + _BACKOFF
        finally:
            self._lock.release()
        return result
