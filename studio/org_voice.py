"""Local Kokoro speech for recorded Studio lines. No playback or downloads."""
import atexit
from functools import lru_cache
from hashlib import file_digest, sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
from time import monotonic
from typing import NamedTuple
import unicodedata
import wave


class VoiceUnavailable(RuntimeError):
    """Local speech is not available for this playback request."""


DIGESTS = {
    "kokoro-v1.0.onnx": "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5",
    "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}


def location():
    override = os.getenv("STUDIO_VOICE_DIR")
    return Path(override).expanduser() if override else Path.home() / ".cache" / "syscoin-studio" / "voice-kokoro-v1.0"


def verified(path):
    path = Path(path)
    if path.name not in DIGESTS or not path.is_file():
        return False
    try:
        with path.open("rb") as src:
            return file_digest(src, "sha256").hexdigest() == DIGESTS[path.name]
    except OSError:
        return False


_MEMBER_VOICES = {
    "coordinator": ("af_heart", 160),
    "engineering": ("bm_george", 153),
    "engineering-tools": ("bf_emma", 157),
    "marketing": ("af_bella", 165),
    "community": ("am_michael", 155),
    "developers": ("af_kore", 163),
}
# Keep blended styles within one English pronunciation family.
_STYLES = (
    ("af_heart", "af_bella", "af_kore", "af_nova", "af_sarah", "af_aoede", "af_sky"),
    ("bf_emma", "bf_alice", "bf_isabella", "bf_lily"),
    ("am_michael", "am_fenrir", "am_echo", "am_puck", "am_onyx"),
    ("bm_george", "bm_lewis", "bm_fable", "bm_daniel"),
)
_SLOT = threading.BoundedSemaphore(1)
_HZ = 24000
_MAX_FRAMES = 180 * _HZ
_TIMEOUT = 30
_IDLE = 120
_MEET_GRACE = 30


def _style(member_id):
    if not isinstance(member_id, str) or not member_id.strip():
        raise ValueError("Choose a Studio member.")
    if member_id in _MEMBER_VOICES:
        voice, rate = _MEMBER_VOICES[member_id]
        return voice, None, 0, rate
    key = sha256(member_id.encode("utf-8")).digest()
    pool = _STYLES[key[0] % len(_STYLES)]
    first = key[1] % len(pool)
    second = (first + 1 + key[2] % (len(pool) - 1)) % len(pool)
    return pool[first], pool[second], 12 + key[3] % 18, 151 + key[4] % 19


def profile(member_id: str) -> dict:
    """Stable stock voices and a target pace, independent of names and roles."""
    first, second, _, rate = _style(member_id)
    label = " / ".join(v[3:].title() for v in (first, second) if v)
    return {"voice": label, "rate": rate}


class Spoken(NamedTuple):
    text: str
    language: str


_LANGUAGES = {"en-US": "en-us", "es-ES": "es", "es-419": "es-419"}
BILINGUAL = """
You speak fluent English and Spanish. Match the speaker's language unless translating.
When asked to interpret between English and Spanish, translate the actual words directly
into the other language. Preserve names, figures, qualifications and technical meaning.
Use natural idioms and vocabulary from the intended region. Avoid literal English phrasing.
For speech, use the object with text and language. Tag the language of your OUTPUT.
Use en-US for English, es-ES for Spain, es-419 for Latin America. Default to Latin
American Spanish (es-419). Use es-ES when asked for Spanish from Spain. Keep each reply in one
language, apart from names and technical terms. Never speak the language tag.
Use a plain string for silence or a pass."""


def spoken_schema():
    # Old plain answers remain valid, including the open floor's [pass] marker.
    return {"anyOf": [{"type": "string"}, {
        "type": "object", "additionalProperties": False, "required": ["text", "language"],
        "properties": {"text": {"type": "string"},
                       "language": {"type": "string", "enum": list(_LANGUAGES)}}}]}


def unpack(value):
    if isinstance(value, str):
        return value, None
    if (isinstance(value, dict) and set(value) == {"text", "language"} and
            isinstance(value["language"], str) and value["language"] in _LANGUAGES and
            isinstance(value["text"], str)):
        return value["text"], value["language"]
    raise ValueError("Choose a supported speech language.")


def language_for(text, language=None):
    if language is not None:
        if language not in _LANGUAGES:
            raise ValueError("Choose a supported speech language.")
        return language
    # Existing recordings and local mic checks have no model-supplied locale.
    # Don't switch just for an accent in a name, e.g. “José, can you hear me?”
    words = set(re.findall(r"[^\W\d_]+", text.casefold()))
    if words.intersection(("the", "your", "please", "will", "would", "should", "can", "we", "you", "translate")):
        return "en-US"
    if ("¿" in text or "¡" in text or words.intersection(
            ("hola", "gracias", "mañana", "días", "buenas", "sí", "claro", "español",
             "escucho", "entiendo", "podemos", "equipo", "reunión", "acuerdo", "ayudarte",
             "puedo", "puedes", "necesitamos", "subtítulos", "listo", "perfecto", "hecho"))
            or len(words.intersection(("el", "la", "lo", "las", "los", "de", "una", "que", "es",
                                       "ya", "por", "para", "en", "se", "hay", "está", "con",
                                       "hemos", "vamos", "tenemos", "bien", "cómo", "qué",
                                       "revisa", "cambia", "comprueba", "únicamente"))) >= 2):
        return "es-419"
    return "en-US"


def _plain(text, *, spanish=False):
    if not isinstance(text, str) or len(text) > 800:
        raise ValueError("Choose a recorded line of up to 800 characters.")
    # Fold just the delimiters. Normalizing the entire line would turn
    # technical notation such as 2² into a different number, 22.
    line = text.translate(str.maketrans("［］＜＞﹤﹥", "[]<><>"))
    line = "".join(" " if unicodedata.category(c).startswith("C") else c for c in line)
    line = re.sub(r"\[\[.*?\]\]", " ", line, flags=re.S)
    # A type argument like optional<CAmount> resembles a speech tag. Read
    # nested type names too, but leave paired tags for the markup filter.
    def type_arguments(match):
        args = match[1]
        if args.count("<") != args.count(">") or f"</{args}>" in line:
            return match[0]
        return match[0].replace("<", " de " if spanish else " of ").replace(">", "")

    line = re.sub(r"(?<=\w)<([A-Za-z_][\w:]*(?:(?:<|,\s*)[\w:]+|>)*)>(?!\w)", type_arguments, line)
    line = re.sub(r"</?[A-Za-z][\w:-]*(?:\s+[\w:-]+\s*=[^<>]*)?\s*/?>", " ", line)
    line = re.sub(r"->|=>|→|⇒", " flecha " if spanish else " arrow ", line)
    if spanish:
        line = line.replace("<=", " menor o igual que ").replace(">=", " mayor o igual que ")
        line = line.replace("<", " menor que ").replace(">", " mayor que ")
    else:
        line = line.replace("<=", " at most ").replace(">=", " at least ")
        line = line.replace("<", " less than ").replace(">", " greater than ")
    line = " ".join(line.replace("[", " ").replace("]", " ").split())
    if not line or len(line) > 800:
        raise ValueError("Choose a recorded line of up to 800 characters.")
    spoken = re.sub(r"(?i)\bzkSYS\b", "zeta ka sis" if spanish else "zee kay sis", line)
    if spanish:
        spoken = re.sub(r"(?i)\bAster\b", "Áster", spoken)
    spoken = re.sub(r"(?i)\bSyscoin\b", "Sis coin", spoken)
    spoken = re.sub(r"(?<!\w)\$?SYS\b", "sis", spoken)
    # Pronunciation hints must never cut off the end of an approved line.
    return spoken if len(spoken) <= 800 else line


def _load(directory, *, meet=False):
    if not all(verified(directory / name) for name in DIGESTS):
        raise VoiceUnavailable("Install the verified Kokoro model and voice pack.")
    import onnxruntime as ort
    ort.disable_telemetry_events()
    from kokoro_onnx import Kokoro

    opts = ort.SessionOptions()
    # Meet waits for the complete waveform before participants hear a reply.
    opts.intra_op_num_threads = min(8 if meet else 4, os.cpu_count() or 1)
    opts.inter_op_num_threads = 1
    opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    opts.enable_cpu_mem_arena = False
    opts.enable_mem_pattern = False
    for pool in ("intra_op", "inter_op"):
        opts.add_session_config_entry(f"session.{pool}.allow_spinning", "0")
    model, voices = (str(directory / name) for name in DIGESTS)
    session = ort.InferenceSession(model, sess_options=opts, providers=["CPUExecutionProvider"])
    return Kokoro.from_session(session, voices)


def _parts(phonemes):
    # Bound the largest intermediate tensors and stay well inside the voice
    # table's 510-token limit even on a long sentence without punctuation.
    if not phonemes or len(phonemes) > 2400:
        raise ValueError("Unsupported pronunciation length")
    while len(phonemes) > 220:
        end = max(phonemes.rfind(p, 100, 220) + 1 for p in ".!?;")
        if not end:
            end = phonemes.rfind(" ", 100, 220)
        if end < 1:
            end = 220
        yield phonemes[:end].strip()
        phonemes = phonemes[end:].lstrip()
    if phonemes:
        yield phonemes


@lru_cache(maxsize=4)
def _phonemizer(language):
    # Kokoro's tokenizer configures the bundled pronunciation library. Reuse
    # one backend per dialect instead of reloading it on every spoken turn.
    from phonemizer.backend import EspeakBackend
    return EspeakBackend(language, preserve_punctuation=True, with_stress=True)


def _pronunciation(text, language, vocab):
    raw = _phonemizer(language).phonemize([text])[0]
    if language == "en-us":
        # Kokoro assigns duration per token. Render a US vowel as one sound
        # instead of stretching eSpeak's separate glide or length marker.
        for vowel, token in (("aɪ", "I"), ("eɪ", "A"), ("aʊ", "W"), ("oʊ", "O"),
                             ("ɔɪ", "Y"), ("iː", "i"), ("uː", "u")):
            raw = raw.replace(vowel, token)
    return "".join(c for c in raw if c in vocab).strip()


def _synthesize(model, style, text, dialect=None):
    import numpy as np
    first, second, mix, rate = style
    voice = model.get_voice_style(first)
    if second:
        voice = voice * (1 - mix / 100) + model.get_voice_style(second) * (mix / 100)
    language = dialect or ("en-gb" if first.startswith("b") else "en-us")
    phonemes = _pronunciation(text, language, model.tokenizer.vocab)
    chunks = []
    total = 0
    for part in _parts(phonemes):
        samples, hz = model.create(part, voice=voice, speed=rate / 160, is_phonemes=True)
        if hz != _HZ or samples.ndim != 1 or not samples.size or not np.isfinite(samples).all():
            raise ValueError("Invalid speech samples")
        pause = _HZ // 8 if part[-1] in ".!?;" else _HZ // 25
        total += samples.size + pause
        if total > _MAX_FRAMES:
            raise ValueError("Reply is too long for playback")
        chunks.extend((samples, np.zeros(pause, dtype=np.float32)))
    samples = np.concatenate(chunks)
    peak = float(np.abs(samples).max())
    rms = float(np.sqrt(np.mean(samples ** 2)))
    if peak < .001 or rms < .0001:
        raise ValueError("Silent speech")
    # Keep turns at similar levels, with headroom for loud syllables.
    gain = min(2.0, .90 / peak, .105 / rms)
    return np.rint(samples * (32767 * gain)).astype("<i2").tobytes()


def _serve():
    """One private pipe, one line at a time. Never put speech in argv or logs."""
    model = _load(location(), meet=sys.argv[1:] == ["--meet"])
    for packet in sys.stdin.buffer:
        pcm = _synthesize(model, *json.loads(packet))
        sys.stdout.buffer.write(len(pcm).to_bytes(4, "big"))
        sys.stdout.buffer.write(pcm)
        sys.stdout.buffer.flush()
        del packet, pcm


def _start(directory, *, meet=False):
    env = {k: os.environ[k] for k in ("HOME", "LANG", "TMPDIR") if k in os.environ}
    env.update(PATH="/usr/bin:/bin:/usr/sbin:/sbin", STUDIO_VOICE_DIR=str(directory),
               OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", VECLIB_MAXIMUM_THREADS="1",
               LOG_LEVEL="CRITICAL", ORT_DISABLE_TELEMETRY="1")
    args = [sys.executable, "-I", "-B", str(Path(__file__).resolve())]
    if meet:
        args.append("--meet")
    return subprocess.Popen(args,
                            cwd="/", env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL)


def _request(worker, style, text, dialect=None):
    # The deadline covers model loading, native inference and the entire pipe
    # exchange. A stuck native runtime must not pin the server's only slot.
    watchdog = threading.Timer(_TIMEOUT, worker.kill)
    watchdog.daemon = True
    watchdog.start()
    try:
        packet = [style, text] if dialect is None else [style, text, dialect]
        worker.stdin.write(json.dumps(packet, ensure_ascii=False).encode() + b"\n")
        worker.stdin.flush()
        header = worker.stdout.read(4)
        size = int.from_bytes(header, "big")
        if len(header) != 4 or not 0 < size <= 2 * _MAX_FRAMES or size % 2:
            raise ValueError("Invalid speech length")
        pcm = worker.stdout.read(size)
        if len(pcm) != size or not any(pcm):
            raise ValueError("Incomplete speech")
    finally:
        watchdog.cancel()
    buffer = BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setparams((1, 2, _HZ, size // 2, "NONE", "not compressed"))
        audio.writeframes(pcm)
    return buffer.getvalue()


_worker = _worker_config = _expiry = _last = _meet_until = None


def _stop():
    global _worker, _worker_config, _expiry, _last, _meet_until
    worker = _worker
    if _expiry:
        _expiry.cancel()
    _worker = _worker_config = _expiry = _last = _meet_until = None
    if worker:
        try:
            worker.stdin.close()
        except OSError:
            pass
        try:
            worker.wait(timeout=.5)
        except subprocess.TimeoutExpired:
            worker.kill()
            worker.wait()
        worker.stdout.close()


def keep_meet_warm():
    """Refresh a live Meet worker on a joined heartbeat without starting one."""
    global _meet_until
    if not _SLOT.acquire(blocking=False):
        return
    try:
        if _worker is not None and _worker_config[1] and _worker.poll() is None:
            _meet_until = monotonic() + _MEET_GRACE
    finally:
        _SLOT.release()


def _schedule_expiry(delay):
    global _expiry
    _expiry = threading.Timer(delay, _expire)
    _expiry.daemon = True
    _expiry.start()


def _expire():
    global _last
    with _SLOT:
        if _expiry is not threading.current_thread():
            return
        # Only the model stays warm. Drop speech on its original deadline.
        _last = None
        remaining = _meet_until - monotonic() if _meet_until is not None else 0
        if remaining > 0 and _worker.poll() is None:
            _schedule_expiry(remaining)
        else:
            _stop()


def speak(member_id: str, text: str, *, meet: bool = False, language=None) -> bytes:
    """Render an approved line as mono WAV. Never queue a second request."""
    global _worker, _worker_config, _last
    style = _style(member_id)
    dialect = None
    if isinstance(text, str) and len(text) <= 800:
        locale = language_for(text, language)
        if locale.startswith("es-"):
            dialect = _LANGUAGES[locale]
            # Aster has a dedicated Spanish voice. Keep guests recognizable
            # while using the requested regional pronunciation for their lines.
            if member_id == "coordinator":
                style = ("ef_dora", None, 0, style[3])
    line = _plain(text, spanish=dialect is not None)
    key = (member_id, dialect, sha256(text.encode("utf-8")).digest())
    if not _SLOT.acquire(blocking=False):
        raise VoiceUnavailable("Another voice is rendering. Try again shortly.")
    try:
        directory = location().resolve()
        if _worker is None or _worker_config != (directory, meet) or _worker.poll() is not None:
            _stop()
            _worker = _start(directory, meet=meet)
            _worker_config = (directory, meet)
        if _expiry:
            _expiry.cancel()
        if not _last or _last[0] != key:
            args = (style, line, dialect) if dialect else (style, line)
            _last = (key, _request(_worker, *args))
        _schedule_expiry(_IDLE)
        return _last[1]
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        _stop()
        raise VoiceUnavailable("Could not render this line. Check the local Kokoro voice installation.") from None
    finally:
        _SLOT.release()


if __name__ == "__main__":
    _serve()
else:
    atexit.register(_stop)
