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
        # The renderer runs as an unprivileged user.
        stage.chmod(0o755)
        stage.rename(output)


if __name__ == "__main__":
    build(ROOT)
