"""Offline transcription of one explicitly submitted, consented turn for owner review.

No recorder, audio file, network client, conversation state or automatic submission.
"""
from array import array
import base64
import binascii
from hashlib import file_digest
from importlib import metadata, util
import os
from pathlib import Path
import subprocess
import sys
import threading
import unicodedata


class TranscriptionUnavailable(RuntimeError):
    """The local recognizer could not process this turn."""


DIGESTS = {
    "small-encoder.int8.onnx": "4cbe7b22fa9026b843b60a68640c747de05bafb1a11b57edc0e66c232d9f33a9",
    "small-decoder.int8.onnx": "acad50b5c782696e91b55914cc5ab4f756f1532f76e22aa6fc615f39fb69a8ee",
    "small-tokens.txt": "b34b360dbb493e781e479794586d661700670d65564001f23024971d1f2fa126",
}
_SIZES = {"small-encoder.int8.onnx": 112442483, "small-decoder.int8.onnx": 262226114, "small-tokens.txt": 816730}
_HZ = 16000
_MIN_BYTES = _HZ  # Half a second, as in the capture controls.
_MAX_BYTES = _HZ * 2 * 30
_MAX_TEXT = 1200
_TIMEOUT = 30
_SLOT = threading.BoundedSemaphore(1)
_INVALID = "Submit up to 30 seconds of mono 16 kHz, 16-bit PCM audio."
_NO_SPEECH = "No clear speech detected. Record a shorter, clearer turn."
_UNAVAILABLE = "Local transcription is unavailable. Check the installed speech model and try again."


def location() -> Path:
    override = os.getenv("STUDIO_TRANSCRIBE_DIR")
    return Path(override).expanduser() if override else Path.home() / ".cache" / "syscoin-studio" / "whisper-small"


def _model_file(path):
    return path.name in DIGESTS and path.is_file() and path.stat().st_size == _SIZES[path.name]


def verified(path) -> bool:
    path = Path(path)
    try:
        if _model_file(path):
            with path.open("rb") as source:
                return file_digest(source, "sha256").hexdigest() == DIGESTS[path.name]
    except OSError:
        pass
    return False


def available() -> bool:
    """Cheap capability check. The worker checks all file digests again before loading."""
    try:
        directory = location()
        return bool(sys.executable and sys.platform in ("darwin", "linux")
                    and all(_model_file(directory / name) for name in DIGESTS)
                    and util.find_spec("numpy") and util.find_spec("sherpa_onnx")
                    and metadata.version("sherpa-onnx") == metadata.version("sherpa-onnx-core") == "2.0.4")
    except (ImportError, OSError, ValueError, RuntimeError):
        return False


def _samples(pcm):
    if type(pcm) is not str or not 0 < len(pcm) <= 4 * (_MAX_BYTES // 3) or len(pcm) % 4:
        raise ValueError(_INVALID)
    try:
        raw = base64.b64decode(pcm, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError(_INVALID) from None
    if (not raw or len(raw) > _MAX_BYTES or len(raw) % 2 or base64.b64encode(raw).decode("ascii") != pcm
            or raw.startswith((b"RIFF", b"RF64", b"RIFX", b"OggS", b"fLaC", b"ID3", b"FORM", b"caff", b"\x1aE\xdf\xa3"))
            or raw[4:8] == b"ftyp"):
        raise ValueError(_INVALID)
    if len(raw) < _MIN_BYTES:
        raise ValueError(_NO_SPEECH)
    # Raw PCM has no format marker. Reject obvious non-speech before starting the
    # recognizer, which can otherwise invent words from silence or stationary noise.
    samples = array("h", raw)
    if sys.byteorder != "little":
        samples.byteswap()
    width = _HZ // 50
    loud = 0
    energies, changes = [], []
    for start in range(0, len(samples) - width + 1, width):
        chunk = samples[start:start + width]
        energy = sum(x * x for x in chunk) - sum(chunk)**2 / width
        if energy < 90**2 * width:
            continue
        loud += 1
        # Adjacent samples in speech are correlated. Skip saturated frames and broadband noise.
        change = sum((a - b)**2 for a, b in zip(chunk, chunk[1:])) / energy
        if energy > 24000**2 * width or change > 1.2:
            continue
        energies.append(energy)
        changes.append(change)
    if len(energies) < 5 or len(energies) * 4 < loud:
        raise ValueError(_NO_SPEECH)
    # Steady tones and filtered noise can produce plausible Whisper text.
    # Require both volume and spectral variation, discounting outlier windows.
    trim = len(energies) // 10
    for values, ratio in ((energies, 3), (changes, 1.5)):
        values.sort()
        if values[-1 - trim] < values[trim] * ratio:
            raise ValueError(_NO_SPEECH)
    return raw


def _recognize(raw):
    directory = location()
    if not available() or not all(verified(directory / name) for name in DIGESTS):
        raise TranscriptionUnavailable(_UNAVAILABLE)
    import numpy as np
    import sherpa_onnx

    recognizer = sherpa_onnx.OfflineRecognizer.from_whisper(
        encoder=str(directory / "small-encoder.int8.onnx"),
        decoder=str(directory / "small-decoder.int8.onnx"),
        tokens=str(directory / "small-tokens.txt"),
        language="", task="transcribe", provider="cpu", num_threads=2, debug=False)
    stream = recognizer.create_stream()
    stream.accept_waveform(_HZ, np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0)
    recognizer.decode_stream(stream)
    return stream.result.text


def _worker():
    import resource
    import signal

    # No file output or core dumps. Darwin's RLIMIT_AS is an alias for RSS.
    limits = [(resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_CORE, 0), (resource.RLIMIT_CPU, 45)]
    if sys.platform == "linux":
        limits.append((resource.RLIMIT_AS, 3 * 1024**3))
    for kind, cap in limits:
        hard = resource.getrlimit(kind)[1]
        value = cap if hard == resource.RLIM_INFINITY else min(cap, hard)
        resource.setrlimit(kind, (value, value))
    signal.alarm(_TIMEOUT)
    # Only the bounded transcript can reach the parent, even if a native library prints.
    with os.fdopen(os.dup(1), "wb") as reply:
        os.dup2(2, 1)
        raw = sys.stdin.buffer.read(_MAX_BYTES + 1)
        if not _MIN_BYTES <= len(raw) <= _MAX_BYTES or len(raw) % 2:
            return 1
        text = _recognize(raw)
        if not isinstance(text, str):
            return 1
        text = " ".join(text.split())
        if len(text) > _MAX_TEXT:
            return 3
        reply.write(b"T" + text.encode("utf-8"))
    return 0


def _review(reply):
    if reply.returncode == 3:
        raise ValueError("Transcript too long. Record a shorter turn.")
    data = reply.stdout
    if reply.returncode or not isinstance(data, bytes) or len(data) > 4 * _MAX_TEXT + 1 or not data.startswith(b"T"):
        raise TranscriptionUnavailable(_UNAVAILABLE)
    try:
        text = data[1:].decode("utf-8").strip()
    except UnicodeError:
        raise TranscriptionUnavailable(_UNAVAILABLE) from None
    if len(text) > _MAX_TEXT or any(unicodedata.category(c).startswith("C") for c in text):
        raise TranscriptionUnavailable(_UNAVAILABLE)
    if (not any(c.isalnum() for c in text) or "<|" in text
            or (text[0], text[-1]) in {("[", "]"), ("(", ")"), ("♪", "♪")}):
        raise ValueError(_NO_SPEECH)
    return text


def transcribe(pcm: str) -> str:
    """Process one canonical base64 turn, mono signed int16 LE at 16 kHz, in memory."""
    if not _SLOT.acquire(blocking=False):
        raise TranscriptionUnavailable("Another turn is being transcribed. Try again shortly.")
    try:
        raw = _samples(pcm)
        if not available():
            raise TranscriptionUnavailable(_UNAVAILABLE)
        try:
            env = {"STUDIO_TRANSCRIBE_DIR": str(location().resolve()), "HOME": "/dev/null",
                   "PATH": "/usr/bin:/bin", "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1",
                   "VECLIB_MAXIMUM_THREADS": "1", "MKL_NUM_THREADS": "1"}
            reply = subprocess.run(
                [sys.executable, "-I", "-B", os.path.abspath(__file__)], input=raw, cwd="/", env=env,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, close_fds=True, timeout=_TIMEOUT)
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError):
            raise TranscriptionUnavailable(_UNAVAILABLE) from None
        return _review(reply)
    finally:
        _SLOT.release()


if __name__ == "__main__" and sys.flags.isolated and sys.flags.dont_write_bytecode:
    try:
        code = _worker()
    except Exception:
        code = 1
    raise SystemExit(code)
