"""Refresh the packaged Syscoin reading list from one public docs revision."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio import documents


def refresh(ref):
    folder = ROOT / "sources"
    catalog = {item["id"]: item for item in json.loads((folder / "catalog.json").read_text())}
    commit = documents.head(ref)
    pages = documents.fetch(commit, catalog)
    for key, body in pages.items():
        with tempfile.NamedTemporaryFile(dir=folder, delete=False, mode="w", encoding="utf-8") as out:
            out.write(body)
        os.replace(out.name, folder / catalog[key]["path"])
    print(f"Updated {len(pages)} pages from {documents.REPOSITORY}@{commit[:12]}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default="master")
    refresh(parser.parse_args().ref)
