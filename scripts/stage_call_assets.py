"""Copy explicitly reviewed public WebM assets into a clean portal or Meet build."""
from pathlib import Path
import stat
from tempfile import TemporaryDirectory

from studio import call_assets


def plain_file(path, *, missing_ok=False):
    """A regular, unaliased file; never follow symbolic or hard links."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return missing_ok
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def selected_names():
    try:
        clips = call_assets.clips(strict=True)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    return [f"clips/{key}.webm" for key in clips]


def checked_source(portal, name):
    source = portal / name
    if portal.is_symlink() or source.parent.is_symlink() or not plain_file(source):
        raise SystemExit(f"Missing or linked call asset: {name}")
    return source


def preflight(portal):
    """Check selected public source paths before any portal preparation."""
    for name in selected_names():
        checked_source(portal, name)


def stage(portal, output):
    files = selected_names()
    if not files:
        return

    # Stage only complete selections. Operators must separately review the
    # contents, rights, duration and absence of sound before building.
    remaining = 64 * 1024 * 1024
    with TemporaryDirectory(dir=output) as tmp:
        for name in files:
            source = checked_source(portal, name)
            limit = min(8 * 1024 * 1024, remaining)
            with source.open("rb") as stream:
                data = stream.read(limit + 1)
            if len(data) > limit:
                raise SystemExit(f"Call asset oversized (8 MiB per file, 64 MiB total): {name}")
            header = data[:4096]
            if (not header.startswith(b"\x1aE\xdf\xa3") or b"webm" not in header
                    or b"\x18\x53\x80\x67" not in header):
                raise SystemExit(f"Expected a WebM call asset: {name}")
            remaining -= len(data)
            dest = Path(tmp) / name
            dest.parent.mkdir(exist_ok=True)
            dest.parent.chmod(0o755)
            dest.write_bytes(data)
            dest.chmod(0o644)
        for folder in list(Path(tmp).iterdir()):
            folder.rename(output / folder.name)
