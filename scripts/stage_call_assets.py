"""Copy explicitly reviewed public WebM assets into a clean portal or Meet build."""
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

PORTRAIT_KEY = r"p(?:0[1-9]|1[0-6])"


def _selected(key, pattern, limit):
    value = os.getenv(key)
    if not value:
        return []
    names = value.split(",")
    if (len(names) > limit or len(set(names)) != len(names)
            or not all(re.fullmatch(pattern, name) for name in names)):
        raise SystemExit(f"Invalid {key}. Use unique, comma-separated keys.")
    return names


def stage(portal, output):
    portraits = _selected("STUDIO_MOTION_PORTRAITS", PORTRAIT_KEY, 16)
    articulated = _selected("STUDIO_ARTICULATED_PORTRAITS", PORTRAIT_KEY, 16)
    if set(portraits).intersection(articulated):
        raise SystemExit("STUDIO_MOTION_PORTRAITS and STUDIO_ARTICULATED_PORTRAITS must not overlap.")
    clips = _selected("STUDIO_PRESENTATION_CLIPS", r"[a-z][a-z0-9-]{0,39}", 12)
    files = [f"motion/{key}-{state}.webm" for key in portraits for state in ("listening", "speaking")]
    # Four aligned performances share one 2x2 video and playback clock.
    files.extend(f"motion/{key}-articulation.webm" for key in articulated)
    files.extend(f"clips/{key}.webm" for key in clips)
    if not files:
        return

    # Stage only complete selections. Operators must separately review the
    # contents, rights, duration and absence of sound before building.
    remaining = 64 * 1024 * 1024
    with TemporaryDirectory(dir=output) as tmp:
        for name in files:
            source = portal / name
            if portal.is_symlink() or source.parent.is_symlink() or source.is_symlink() or not source.is_file():
                raise SystemExit(f"Missing or linked call asset: {name}")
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
