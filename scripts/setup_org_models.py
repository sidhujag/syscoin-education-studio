"""Install the same pinned retrieval model in the web function and daemon at build time."""

import argparse
from http.client import HTTPException
import os
from pathlib import Path
import stat
import sys
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio import org_multilingual as model


_MINILM = f"https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/resolve/{model.REVISION}"
_FILES = {
    model.COMPACT_FILE: (f"{_MINILM}/onnx/{model.COMPACT_FILE}", 128 << 20),
    "tokenizer.json": (f"{_MINILM}/tokenizer.json", 16 << 20),
}


class _Redirects(HTTPRedirectHandler):
    """Keep redirects on the selected provider's HTTPS storage hosts."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        host = url.hostname or ""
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


def setup(from_dir=None):
    assets = model.ASSETS
    destination = model.location()
    _directory(destination)
    source = Path(from_dir) if from_dir is not None else None
    if source is not None and (source.is_symlink() or not source.is_dir()):
        raise ValueError("Choose a local directory containing " + " and ".join(assets) + ".")
    needed = [name for name in assets
              if not _regular(destination / name) or not model.verified(destination / name)]
    if not needed:
        return destination

    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".studio-model-") as temporary:
        files = Path(temporary) / "files"
        files.mkdir(mode=0o700)
        for name in needed:
            _stage(files / name, source, model.verified)
        # Verify every replacement before publishing any. Never remove an
        # existing directory, rewrite good files or touch unrelated entries.
        _directory(destination)
        for name in assets:
            if name not in needed and (not _regular(destination / name) or not model.verified(destination / name)):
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
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--from-dir", type=Path, help="Use pinned model files already available offline.")
    try:
        setup(parser.parse_args(argv).from_dir)
    except (OSError, HTTPException):
        parser.exit(1, "Memory model installation failed. Check the connection and build directory.\n")
    print(f"Verified MiniLM {model.REVISION[:12]}.")


if __name__ == "__main__":
    main()
