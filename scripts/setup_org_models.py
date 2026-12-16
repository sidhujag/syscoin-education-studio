"""Prepare Studio's optional local search, speech or transcription model.

MiniLM uses about 480 MB from Hugging Face and requires numpy, onnxruntime and
tokenizers. The compact worker model needs about 128 MB.
Kokoro uses about 354 MB from GitHub and requires kokoro-onnx==0.4.7.
Whisper Small downloads a 640 MB GitHub archive and requires numpy and
sherpa-onnx==2.0.4. This command installs only the selected model files.
Studio needs the corresponding packages in its own Python environment.
"""

import argparse
from hashlib import file_digest
from http.client import HTTPException
import os
from pathlib import Path
import stat
import sys
import tarfile
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio import org_multilingual as model
from studio import org_transcribe, org_voice


_MINILM = f"https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/resolve/{model.REVISION}"
_KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
_ARCHIVE_ROOT = "sherpa-onnx-whisper-small"
_ARCHIVE_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{_ARCHIVE_ROOT}.tar.bz2"
_ARCHIVE_SHA256 = "486a46afbb7ba798507190ffe02fea2dd726049af212e774537efac6afb210a6"
_ARCHIVE_BYTES = 639387718
_FILES = {
    model.COMPACT_FILE: (f"{_MINILM}/onnx/{model.COMPACT_FILE}", 128 << 20),
    "model.onnx": (f"{_MINILM}/onnx/model.onnx", 512 << 20),
    "tokenizer.json": (f"{_MINILM}/tokenizer.json", 16 << 20),
    "kokoro-v1.0.onnx": (f"{_KOKORO}/kokoro-v1.0.onnx", 384 << 20),
    "voices-v1.0.bin": (f"{_KOKORO}/voices-v1.0.bin", 32 << 20),
    "small-encoder.int8.onnx": (None, 128 << 20),
    "small-decoder.int8.onnx": (None, 256 << 20),
    "small-tokens.txt": (None, 2 << 20),
}
_GITHUB = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com",
           "github-releases.githubusercontent.com"}


class _Redirects(HTTPRedirectHandler):
    """Keep redirects on the selected provider's HTTPS storage hosts."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        host = url.hostname or ""
        if urlsplit(req.full_url).hostname in _GITHUB:
            allowed = host in _GITHUB
        else:
            allowed = host == "huggingface.co" or host.endswith((".huggingface.co", ".hf.co"))
        if url.scheme != "https" or url.username is not None or url.port not in (None, 443) or not allowed:
            raise ValueError("The model download redirected to an unexpected location.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _directory(path):
    if (not path.is_absolute() or ".." in path.parts or path == Path(path.anchor)
            or path == Path.home() or path.is_symlink()):
        raise ValueError("Choose a dedicated absolute directory for the model.")
    # macOS itself aliases /tmp and /var. Reject links further down the path.
    if any(p.parent != Path(path.anchor) and p.is_symlink() for p in path.parents):
        raise ValueError("Choose a model directory without symbolic links.")
    if path.exists() and not path.is_dir():
        raise ValueError("The model destination must be a directory.")


def _regular(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"Use a regular file for {path.name}, without symbolic links.")
    return True


def _copy(stream, output, limit):
    deadline = time.monotonic() + 1800
    size = 0
    with stream, output.open("xb") as out:
        while block := stream.read(1024 * 1024):
            size += len(block)
            if size > limit or time.monotonic() > deadline:
                raise ValueError(f"Copying {output.name} exceeded the size or time limit.")
            out.write(block)
    return size


def _whisper_files(folder):
    archive = folder / "model.tar.bz2"
    size = _copy(build_opener(_Redirects()).open(_ARCHIVE_URL, timeout=45), archive, _ARCHIVE_BYTES)
    with archive.open("rb") as src:
        if size != _ARCHIVE_BYTES or file_digest(src, "sha256").hexdigest() != _ARCHIVE_SHA256:
            raise ValueError("SHA-256 verification failed for the Whisper Small archive.")

    # Ignore full-precision models and example recordings. Never use a tar path
    # as an output path, preserve archive metadata or follow a link.
    wanted = {f"{_ARCHIVE_ROOT}/{name}": name for name in org_transcribe.DIGESTS}
    source = folder / "whisper"
    source.mkdir(mode=0o700)
    seen, total = set(), 0
    try:
        with tarfile.open(archive, "r|bz2") as entries:
            for member in entries:
                parts = member.name.split("/")
                total += member.size
                if (len(seen) >= 64 or len(member.name) > 256 or len(parts) > 3 or parts[0] != _ARCHIVE_ROOT
                        or "\\" in member.name or any(p in ("", ".", "..") for p in parts)
                        or member.name in seen or member.linkname or member.issparse()
                        or member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE)
                        or not 0 <= member.size <= 600 << 20 or total > 1500 << 20):
                    raise ValueError("Unexpected entry in the Whisper Small archive.")
                seen.add(member.name)
                name = wanted.get(member.name)
                if name is None:
                    continue
                limit = _FILES[name][1]
                if not member.isreg() or not 0 < member.size <= limit:
                    raise ValueError(f"Invalid Whisper Small file for {name}.")
                if _copy(entries.extractfile(member), source / name, limit) != member.size:
                    raise ValueError(f"Incomplete Whisper Small file for {name}.")
    except (tarfile.TarError, EOFError) as error:
        raise ValueError("The Whisper Small archive could not be read.") from error
    if wanted.keys() - seen:
        raise ValueError("The Whisper Small archive is missing model files.")
    archive.unlink()
    return source


def _stage(output, source, verified):
    name = output.name
    url, limit = _FILES[name]
    if source is None:
        stream = build_opener(_Redirects()).open(url, timeout=45)
    else:
        if not _regular(source / name):
            raise ValueError(f"The offline directory is missing {name}.")
        stream = (source / name).open("rb")
    _copy(stream, output, limit)
    if not verified(output):
        raise ValueError(f"SHA-256 verification failed for {name}. Check the model revision.")


def setup(from_dir=None, *, voice=False, transcribe=False, compact=False):
    if sum((voice, transcribe, compact)) > 1:
        raise ValueError("Select one model at a time.")
    selected = org_transcribe if transcribe else org_voice if voice else model
    assets = selected.DIGESTS if voice or transcribe else model.ASSETS
    if compact:
        assets = model.COMPACT_ASSETS
    destination = selected.location()
    _directory(destination)
    source = Path(from_dir) if from_dir is not None else None
    if source is not None and (source.is_symlink() or not source.is_dir()):
        raise ValueError("Choose a local directory containing " + " and ".join(assets) + ".")
    needed = [name for name in assets
              if not _regular(destination / name) or not selected.verified(destination / name)]
    if not needed:
        return destination

    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".studio-model-") as temporary:
        if transcribe and source is None:
            source = _whisper_files(Path(temporary))
        files = Path(temporary) / "files"
        files.mkdir(mode=0o700)
        for name in needed:
            _stage(files / name, source, selected.verified)
        # Verify every replacement before publishing any. Never remove an
        # existing directory, rewrite good files or touch unrelated entries.
        _directory(destination)
        for name in assets:
            if name not in needed and (not _regular(destination / name) or not selected.verified(destination / name)):
                raise ValueError("The installed files changed during setup. Run setup again.")
        if not destination.exists():
            os.replace(files, destination)
        else:
            for name in needed:
                _regular(destination / name)
            for name in needed:
                os.replace(files / name, destination / name)
    return destination


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False,
        epilog="Use STUDIO_MEMORY_MODEL_DIR, STUDIO_VOICE_DIR or STUDIO_TRANSCRIBE_DIR to select an "
               "absolute destination outside the default ~/.cache/syscoin-studio directory.")
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--compact", action="store_true", help="Use the worker's compact MiniLM search model.")
    choice.add_argument("--voice", action="store_true", help="Set up Kokoro speech instead of MiniLM search.")
    choice.add_argument("--transcribe", action="store_true", help="Set up Whisper Small for local transcription.")
    parser.add_argument("--from-dir", type=Path, metavar="DIR",
                        help="Copy files directly from DIR offline. Use model.onnx and tokenizer.json for search, "
                             "kokoro-v1.0.onnx and voices-v1.0.bin for speech, or small-encoder.int8.onnx, "
                             "small-decoder.int8.onnx and small-tokens.txt for transcription.")
    args = parser.parse_args(argv)
    try:
        directory = setup(args.from_dir, voice=args.voice, transcribe=args.transcribe, compact=args.compact)
    except ValueError as error:
        parser.exit(1, f"Setup failed. {error}\n")
    except (OSError, HTTPException):
        # Redirect locations may include temporary access parameters.
        parser.exit(1, "Setup failed. Check the connection, paths, free space and permissions.\n")
    label = "Whisper Small" if args.transcribe else "Kokoro v1.0" if args.voice else f"MiniLM {model.REVISION[:12]}"
    print(f"Verified {label} in {directory}.")


if __name__ == "__main__":
    main()
