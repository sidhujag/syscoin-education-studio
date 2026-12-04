"""Refresh trusted upstream excerpts atomically. Restart the studio for new runs to pick them up."""
import argparse
import json
import os
from pathlib import Path
import re
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1] / "sources"
DOCS = "syscoin/sys-docs"
CORE_COMMIT = "ff8df9b44d603faf3cf78af28c633a066a8ec9a7"
CORE_TAG = "v5.1.3"


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": "syscoin-education-studio"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read(500_000).decode()


def refresh(ref):
    commit = json.loads(fetch(f"https://api.github.com/repos/{DOCS}/commits/{ref}"))["sha"]
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise RuntimeError("GitHub returned an invalid commit.")
    items = json.loads((ROOT / "catalog.json").read_text())
    prepared = {}
    for item in items:
        release_note = ""
        if item.get("github_path"):
            repo, revision, path = DOCS, commit, item["github_path"]
        elif item["id"] == "auxpow-validation":
            repo, revision, path = "syscoin/syscoin", CORE_COMMIT, "src/auxpow.cpp"
            tag_url = f"https://api.github.com/repos/{repo}/commits/{CORE_TAG}"
            if json.loads(fetch(tag_url)).get("sha") != revision:
                raise RuntimeError("The Core release tag does not resolve to the pinned source commit.")
            release_note = f"Release tag {CORE_TAG} resolves to commit {revision}. Verified against {tag_url}\n\n"
        else:
            continue
        raw = fetch(f"https://raw.githubusercontent.com/{repo}/{revision}/{path}")
        if path.endswith(".mdx"):
            raw = re.sub(r"^---.*?---\s*", "", raw, flags=re.S)
            raw = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", raw)
            raw = re.sub(r"<[^>]{1,256}>", "", raw)
        # Source pack is deliberately bounded; preserve whole lines and cite the full original.
        clipped = raw.encode()[:11_000].decode(errors="ignore").rsplit("\n", 1)[0].strip()
        pin = f"https://github.com/{repo}/blob/{revision}/{path}"
        prepared[item["path"]] = f"# {item['title']}\n\nPinned upstream source: {pin}\n\n{release_note}{clipped}\n"
    for name, body in prepared.items():
        with tempfile.NamedTemporaryFile(dir=ROOT, delete=False, mode="w") as out:
            out.write(body)
            temp = out.name
        os.replace(temp, ROOT / name)
    print(f"Updated {len(prepared)} source excerpts from {DOCS}@{commit[:12]} and released Syscoin Core.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ref", default="master")
    options = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", options.ref):
        parser.error("Use a simple branch, tag, or commit.")
    refresh(options.ref)
