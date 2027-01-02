"""Ship one set of public assets. The encoder stays private."""
from pathlib import Path
import os
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import setup_org_models, stage_call_assets
from scripts.stage_call_assets import plain_file

ASSETS = {"index.html","app.js","chat.js","chat-nav.js","chat-size.js","knowledge.js","knowledge.css","oversight.js","hosting.js","community.js","inbox.js","learning.js","document-reader.js","pdf-reader.js","pdf.mjs","pdf.worker.mjs","pdfjs-license.txt",
          "jbig2_nowasm_fallback.js","openjpeg_nowasm_fallback.js","pdfjs-decoder-licenses.txt","media.js","groups.js","ui.js","work.js","voice.js","turn.js",
          "portraits.js","portraits.css","portrait-image.js","p01.png","team.png","message-edits.js",
          "call-media.js","call-media.css","stage.js","stage.css","presence.js",
          "resources.js","peers.js","peer-compute.js","worklog.js","thread-files.js","team-board.js","team-board.css",
          "style.css","participants.js","participants.css","apps.js","apps.css","apps-shell.js","apps-shell.css",
          "syscoin.svg","signin.html","signin.js","app-sandbox.html","app-view.js"}


LICENSE_ASSET = "LICENSE.txt"


def copy_asset(source, target):
    # Setup may have changed the tree after the initial preflight.
    if (source.parent.is_symlink() or target.parent.is_symlink()
            or not plain_file(source) or not plain_file(target, missing_ok=True)):
        raise SystemExit("Missing or linked portal asset at copy boundary.")
    shutil.copyfile(source, target)


def build():
    portal = ROOT / "portal"
    # The output allowlist is a source boundary, not merely a list of
    # destination names. Reject links and missing inputs before preparing
    # models or any public files.
    if portal.is_symlink() or not portal.is_dir():
        raise SystemExit("Missing or linked portal source directory.")
    for name in sorted(ASSETS):
        source = portal / name
        if not plain_file(source):
            raise SystemExit(f"Missing or linked portal asset: {name}")
    license_source = ROOT / "LICENSE"
    if not plain_file(license_source):
        raise SystemExit("Expected the original repository license.")
    stage_call_assets.preflight(portal)
    output = ROOT / "public"
    output.mkdir(exist_ok=True)
    if output.is_symlink() or any(p.name not in ASSETS | {LICENSE_ASSET} or not plain_file(p)
                                  for p in output.iterdir()):
        raise SystemExit("Use a clean public output directory.")
    if os.environ.get("STUDIO_REMOTE_WORKER") != "1":
        setup_org_models.main([])
    for name in sorted(ASSETS):
        copy_asset(portal / name, output / name)
    copy_asset(license_source, output / LICENSE_ASSET)
    stage_call_assets.stage(portal, output)


if __name__ == "__main__":
    build()
