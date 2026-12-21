"""Assemble just the files for the optional, private Meet renderer."""
from pathlib import Path
from shutil import copyfile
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
        for folder, names in (
            (host, ("stage.html", "meet_stage.js")),
            (root / "portal", ("stage.js", "presence.js", "portrait-image.js", "p01.png", "team.png")),
        ):
            for name in names:
                source = folder / name
                if source.is_symlink() or not source.is_file():
                    raise SystemExit(f"Missing or invalid stage asset: {name}")
                copyfile(source, stage / name)
                (stage / name).chmod(0o644)
        stage_call_assets.stage(root / "portal", stage)
        # The unprivileged browser may have a different UID from the operator.
        stage.chmod(0o755)
        stage.rename(output)


if __name__ == "__main__":
    build(ROOT)
