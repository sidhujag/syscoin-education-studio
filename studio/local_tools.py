"""Discover installed, pinned local tool adapters and run their fixed entry points."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

DIR = Path(__file__).resolve().parents[1] / "adapters"


def installed(directory=DIR):
    results = {}
    for manifest in sorted(directory.glob("*.json")):
        try:
            tool = json.loads(manifest.read_text())
            name = tool["id"]
            entry = (directory / tool["entry"]).resolve()
            if not re.fullmatch(r"[a-z][a-z0-9_]{1,36}", name) or not entry.is_relative_to(directory.resolve()):
                continue
            if hashlib.sha256(entry.read_bytes()).hexdigest() != tool["sha256"] or not all(shutil.which(cmd) for cmd in tool["requires"]):
                continue
            results[name] = {**tool, "entry": str(entry)}
        except (OSError, KeyError, TypeError, ValueError):
            continue
    return results


def call(tool, topic, question, sources):
    payload = json.dumps({"topic":topic, "question":question, "sources":[s["id"] for s in sources]})
    env = {"PATH":os.environ.get("PATH",os.defpath), "LC_ALL":"C", "GIT_CONFIG_NOSYSTEM":"1",
           "GIT_CONFIG_GLOBAL":os.devnull, "GIT_TERMINAL_PROMPT":"0", "PYTHONUTF8":"1"}
    proc = subprocess.run([sys.executable, "-I", tool["entry"]], input=payload, text=True,
                          env=env, cwd=DIR, timeout=12, check=True, capture_output=True)
    if len(proc.stdout) > 24_000:
        raise ValueError("Tool result exceeded its receipt size.")
    result = json.loads(proc.stdout)
    if not isinstance(result, dict):
        raise ValueError("Tool did not return an object receipt.")
    return result
