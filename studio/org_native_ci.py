"""Optional owner-pinned native checks. Only the local Docker client runs commands.

No host bind mounts. Each revision gets a new read-only container with writable
memory-backed work and temp directories. Source and checksums arrive on stdin.
"""
from contextlib import contextmanager
from fnmatch import fnmatchcase
from hashlib import sha256
import os
from pathlib import Path
import re
import selectors
import subprocess
import tarfile
from tempfile import TemporaryDirectory, TemporaryFile
import time

from . import org_engineering as eng, org_patch
from .org_coder import _private
from .org_engineering import Refused


_FIELDS = {"image", "test_pattern", "guidance", "build", "targeted", "full",
           "expected_failure", "failure_marker"}
_ID = re.compile(r"[0-9a-f]{64}")
_SHELLS = {"sh", "bash", "ksh", "dash", "csh", "zsh", "fish", "env", "sudo", "docker", "podman"}
_WALL = 480
_COMMAND = 120
_OUTPUT = 1024 * 1024
_USER = "65534:65534"
_SOCKET = "unix:///var/run/docker.sock"


def _commands(value):
    if isinstance(value, list) and value and isinstance(value[0], str):
        value = [value]
    if not isinstance(value, list) or not 1 <= len(value) <= 8:
        raise Refused("Choose one to eight native commands for each stage.")
    result = []
    for args in value:
        if (not isinstance(args, list) or not 1 <= len(args) <= 64
                or any(not isinstance(x, str) or not 0 < len(x) <= 512 or not x.isprintable()
                       or _private(x) or re.search(r"[;&|<>$`\\]", x) for x in args)
                or not re.fullmatch(r"[./a-zA-Z0-9_+][./a-zA-Z0-9_+-]*", args[0])
                or Path(args[0]).name in _SHELLS or ".." in Path(args[0]).parts):
            raise Refused("Use plain native argument arrays without shells or substitutions.")
        result.append(args.copy())
    return result


def validate(plan: dict) -> dict:
    """Validate owner input independently at registration and at execution."""
    if (not isinstance(plan, dict) or plan.keys() != _FIELDS
            or not isinstance(plan["image"], str) or not re.fullmatch("sha256:[0-9a-f]{64}", plan["image"])
            or type(plan["expected_failure"]) is not int or not 1 <= plan["expected_failure"] <= 124):
        raise Refused("Use a complete native plan, immutable local image ID and failure exit 1–124.")
    for key, size in (("test_pattern", 400), ("guidance", 4000), ("failure_marker", 256)):
        value = plan[key]
        if (not isinstance(value, str) or not value.strip() or len(value) > size or _private(value)
                or (key != "guidance" and not value.isprintable())):
            raise Refused("Use brief, non-sensitive test guidance, pattern and literal failure text.")
    pattern = plan["test_pattern"]
    if (any(not p or p.startswith(".") for p in pattern.split("/"))
            or "\\" in pattern or ":" in pattern):
        raise Refused("Use a relative test glob.")
    return {**plan, **{key: _commands(plan[key]) for key in ("build", "targeted", "full")}}


class _Limit(Exception):
    """A bounded test execution failed. Do not reuse this container."""


def _client():
    for path in ("/usr/local/bin/docker", "/usr/bin/docker", "/opt/homebrew/bin/docker",
                 "/Applications/Docker.app/Contents/Resources/bin/docker"):
        if Path(path).is_file() and os.access(path, os.X_OK):
            return path
    raise Refused("Native checks require an installed local Docker client.")


class _Docker:
    def __init__(self, home, guard, deadline):
        self.home = home
        self.guard = guard
        self.deadline = deadline
        self.binary = _client()

    def call(self, args, *, stdin=None, cleanup=False):
        # Use an empty client profile, never the owner's contexts, proxies,
        # credential store, environment or a remote daemon.
        now = time.monotonic()
        deadline = now + 10 if cleanup else min(self.deadline, now + _COMMAND)
        if not cleanup:
            self.guard()
            if time.monotonic() >= deadline:
                raise _Limit("timeout")
        env = {"PATH": os.defpath, "HOME": str(self.home), "DOCKER_CONFIG": str(self.home)}
        argv = [self.binary, "--host=" + _SOCKET, *args]
        if stdin is not None:
            stdin.seek(0)
        process = subprocess.Popen(argv, cwd=self.home, env=env, stdin=stdin or subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        output = bytearray()
        try:
            with selectors.DefaultSelector() as events:
                events.register(process.stdout, selectors.EVENT_READ)
                while True:
                    now = time.monotonic()
                    if now >= deadline:
                        raise _Limit("timeout")
                    if not cleanup and now >= getattr(self, "_next_guard", 0):
                        self.guard()
                        self._next_guard = now + 0.25
                    if not events.get_map():
                        try:
                            return process.wait(timeout=min(0.1, deadline - now)), bytes(output)
                        except subprocess.TimeoutExpired:
                            continue
                    if events.select(min(0.1, deadline - now)):
                        data = os.read(process.stdout.fileno(), 65536)
                        if not data:
                            events.unregister(process.stdout)
                            continue
                        output.extend(data)
                        if len(output) > _OUTPUT:
                            raise _Limit("failed")
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
            process.stdout.close()

    def require(self, args, *, stdin=None):
        code, output = self.call(args, stdin=stdin)
        if code:
            raise Refused("Local offline container setup failed. Check the pinned image and Docker limits.")
        return output

    @contextmanager
    def container(self, image, revision):
        # The client writes this ID outside the container. Never select for
        # teardown by a user-supplied name, image, prefix or container output.
        cidfile = self.home / (revision + ".id")
        try:
            self.require(["run", "--pull=never", "--detach", "--rm", "--cidfile=" + str(cidfile),
                          "--network=none", "--user=" + _USER, "--cap-drop=ALL", "--read-only",
                          "--security-opt=no-new-privileges=true", "--no-healthcheck", "--init",
                          "--pids-limit=128", "--cpus=2", "--memory=3g", "--memory-swap=3g",
                          "--ulimit=nofile=1024:1024", "--ulimit=core=0:0", "--log-driver=none",
                          "--tmpfs=/work:rw,exec,nodev,nosuid,mode=1777,size=2147483648",
                          "--tmpfs=/tmp:rw,noexec,nodev,nosuid,mode=1777,size=268435456",
                          "--env=HOME=/tmp", "--env=TMPDIR=/tmp", "--env=LC_ALL=C",
                          "--env=PATH=/usr/local/bin:/usr/bin:/bin", "--workdir=/work",
                          "--entrypoint=/bin/sleep", image, "510"])
            cid = cidfile.read_text("ascii").strip()
            if not _ID.fullmatch(cid):
                raise Refused("Docker did not return a valid local container ID.")
            yield ["exec", "--user=" + _USER, "--workdir=/work", cid]
        finally:
            if cidfile.is_file():
                cid = cidfile.read_text("ascii").strip()
                if _ID.fullmatch(cid):
                    code, _ = self.call(["rm", "--force", cid], cleanup=True)
                    if code:
                        raise Refused("Could not confirm removal of the disposable test container.")


def _upload(docker, command, source, manifest, checks):
    with TemporaryFile() as archive:
        with tarfile.open(fileobj=archive, mode="w") as tar:
            for n, (path, (digest, executable)) in enumerate(manifest.items()):
                if n % 100 == 0:
                    docker.guard()
                    if time.monotonic() >= docker.deadline:
                        raise _Limit("timeout")
                name = path.relative_to(source).as_posix()
                if not name.isprintable() or "\\" in name:
                    raise Refused("Use portable filenames in the native test checkout.")
                # Do not export owner names, IDs, Git metadata, file ACLs or mtimes.
                entry = tarfile.TarInfo(name)
                entry.size = path.stat().st_size
                entry.mode = 0o700 if executable else 0o600
                with path.open("rb") as file:
                    tar.addfile(entry, file)
                checks.write(digest.hex().encode() + b"  ./" + name.encode() + b"\n")
        docker.require(["exec", "-i", *command[1:], "/bin/tar", "-xf", "-", "--no-same-owner",
                        "--no-same-permissions"], stdin=archive)


def _step(docker, command, checks, actions, expected, marker, logs):
    for i, args in enumerate(actions):
        code, output = docker.call([*command, *args])
        logs.extend(f"Command {i + 1} exited {code}.\n".encode())
        logs.extend(output)
        final = i == len(actions) - 1
        if code != (expected if final else 0):
            return "failed", code
        if not expected and marker and marker in output:
            logs.extend(b"\nThe failure marker is still present on the candidate.\n")
            return "failed", code
        if expected and final and marker not in output:
            logs.extend(b"\nRequired regression failure marker absent.\n")
            return "failed", code
    # This also checks any generated overlay files after the build and tests.
    verified, _ = docker.call(["exec", "-i", *command[1:], "/usr/bin/sha256sum",
                               "--check", "--strict", "--status", "-"], stdin=checks)
    if verified:
        logs.extend(b"\nTracked files no longer match the pinned inputs.\n")
        return "failed", code
    return "passed", code


def _exercise(docker, plan, revision, source, manifest, commit, artifacts, evidence):
    jobs = ("reproduction",) if revision == "base" else eng._LOCAL[1:]
    marker = plan["failure_marker"].encode()
    with docker.container(plan["image"], revision) as command, TemporaryFile() as checks:
        _upload(docker, command, source, manifest, checks)
        broken = False
        for job in jobs:
            docker.guard()
            logs = bytearray()
            expected = plan["expected_failure"] if job == "reproduction" else 0
            status, code = "failed", None
            if broken:
                logs.extend(b"Blocked by a failed native step.\n")
            else:
                try:
                    if job in ("reproduction", "build"):
                        status, code = _step(docker, command, checks, plan["build"], 0, b"", logs)
                        broken = status != "passed"
                    if job != "build" and not broken:
                        actions = plan["full"] if job == "full" else plan["targeted"]
                        status, code = _step(docker, command, checks, actions, expected, marker, logs)
                except _Limit as exc:
                    status, code, broken = str(exc), None, True
                    logs.extend(b"\nNative execution exceeded a time or output limit.\n")
            eng._write(artifacts / (job + ".log"), logs)
            evidence[job] = dict(status=status, exit=code, expected=expected,
                                 commit=commit, log_sha256=sha256(logs).hexdigest())


def _overlay(src, candidate, old, new, tests, pattern):
    # Existing matched files cannot change or vanish. A partial overlay would
    # give the two builds different test inputs even under the same command.
    before = {p.relative_to(src).as_posix(): meta for p, meta in old.items()
              if fnmatchcase(p.relative_to(src).as_posix(), pattern)}
    after = {p.relative_to(candidate).as_posix(): meta for p, meta in new.items()
             if fnmatchcase(p.relative_to(candidate).as_posix(), pattern)}
    if before.items() - after.items() or after.keys() - before.keys() != set(tests):
        raise Refused("Include all newly added native tests and preserve existing checks.")
    for name in tests:
        target = src / name
        path = candidate / name
        if target.exists() or path.stat().st_size > org_patch._MAX_FILE:
            raise Refused("Use small, newly added native regression files.")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(path.read_bytes())
        old[target] = new[path]


def run(work, base, head, tests, plan, artifacts, guard):
    """Execute the exact validated plan with identical new tests on base and head."""
    deadline = time.monotonic() + _WALL
    plan = validate(plan)
    if (not isinstance(tests, list) or not 1 <= len(tests) <= 16
            or any(not isinstance(t, str) or not fnmatchcase(t, plan["test_pattern"]) for t in tests)
            or len(set(map(str.casefold, tests))) != len(tests)):
        raise Refused("List distinct new tests matching the native test glob.")
    for name in tests:
        org_patch._path(name)
    guard()
    if (not all(isinstance(s, str) and eng._SHA.fullmatch(s) for s in (base, head)) or base == head
            or eng._head(work) != head or eng._git(work, "rev-parse", "--verify", base+"^{commit}").strip() != base.encode()):
        raise Refused("Pin the base commit and exact local HEAD.")
    eng._git(work, "merge-base", "--is-ancestor", base, head)
    if artifacts.is_symlink() or artifacts.resolve().is_relative_to(work.resolve()):
        raise Refused("Choose private native logs outside the checkout.")
    artifacts.mkdir(mode=0o700, exist_ok=True)
    if artifacts.stat().st_mode & 0o077 or any((artifacts / (k + ".log")).exists() for k in eng._LOCAL):
        raise Refused("Choose a fresh private directory for native logs.")
    evidence = {}
    with TemporaryDirectory(prefix="studio-native-") as folder:
        root = Path(folder)
        home = root / "client"
        home.mkdir()
        docker = _Docker(home, guard, deadline)
        src, candidate = root / "base", root / "head"
        src.mkdir()
        candidate.mkdir()
        old = eng._checkout(work, base, src, raw_tree=True)
        guard()
        new = eng._checkout(work, head, candidate, raw_tree=True)
        _overlay(src, candidate, old, new, tests, plan["test_pattern"])
        guard()
        try:
            inspected = docker.require(["image", "inspect", '--format={{.Id}} {{json (index .Config "Volumes")}}',
                                        plan["image"]]).decode("ascii").strip()
            if inspected not in (plan["image"] + " null", plan["image"] + " {}"):
                raise Refused("Use the installed image by its exact ID without declared volumes.")
            _exercise(docker, plan, "base", src, old, base, artifacts, evidence)
            _exercise(docker, plan, "head", candidate, new, head, artifacts, evidence)
        except _Limit:
            raise Refused("Native container setup exceeded its offline limits.") from None
    guard()
    if time.monotonic() >= deadline:
        raise Refused("The native checks exceeded the overall time limit.")
    if eng._head(work) != head:
        raise Refused("The tested checkout changed during native checks.")
    return evidence
