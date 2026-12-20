"""One network-disabled Vercel Sandbox per pinned verification phase."""
import asyncio
from base64 import b64decode
from datetime import timedelta
from functools import partial
from hashlib import sha256
import inspect
from io import BytesIO
import json
import os
from pathlib import Path
import tarfile
from uuid import uuid4

from . import org_ci
from .org_engineering import Refused

_UNAVAILABLE = "Vercel Sandbox is unavailable. Check Sandbox access and OIDC configuration."
_MAX_SOURCE = 128 * 1024**2
_MAX_UPLOAD = 32 * 1024**2
_PHASE_SECONDS = 75
STUDIO_SCOPE=tuple(f"tests/test_org_{suite}.py" for suite in
                   ("agenda","reviews","knowledge","management","personality","semantic"))


def configured():
    """Configuration hint only. The Function need not carry the daemon's SDK."""
    env = os.environ
    if env.get("STUDIO_REMOTE_WORKER") == "1":
        # A Function identity does not grant the external daemon sandbox access.
        return False
    hints = ("VERCEL_PROJECT_ID", "VERCEL_OIDC_TOKEN_FILE", "VERCEL_OIDC_TOKEN")
    return bool(env.get("VERCEL_ENV") == "production" and env.get("VERCEL_DEPLOYMENT_ID", "").strip()
                and any(env.get(key, "").strip() for key in hints))


def _sdk():
    from vercel import sandbox
    return sandbox


def _child(checks, scope):
    """Executed only inside the sandbox, before importing project modules."""
    import json
    import resource
    import sys
    from pathlib import Path

    fd, job, tests = json.loads(sys.argv[1])
    # Studio's own suites initialize the full SQLite schema and its journal.
    # Keep the smaller file limit on every other repository and the log cap
    # in the parent independent of either limit.
    file_limit = (8 if scope else 1) * 1024**2
    limits = [(resource.RLIMIT_CORE, 0), (resource.RLIMIT_CPU, 30),
              (resource.RLIMIT_FSIZE, file_limit), (resource.RLIMIT_NOFILE, 64)]
    if sys.platform == "linux":
        limits.append((resource.RLIMIT_AS, 512 * 1024**2))
    for kind, limit in limits:
        hard = resource.getrlimit(kind)[1]
        cap = limit if hard == resource.RLIM_INFINITY else min(hard, limit)
        resource.setrlimit(kind, (cap, cap))
    raise SystemExit(checks(fd, job, tests, None, Path.cwd() / "src",scope))


def _supervise():
    """Sent as a fixed Python command. Keep test logs separate from the receipt."""
    import base64
    import hashlib
    import json
    from pathlib import Path
    import subprocess
    import sys
    import tarfile
    from tempfile import TemporaryFile

    if hashlib.sha256(Path("inputs.tgz").read_bytes()).hexdigest() != sys.argv[1]:
        raise SystemExit(2)
    if any(Path(p).exists() or Path(p).is_symlink() for p in ("src","runner.py","tmp")):
        raise SystemExit(2)
    with tarfile.open("inputs.tgz", "r:gz") as archive:
        archive.extractall(filter="data")
    scratch = Path.cwd() / "tmp"
    scratch.mkdir()
    env = {"HOME": str(scratch), "TMPDIR": str(scratch), "PATH": ""}
    with TemporaryFile() as log, TemporaryFile() as receipt:
        fd = receipt.fileno()
        native = [json.loads(sys.argv[4])] if len(sys.argv)==5 else []
        args = json.dumps([fd, sys.argv[2], json.loads(sys.argv[3]), *native])
        try:
            code = subprocess.run([sys.executable, "-I", "-B", "-S", "-u", "runner.py", args],
                                  pass_fds=(fd,), env=env, stdin=subprocess.DEVNULL, stdout=log,
                                  stderr=subprocess.STDOUT, timeout=300 if native else 30).returncode
        except subprocess.TimeoutExpired:
            code = None
        receipt.seek(0)
        log.seek(0)
        print(json.dumps([code, receipt.read(35).hex(), base64.b64encode(log.read(1024**2)).decode()]))


class _Upload(BytesIO):
    """Bound even a single large file, discarding compressed bytes on preflight."""
    def __init__(self, measure):
        super().__init__()
        self.measure, self.size = measure, 0

    def write(self, data):
        self.size += len(data)
        # Let gzip close its own stream before reporting an oversized archive.
        return len(data) if self.measure or self.size > _MAX_UPLOAD else super().write(data)


def _bundle(folder, *, measure=False, studio=False, native=False):
    # Only the literal Git export and the explicit test overlay are in src.
    # Never upload the working checkout, Git config, logs or daemon environment.
    if native:
        from . import org_native
        runner=inspect.getsource(org_native).encode()
    else:
        runner = ("import os, sys, json, unittest\nfrom pathlib import Path\nfrom hashlib import sha256\n"
                  + inspect.getsource(org_ci._top) + inspect.getsource(org_ci._checks)
                  + inspect.getsource(_child) + f"\n_child(_checks,{STUDIO_SCOPE if studio else ()!r})\n").encode()
    stream = _Upload(measure)
    root = folder if measure else folder / "src"
    with tarfile.open(fileobj=stream, mode="w:gz", compresslevel=1) as archive:
        info = tarfile.TarInfo("runner.py")
        info.size = len(runner)
        archive.addfile(info, BytesIO(runner))
        size = 0
        for path in root.rglob("*"):
            relative = path.relative_to(root)
            if measure and relative.parts[0] == ".git":
                continue
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                raise Refused("Use an ordinary Git tree.")
            if path.is_file():
                if studio and relative.parts[0]=="episodes" and path.suffix in (".mp4",".m4a"):
                    continue
                size += path.stat().st_size
                if size > _MAX_SOURCE:
                    raise Refused("The tracked tree exceeds the cloud check size limit.")
                entry = tarfile.TarInfo("src/"+relative.as_posix())
                entry.size = path.stat().st_size
                entry.mode = 0o700 if path.stat().st_mode & 0o100 else 0o600
                with path.open("rb") as data:
                    archive.addfile(entry, data)
    if stream.size > _MAX_UPLOAD:
        raise Refused("The compressed source exceeds the cloud check size limit.")
    return stream.getvalue()


def preflight(work: Path, *, studio=False, native=False):
    """Measure the unmodified checkout before inference. Recheck each actual overlay in _launch."""
    _bundle(work, measure=True,studio=studio,native=native)


async def _execute(payload, job, tests, guard, native=None):
    sdk = _sdk()
    options = sdk.SandboxServiceOptions(request_timeout=timedelta(seconds=12),
                                        file_transfer_timeout=timedelta(seconds=25))
    client = sdk.SandboxClient.create(options=options)
    try:
        # A retried create must target the same unique name, never a second VM.
        name, policy = "ci-" + uuid4().hex, sdk.NetworkPolicy.deny_all()
        source = {"source":sdk.SnapshotSource(snapshot_id=native["snapshot"])} if native else {}
        guard(starting=True)
        async with client.create_sandbox(name=name, network_policy=policy,
                                         persistent=False, execution_time_limit=420 if native else 90,
                                         destroy=True, **source) as box:
            # Use an exact session. Never resume a stopped sandbox on a new VM.
            session = box.current_session
            if session is None or getattr(session.network_policy, "mode", None) != "deny-all":
                raise Refused(_UNAVAILABLE)
            guard()
            await session.fs.write_bytes("inputs.tgz", payload)
            args = ["-I", "-B", "-S", "-u", "-c", inspect.getsource(_supervise) + "\n_supervise()",
                    sha256(payload).hexdigest(), job, json.dumps(tests)]
            if native:
                args.append(json.dumps({k:v for k,v in native.items() if k!="snapshot"}))
            guard()
            result = await session.run_command("python3", args, capture_output=True, kill_after=315 if native else 45)
            if result.returncode != 0 or result.session_id != session.id:
                raise Refused(_UNAVAILABLE)
            return result.stdout
    finally:
        await client.aclose()


async def _phase(payload, job, tests, guard, native=None):
    # The SDK's output stream has no default read timeout. Poll for owner Stop
    # and reserve an independent deadline for stopping and destroying the VM.
    task = asyncio.create_task(_execute(payload, job, tests, guard, native))
    try:
        async with asyncio.timeout(390 if native else _PHASE_SECONDS):
            while not task.done():
                await asyncio.wait([task], timeout=1)
                if not task.done():
                    guard()
            result = task.result()
            guard()
            return result
    finally:
        if not task.done():
            task.cancel()
            async with asyncio.timeout(15):
                await asyncio.gather(task, return_exceptions=True)


def _launch(folder, job, tests, extra, guard, *, on_start=None, studio=False, native=None):
    stopped = None

    def live(*, starting=False):
        nonlocal stopped
        try:
            guard()
            if starting and on_start is not None:
                on_start(job)
        except Exception as exc:
            stopped = exc
            raise

    payload = _bundle(folder,studio=studio,native=native)
    try:
        raw = asyncio.run(_phase(payload, job, tests, live, native))
        if not raw or len(raw) > org_ci._MAX_LOG * 2:
            raise Refused(_UNAVAILABLE)
        code, receipt, encoded = json.loads(raw)
        marker = bytes.fromhex(receipt)
        output = b64decode(encoded, validate=True)
        if (code is not None and (type(code) is not int or not marker.startswith(b"S"))
                or len(output) > org_ci._MAX_LOG):
            raise Refused(_UNAVAILABLE)
        return org_ci._outcome(job, code, output, marker, len(output) >= org_ci._MAX_LOG)
    except Exception:
        # Never let arbitrary transport exceptions or credentials reach a case.
        if stopped is not None:
            raise stopped from None
        raise Refused(_UNAVAILABLE) from None


def run(work: Path, base, head, tests, commands, artifacts, guard, *, on_start=None,studio=False,native=None):
    """Exactly five isolated phases. No custom extra commands or local fallback."""
    if commands != [] or (native is not None and studio):
        raise Refused("Cloud checks require the five fixed phases for the registered profile.")
    if native is not None:
        from . import cloud_profiles
        cloud_profiles.parse(native)
    launch=partial(_launch,on_start=on_start,studio=studio)
    if native:
        launch=partial(launch,native=native)
    return org_ci._run(work,base,head,tests,commands,artifacts,guard,launch,native=native)
