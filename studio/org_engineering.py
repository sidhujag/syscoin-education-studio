"""Owner-operated, local engineering evidence. Only summary() belongs in request handlers."""

import argparse
from contextlib import closing, contextmanager
from hashlib import file_digest, new as hash_new, sha256
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory, TemporaryFile
import time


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
_TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
_MAX_TREE = 512 * 1024 * 1024
_MAX_PATCH = 8 * 1024 * 1024
_TIMEOUT = 300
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
        return _receipt(row, _case(db, case_id))
    except (TypeError, ValueError, AttributeError, RecursionError):
        return None


@contextmanager
def _transaction(path, write=False):
    # mode=rw refuses to bootstrap a new or standalone workspace by accident.
    with closing(sqlite3.connect(path.as_uri()+("?mode=rw" if write else "?mode=ro"), uri=True)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db


def _snapshot(opts):
    with _transaction(opts.db) as db:
        case = _case(db, opts.case)
        if not case or not case["active"] or case["status"] == "answered":
            raise Refused("Choose an open case with an active lead in the integrated Studio.")
        row = _latest(db, opts.case)
        return dict(case), dict(row) if row else {}


def _save(opts, case, prior, entry, phase, evidence):
    # No lock spans Git, a build or a test. An earlier receipt cannot replace
    # a newer decision, and reassignment invalidates work already in flight.
    with _transaction(opts.db, True) as db:
        fresh = _case(db, opts.case)
        latest = _latest(db, opts.case)
        if (not fresh or dict(fresh) != case or (latest["id"] if latest else None) != prior.get("id")):
            raise Refused("Case or evidence changed. Review the latest receipt.")
        db.execute("""INSERT INTO org_engineering_receipts
            (case_id,case_revision,lead_id,at,repo_digest,base,head,patch_sha256,plan_sha256,phase,evidence)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)""", (opts.case, case["revision"], case["lead_id"], int(time.time()),
            entry["repo_digest"], entry["base"], entry["head"], entry["patch_sha256"], entry["plan_sha256"],
            phase, json.dumps(evidence, separators=(",",":"))))
        return summary(db, opts.case)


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


def _unchanged(manifest):
    # Build output may persist for the next check. A rewritten source cannot
    # serve as evidence for the pinned tree.
    for path, (digest, executable) in manifest.items():
        if not path.is_file() or path.is_symlink() or bool(path.stat().st_mode & 0o100) != executable:
            raise Refused("A check removed or replaced a tracked file.")
        with path.open("rb") as source:
            if file_digest(source, "sha256").digest() != digest:
                raise Refused("A check modified tracked source. Review the pinned build plan.")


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


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise Refused("Use a single value for each field in the owner record.")
    return result


def _plan(raw):
    plan = json.loads(raw, object_pairs_hook=_unique)
    if (not isinstance(plan, dict) or set(plan) != {"reproduce", "expected_failure", "build", "focused", "full"}
            or type(plan["expected_failure"]) is not int or not 1 <= plan["expected_failure"] <= 125):
        raise Refused("Supply all four owner commands and the expected failure exit code.")
    for name in ("reproduce", "build", "focused", "full"):
        argv = plan[name]
        if (not isinstance(argv, list) or not 1 <= len(argv) <= 64
                or not all(isinstance(arg, str) and 0 < len(arg) <= 1024 and "\0" not in arg for arg in argv)
                or argv[0] not in ("python3", "make", "cmake", "ctest")):
            raise Refused("Choose a supported local build or test command as an argument array.")
        if argv[0] == "python3":
            argv[0] = sys.executable
    return plan


def _python_entry(argv):
    if argv[0] != sys.executable:
        return None, None
    args = iter(argv[1:])
    for arg in args:
        if arg in ("-W", "-X", "--check-hash-based-pycs"):
            next(args, None)
        elif arg.startswith("-m"):
            return "module", arg[2:] or next(args, "")
        elif arg.startswith("-c"):
            return "inline", None
        elif arg == "--":
            return "script", next(args, "")
        elif not arg.startswith("-"):
            return "script", arg
    return "script", ""


def _check_script(argv, root, manifest):
    """A missing Python file exits 2, which may also be the expected failure."""
    kind, script = _python_entry(argv)
    if kind == "script" and (Path(script).is_absolute() or root / script not in manifest):
        raise Refused("The reproduction script must be tracked in both pinned commits.")


_TEST_COUNT = re.compile(rb"(?m)^Ran [1-9][0-9]* tests? in ")
_NO_TEST = re.compile(rb"(?m)^(?:Ran 0 tests? in |NO TESTS RAN|ImportError: Failed to import test module:)"
                      rb"|unittest\.loader\._FailedTest\b")


def _step(root, argv, expected, log):
    # Trusted, owner-reviewed tests only. A separate working tree and clean
    # environment protect ordinary builds from contamination, not hostile code.
    with os.fdopen(os.open(log, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600), "w+b") as stream:
        env = {"PATH":os.defpath, "HOME":str(root.parent), "TMPDIR":str(root.parent),
               "PYTHONNOUSERSITE":"1", "PYTHONDONTWRITEBYTECODE":"1"}
        process = subprocess.Popen(argv, cwd=root, env=env, stdin=subprocess.DEVNULL,
                                   stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            code = process.wait(timeout=_TIMEOUT)
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            if isinstance(exc, KeyboardInterrupt):
                raise
            code = None
        stream.seek(0)
        digest = sha256()
        # unittest counts a loader error as one test and may return the same
        # code as a failed assertion. Keep the complete log for owner review.
        kind, name = _python_entry(argv)
        ran = invalid = False
        tail = b""
        for block in iter(lambda:stream.read(65536), b""):
            digest.update(block)
            if kind:
                window = tail + block
                ran |= bool(_TEST_COUNT.search(window))
                invalid |= bool(_NO_TEST.search(window))
                tail = window[-128:]
    if (kind, name) in (("module", "unittest"), ("module", "unittest.__main__")) and not ran:
        invalid = True
    return {"status":"timeout" if code is None else "passed" if code == expected and not invalid else "failed",
            "exit":code, "log_sha256":digest.hexdigest()}


def _verify(opts, case, row):
    active, latest = _snapshot(opts)
    if active != case or latest.get("id") != row["id"]:
        raise Refused("Case or receipt changed. Review the current owner decision.")
    if _head(opts.repo) != row["head"]:
        _save(opts, case, row, row, "stale", {})
        raise Refused("Local HEAD changed. Review a fresh patch and run new checks.")


def _checks(opts, case, row):
    if (row["phase"] != "prepared" or opts.patch_sha256 != row["patch_sha256"]
            or opts.plan_sha256 != row["plan_sha256"]):
        raise Refused("Approve the exact patch and plan from a fresh preparation.")
    files = opts.artifacts
    if files.is_symlink() or files.stat().st_mode & 0o077 or files.resolve().is_relative_to(opts.repo):
        raise Refused("Use a private evidence directory outside the repository.")
    raw = _read(files/"plan.json")
    patch = _read(files/"change.patch", _MAX_PATCH)
    if (sha256(raw).hexdigest() != opts.plan_sha256 or sha256(patch).hexdigest() != opts.patch_sha256
            or patch != _diff(opts.repo, row["base"], row["head"])):
        raise Refused("The plan or reviewed patch changed.")
    plan = _plan(raw)
    start = _save(opts, case, row, row, "checking", {})
    row = dict(row, id=start["id"])
    try:
        evidence = _execute(opts, case, row, plan)
    except (Exception, KeyboardInterrupt):
        # Do not supersede a concurrent receipt or overwrite a stale-HEAD event.
        with _transaction(opts.db) as db:
            latest = _latest(db, opts.case)
            fresh = _case(db, opts.case)
        if latest and latest["id"] == row["id"] and fresh and dict(fresh) == case:
            _save(opts, case, row, row, "interrupted", {})
        raise
    return _save(opts, case, row, row, "tested", evidence)


def _execute(opts, case, row, plan):
    evidence = {}
    for revision, jobs in (("base", ("reproduction",)), ("head", ("build", "repeat", "focused", "full"))):
        with TemporaryDirectory(prefix="studio-check-") as scratch:
            root = Path(scratch)/"source"
            root.mkdir()
            manifest = _checkout(opts.repo, row[revision], root)
            _check_script(plan["reproduce"], root, manifest)
            for job in jobs:
                _verify(opts, case, row)
                command = "reproduce" if job in ("reproduction", "repeat") else job
                expected = plan["expected_failure"] if job == "reproduction" else 0
                evidence[job] = dict(_step(root, plan[command], expected, opts.artifacts/(job+".log")),
                                     commit=row[revision], expected=expected)
                _unchanged(manifest)
                if job == "build" and evidence[job]["status"] != "passed":
                    break
    _verify(opts, case, row)
    return evidence


def _current_evidence(opts, row):
    """Recheck the local release reference without storing a tag name in the case."""
    evidence = json.loads(row["evidence"])
    release = evidence.get("release", {})
    if release.get("status") != "included":
        return evidence
    try:
        tags = _git(opts.repo, "for-each-ref", "--format=%(refname:strip=2)", "refs/tags/")
        for raw in tags.splitlines():
            if sha256(raw).hexdigest() == release.get("tag_digest"):
                tag = raw.decode("ascii")
                if _TAG.fullmatch(tag):
                    tip = _git(opts.repo, "rev-parse", "--verify", "refs/tags/"+tag+"^{commit}")
                    if tip.strip().decode("ascii") == release.get("commit"):
                        return evidence
                break
    except (Refused, UnicodeError):
        pass
    # The original receipt remains inspectable. Moving a tag cannot change
    # the outcome of a local test or imply a deployment was rolled back.
    del evidence["release"]
    return evidence


def _last_observation(opts, row, kind):
    # A fresh local run starts out with unknown external facts, but must not
    # allow a delayed report to supersede a newer one on the same commit.
    with _transaction(opts.db) as db:
        return db.execute("""SELECT coalesce(max(json_extract(evidence, ?)),0)
            FROM org_engineering_receipts WHERE case_id=? AND repo_digest=? AND head=? AND phase='tested'""",
            ("$."+kind+".at", opts.case, row["repo_digest"], row["head"])).fetchone()[0]


def _record(opts, row, evidence):
    """An explicit owner's observation, never an external operation or automatic promotion."""
    if row["phase"] != "tested":
        raise Refused("Complete the local check before recording an external observation.")
    raw = _read(opts.fact)
    fact = json.loads(raw, object_pairs_hook=_unique)
    kind, status = fact["kind"], fact["status"]
    proof = _read(opts.proof, 16*1024*1024)
    if (kind not in _FACTS or status not in _FACTS[kind] or fact["head"] != row["head"]
            or not _DIGEST.fullmatch(fact["evidence_sha256"])
            or fact["evidence_sha256"] != sha256(proof).hexdigest()
            or type(fact["at"]) is not int or not 0 < fact["at"] <= int(time.time())
            or fact["at"] <= _last_observation(opts, row, kind)):
        raise Refused("Use a newer, dated observation with the exact head and proof digest.")
    fields = {"head","kind","status","at","evidence_sha256"}
    saved = {"status":status, "at":fact["at"], "evidence_sha256":fact["evidence_sha256"],
             "record_sha256":sha256(raw).hexdigest()}
    if kind == "ci":
        report = json.loads(proof, object_pairs_hook=_unique)
        expected = {"passed":("completed","success"), "failed":("completed","failure")}
        pair = report["status"], report["conclusion"]
        if (report["head_sha"] != row["head"] or
                (status == "pending" and pair not in (("queued",None), ("in_progress",None))) or
                (status != "pending" and pair != expected[status])):
            raise Refused("The CI report must match the exact local head and result.")
    if kind in ("merge", "release", "deployment"):
        fields.add("commit")
        commit = fact["commit"]
        if not _SHA.fullmatch(commit) or _git(opts.repo, "rev-parse", "--verify", commit+"^{commit}").strip().decode()!=commit:
            raise Refused("Use a full commit available locally.")
        if status in ("merged", "included", "deployed"):
            _git(opts.repo, "merge-base", "--is-ancestor", row["head"], commit)
        saved["commit"] = commit
    if kind == "release" and status == "included":
        fields.add("tag")
        tag = fact["tag"]
        if (not _TAG.fullmatch(tag)
                or _git(opts.repo, "rev-parse", "--verify", "refs/tags/"+tag+"^{commit}").strip().decode()!=commit):
            raise Refused("The local release tag must resolve to the supplied commit.")
        saved["tag_digest"] = sha256(tag.encode()).hexdigest()
    if set(fact) != fields:
        raise Refused("Check the fields for this type of observation.")
    return {**evidence, kind:saved}


def run(opts):
    """CLI boundary. No web endpoint or model tool should call this function."""
    opts.db = opts.db.resolve(strict=True)
    if opts.command in ("status", "inspect"):
        with _transaction(opts.db) as db:
            if opts.command == "status":
                return summary(db, opts.case)
            row = db.execute("SELECT * FROM org_engineering_receipts WHERE id=? AND case_id=?",
                             (opts.receipt,opts.case)).fetchone()
            if not row:
                raise Refused("Select an existing engineering receipt for this case.")
            return _receipt(row, _case(db, opts.case), detail=True,
                            latest=row["id"] == _latest(db, opts.case)["id"])
    case, row = _snapshot(opts)
    repo_digest = _repository(opts.repo)
    if opts.command == "prepare":
        patch = _diff(opts.repo, opts.base, opts.head)
        raw = _read(opts.plan)
        _plan(raw)
        if opts.artifacts.resolve().is_relative_to(opts.repo):
            raise Refused("Choose a new evidence directory outside the repository.")
        opts.artifacts.mkdir(mode=0o700)
        _write(opts.artifacts/"change.patch", patch)
        _write(opts.artifacts/"plan.json", raw)
        if _head(opts.repo) != opts.head:
            raise Refused("HEAD changed while preparing the patch.")
        entry = {"repo_digest":repo_digest, "base":opts.base, "head":opts.head,
                 "patch_sha256":sha256(patch).hexdigest(), "plan_sha256":sha256(raw).hexdigest()}
        return _save(opts, case, row, entry, "prepared", {})
    if (not row or opts.receipt != row["id"] or row["repo_digest"] != repo_digest
            or row["lead_id"] != case["lead_id"] or row["phase"] in ("stale", "interrupted")):
        raise Refused("Use the latest receipt for this case, lead and repository, or prepare again.")
    _verify(opts, case, row)
    if opts.command == "refresh":
        if row["phase"] == "checking":
            raise Refused("A check is running or was interrupted. Review it before preparing again.")
        evidence = _current_evidence(opts, row)
        _verify(opts, case, row)
        return _save(opts, case, row, row, row["phase"], evidence)
    if row["case_revision"] != case["revision"]:
        raise Refused("The case changed. Review the assignment and refresh first.")
    if opts.command == "check":
        return _checks(opts, case, row)
    if opts.command == "record":
        evidence = _record(opts, row, _current_evidence(opts, row))
        _verify(opts, case, row)
        return _save(opts, case, row, row, "tested", evidence)
    raise Refused("Choose an engineering command.")


def _parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--db", type=Path, required=True)
    cli.add_argument("--case", type=int, required=True)
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="Show the last dated observation without running Git")
    inspect = commands.add_parser("inspect", help="Read one historical evidence record and its proof digests")
    inspect.add_argument("--receipt", type=int, required=True)
    prepare = commands.add_parser("prepare", help="Approve a repository and export a patch for review")
    check = commands.add_parser("check", help="Run the owner-approved plan on temporary exports")
    refresh = commands.add_parser("refresh", help="Recheck local HEAD and the case assignment")
    record = commands.add_parser("record", help="Record a dated owner observation for this head")
    for command in (prepare, check, refresh, record):
        command.add_argument("--repo", type=Path, required=True)
    for command in (check, refresh, record):
        command.add_argument("--receipt", type=int, required=True)
    for command in (prepare, check):
        command.add_argument("--artifacts", type=Path, required=True)
    prepare.add_argument("--base", required=True)
    prepare.add_argument("--head", required=True)
    prepare.add_argument("--plan", type=Path, required=True)
    check.add_argument("--patch-sha256", required=True)
    check.add_argument("--plan-sha256", required=True)
    record.add_argument("--fact", type=Path, required=True)
    record.add_argument("--proof", type=Path, required=True)
    return cli


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        result = run(args)
    except Refused as error:
        print(str(error), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Interrupted. Check the last receipt before preparing again.", file=sys.stderr)
        return 2
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError, sqlite3.Error, tarfile.TarError):
        print("Check the local workspace, case, receipt and evidence files.", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    if args.command == "check" and any(result[k] != "passed" for k in _LOCAL):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
