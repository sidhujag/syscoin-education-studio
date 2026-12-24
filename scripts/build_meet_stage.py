"""Assemble just the files for the optional, private Meet renderer."""
from pathlib import Path
import os
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import stage_call_assets


def build(root):
    host = root / "ops" / "meet"
    output = host / "stage-assets"
    if output.is_symlink() or output.exists():
        raise SystemExit("Use a clean staging copy without ops/meet/stage-assets.")
    # Publish one complete set. Neither the portal bundle nor the host's
    # configuration, credentials or recordings belong in this mount.
    with TemporaryDirectory(dir=host) as tmp:
        stage = Path(tmp)
        fonts = stage / "fonts"
        fonts.mkdir(mode=0o755)
        if source := os.getenv("STUDIO_MEET_FONT_PACKAGES"):
            from scripts import stage_fonts
            stage_fonts.stage(Path(source), fonts)
        stage_call_assets.stage(root / "portal", stage)
        # Use precisely the public portraits already published in the portal.
        for name in ("p01.png", "team.png"):
            source = root / "portal" / name
            if (source.parent.is_symlink() or source.is_symlink() or not source.is_file()
                    or not 0 < source.stat().st_size <= 8 * 1024 * 1024):
                raise SystemExit(f"Missing or linked static portrait: {name}")
            data = source.read_bytes()
            if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise SystemExit(f"Expected a PNG portrait: {name}")
            target = stage / name
            target.write_bytes(data)
            target.chmod(0o644)
        # The renderer runs as an unprivileged user.
        stage.chmod(0o755)
        stage.rename(output)


if __name__ == "__main__":
    build(ROOT)
