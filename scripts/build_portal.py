"""Ship one set of public assets. The encoder and code pack stay private."""
from pathlib import Path
import os
import shutil
import stat
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import setup_org_models, stage_call_assets
from studio import cloud_snapshot

ASSETS = {"index.html","app.js","chat.js","chat-nav.js","chat-size.js","knowledge.js","knowledge.css","oversight.js","hosting.js","public.js","research.js","community.js","inbox.js","learning.js","media.js","groups.js","ui.js","work.js","storyboard.js","voice.js","turn.js",
          "portraits.js","portraits.css","portrait-image.js","p01.png","team.png",
          "call-media.js","call-media.css","stage.js","stage.css","presence.js",
          "engineering.js","resources.js","peers.js","peer-compute.js","worklog.js","thread-files.js",
          "style.css","participants.js","participants.css","apps.js","apps.css","apps-shell.js","apps-shell.css",
          "syscoin.svg","signin.html","signin.js","app-sandbox.html","app-view.js"}


LICENSE_ASSET = "LICENSE.txt"


def plain_file(path, *, missing_ok=False):
    """A regular, unaliased file; never follow symbolic or hard links."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return missing_ok
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def copy_asset(source, target):
    # Setup may have changed the tree after the initial preflight.
    if (source.parent.is_symlink() or target.parent.is_symlink()
            or not plain_file(source) or not plain_file(target, missing_ok=True)):
        raise SystemExit("Missing or linked portal asset at copy boundary.")
    shutil.copyfile(source, target)


def build():
    portal = ROOT / "portal"
    # The output allowlist is a source boundary, not merely a list of
    # destination names. Reject links and missing inputs before preparing a
    # private Git snapshot, models, or any public files.
    if portal.is_symlink() or not portal.is_dir():
        raise SystemExit("Missing or linked portal source directory.")
    for name in sorted(ASSETS):
        source = portal / name
        if not plain_file(source):
            raise SystemExit(f"Missing or linked portal asset: {name}")
    license_source = ROOT / "LICENSE"
    if not plain_file(license_source):
        raise SystemExit("Expected the original repository license.")
    output = ROOT / "public"
    output.mkdir(exist_ok=True)
    if output.is_symlink() or any(p.name not in ASSETS | {LICENSE_ASSET} or not plain_file(p)
                                  for p in output.iterdir()):
        raise SystemExit("Use a clean public output directory.")
    cloud_snapshot.package()
    if os.environ.get("STUDIO_REMOTE_WORKER") != "1":
        setup_org_models.main([])
    for name in sorted(ASSETS):
        copy_asset(portal / name, output / name)
    copy_asset(license_source, output / LICENSE_ASSET)
    stage_call_assets.stage(portal, output)


if __name__ == "__main__":
    build()
