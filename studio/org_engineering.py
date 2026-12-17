"""Pinned Git workspaces, tested change receipts and review decisions."""
from hashlib import new as hash_new, sha256
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
from tempfile import TemporaryFile

SCHEMA = """
CREATE TABLE IF NOT EXISTS org_engineering_receipts (
 id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES org_cases(id),
 case_revision INTEGER NOT NULL, lead_id TEXT NOT NULL, at INTEGER NOT NULL,
 repo_digest TEXT NOT NULL, base TEXT NOT NULL, head TEXT NOT NULL,
 patch_sha256 TEXT NOT NULL, plan_sha256 TEXT NOT NULL, phase TEXT NOT NULL,
 evidence TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS org_engineering_history ON org_engineering_receipts(case_id,id DESC);
"""

_SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")

_DIGEST = re.compile(r"[0-9a-f]{64}")

_MAX_TREE = 512 * 1024 * 1024

_MAX_PATCH = 8 * 1024 * 1024

_LOCAL = ("reproduction", "build", "repeat", "focused", "full")

_FACTS = {
    "ci": ("pending", "passed", "failed"),
    "draft_pr": ("draft", "open", "closed"),
    "review": ("approved", "changes_requested", "dismissed"),
    "merge": ("merged", "reverted"),
    "release": ("included", "withdrawn"),
    "deployment": ("deployed", "rolled_back"),
}


class Refused(ValueError):
    """Content-free diagnostics. Keep Git output, commands and local names private."""


def _latest(db, case_id):
    return db.execute("""SELECT * FROM org_engineering_receipts WHERE case_id=?
                         ORDER BY id DESC LIMIT 1""", (case_id,)).fetchone()


def _case(db, case_id):
    return db.execute("""SELECT c.revision,c.lead_id,c.status,m.active FROM org_cases c
                         JOIN org_members m ON m.id=c.lead_id WHERE c.id=?""", (case_id,)).fetchone()


def _receipt(row, case, *, detail=False, latest=True):
    phase = row["phase"]
    if (not case or phase not in ("prepared", "checking", "tested", "interrupted", "stale")
            or any(type(row[k]) is not int or row[k] <= 0 for k in ("id", "case_id", "case_revision", "at"))
            or not all(_SHA.fullmatch(row[k]) for k in ("base", "head"))
            or not all(_DIGEST.fullmatch(row[k]) for k in ("patch_sha256", "plan_sha256"))):
        return None
    data = {k:row[k] for k in ("id","case_id","case_revision","at","base","head","patch_sha256","plan_sha256","phase")}
    current = (latest and phase not in ("stale", "interrupted") and bool(case["active"]) and
               row["lead_id"] == case["lead_id"] and row["case_revision"] == case["revision"])
    data["current"] = current
    data["observed_at"] = {}
    data["patch_review"] = "approved" if current and phase in ("checking", "tested") else "pending"
    evidence = json.loads(row["evidence"]) if (current or detail) and phase == "tested" else {}
    if evidence.get("automated"):
        data["patch_review"] = ({"accept":"approved","revise":"changes_requested"}.get(
            evidence.get("local_review"),"pending") if current else "pending")
    verified = {}
    for kind in (*_LOCAL, *_FACTS):
        item = evidence.get(kind, {})
        status = item.get("status")
        valid = status in _FACTS.get(kind, ("passed", "failed", "timeout"))
        if valid and kind in _LOCAL:
            target = row["base" if kind == "reproduction" else "head"]
            valid = (item.get("commit") == target and _DIGEST.fullmatch(item.get("log_sha256",""))
                     and type(item.get("expected")) is int and
                     (status != "passed" or item["expected"] == item.get("exit")))
        elif valid:
            valid = (type(item.get("at")) is int and 0 < item["at"] <= row["at"]
                     and all(_DIGEST.fullmatch(item.get(k,"")) for k in ("record_sha256", "evidence_sha256")))
            if current and valid:
                data["observed_at"][kind] = item["at"]
        data[kind] = status if current and valid else "unknown"
        if detail and valid:
            # Never return arbitrary stored JSON, even in the local CLI.
            fields = {"status":status}
            for key in ("at", "exit", "expected"):
                if type(item.get(key)) is int:
                    fields[key] = item[key]
            for key in ("log_sha256", "record_sha256", "evidence_sha256", "tag_digest", "commit"):
                if key in item and (_SHA if key=="commit" else _DIGEST).fullmatch(item[key]):
                    fields[key] = item[key]
            verified[kind] = fields
    if detail:
        data["recorded_evidence"] = verified
    return data


def summary(db, case_id):
    """Small, read-only projection. Current means as of the last local check."""
    if type(case_id) is not int or not 0 < case_id < 2**63:
        return None
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_engineering_receipts'").fetchone():
        return None
    row = _latest(db, case_id)
    if not row:
        return None
    try:
        receipt=_receipt(row, _case(db, case_id))
        if receipt and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_drafts'").fetchone():
            from . import cloud_pull
            cloud_pull.annotate(db,receipt)
        return receipt
    except (TypeError, ValueError, AttributeError, RecursionError):
        return None


def _environment():
    return {"PATH":os.defpath, "LANG":"C", "LC_ALL":"C", "GIT_CONFIG_NOSYSTEM":"1",
            "GIT_CONFIG_GLOBAL":os.devnull, "GIT_ALLOW_PROTOCOL":"", "GIT_TERMINAL_PROMPT":"0",
            "GIT_NO_LAZY_FETCH":"1", "GIT_NO_REPLACE_OBJECTS":"1", "GIT_OPTIONAL_LOCKS":"0"}


def _git(repo, *args, output=None):
    try:
        result = subprocess.run(["git", "-C", str(repo), "-c", "core.hooksPath="+os.devnull,
                                 "-c", "core.fsmonitor=false", *args],
                                stdin=subprocess.DEVNULL, stdout=output or subprocess.PIPE,
                                stderr=subprocess.DEVNULL, check=True, timeout=60, env=_environment())
    except (OSError, subprocess.SubprocessError):
        raise Refused("Local Git check failed. Confirm the repository, commits and history.") from None
    return result.stdout


def _repository(repo):
    if not repo.is_absolute() or Path(os.fsdecode(_git(repo, "rev-parse", "--show-toplevel").rstrip(b"\n"))) != repo:
        raise Refused("Use the absolute root of the approved local Git checkout.")
    stat = repo.stat()
    return sha256(os.fsencode(repo)+f":{stat.st_dev}:{stat.st_ino}".encode()).hexdigest()


def _head(repo):
    return _git(repo, "rev-parse", "--verify", "HEAD^{commit}").strip().decode("ascii")


def _diff(repo, base, head):
    if not _SHA.fullmatch(base) or not _SHA.fullmatch(head) or head != _head(repo):
        raise Refused("Use a full base commit and the exact current local HEAD.")
    if _git(repo, "rev-parse", "--verify", base+"^{commit}").strip().decode() != base:
        raise Refused("Pin the base commit itself.")
    _git(repo, "merge-base", "--is-ancestor", base, head)
    with TemporaryFile() as patch:
        _git(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-color", "--binary", "--full-index",
             base, head, "--", output=patch)
        if not 0 < patch.tell() <= _MAX_PATCH:
            raise Refused("Choose a nonempty patch up to 8 MiB.")
        patch.seek(0)
        return patch.read()


def _checkout(repo, commit, root, *, raw_tree=False):
    """Extract only regular tracked files. Refuse incomplete or transformed archives."""
    tracked, manifest = {}, {}
    for record in _git(repo, "ls-tree", "-rz", commit).split(b"\0"):
        if not record:
            continue
        meta, raw = record.split(b"\t", 1)
        mode, kind, oid = meta.decode("ascii").split()
        name = raw.decode("utf-8")
        if (kind != "blob" or mode not in ("100644", "100755") or len(tracked) >= 50000
                or any(part.casefold() in ("", ".", "..", ".git") for part in name.split("/"))):
            raise Refused("Use an ordinary tracked tree without links or submodules.")
        tracked[name] = (mode, oid)
    with TemporaryFile() as archive:
        # A commit archive can substitute a version stamp via export-subst.
        # Coding and its test overlays need the literal checked-in source.
        # The manual release archive check keeps its original semantics.
        treeish = commit+"^{tree}" if raw_tree else commit
        _git(repo, "archive", "--format=tar", treeish, output=archive)
        if archive.tell() > _MAX_TREE:
            raise Refused("The Git archive exceeds the 512 MiB workspace limit.")
        archive.seek(0)
        with tarfile.open(fileobj=archive, mode="r:") as tree:
            for member in tree:
                if member.isdir():
                    continue
                if not member.isfile() or member.name not in tracked or member.size > _MAX_TREE:
                    raise Refused("The archive contains an unexpected entry.")
                mode, oid = tracked.pop(member.name)
                dest = root / member.name
                dest.parent.mkdir(parents=True, exist_ok=True)
                blob = hash_new("sha1" if len(oid)==40 else "sha256", f"blob {member.size}\0".encode())
                digest = sha256()
                with tree.extractfile(member) as src, dest.open("xb") as target:
                    for block in iter(lambda:src.read(65536), b""):
                        target.write(block)
                        blob.update(block)
                        digest.update(block)
                if blob.hexdigest() != oid:
                    raise Refused("An archived file differs from the pinned commit.")
                dest.chmod(0o700 if mode=="100755" else 0o600)
                manifest[dest] = digest.digest(), mode=="100755"
    if tracked:
        raise Refused("The archive omitted tracked files. Use a complete export.")
    return manifest


def _read(path, limit=32768):
    if not path.is_file() or path.is_symlink() or not 0 < path.stat().st_size <= limit:
        raise Refused("Check the evidence file type and size.")
    with path.open("rb") as stream:
        raw = stream.read(limit+1)
    if not 0 < len(raw) <= limit:
        raise Refused("Check the evidence file size.")
    return raw


def _write(path, body):
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as output:
        output.write(body)
