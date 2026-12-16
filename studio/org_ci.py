"""Offline Python regression checks in fresh, read-only Git snapshots.

Only this trusted file starts in the child. No project code is imported until
the OS sandbox and resource limits are in force. A missing sandbox is fatal.
"""
import ctypes
from hashlib import sha256
import json
import importlib
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
import time
from typing import Callable

if __name__ != "__main__":
    from . import org_engineering as engineering
    from .org_engineering import Refused


_SECONDS = 30
_MAX_LOG = 1024 * 1024
_MAX_RSS = 512 * 1024**2
_UNAVAILABLE = "Isolated Python checks are unavailable on this host. No unsandboxed fallback."


def _isolate(source, scratch):
    """Apply Seatbelt to the current interpreter before adding the source path."""
    import resource

    for kind, cap in ((resource.RLIMIT_CORE, 0), (resource.RLIMIT_CPU, _SECONDS),
                      (resource.RLIMIT_FSIZE, _MAX_LOG), (resource.RLIMIT_NOFILE, 64)):
        hard = resource.getrlimit(kind)[1]
        n = cap if hard == resource.RLIM_INFINITY else min(cap, hard)
        resource.setrlimit(kind, (n, n))
    # No external tools, other processes, network, home, repository or log
    # directories. Only scratch is writable. No mapping code from the tree.
    library = Path(os.__file__).resolve().parent
    def quoted(path):
        return json.dumps(str(path), ensure_ascii=False)
    profile = f"""(version 1)
        (deny default)
        (allow sysctl-read)
        (allow file-read* file-map-executable
            (subpath "/System/Library") (subpath "/usr/lib") (subpath {quoted(library)}))
        (allow file-read* (literal "/dev/null") (subpath {quoted(source)}))
        (allow file-read* file-write* (subpath {quoted(scratch)}))"""
    apply = ctypes.CDLL("/usr/lib/libsandbox.1.dylib").sandbox_init
    apply.argtypes = [ctypes.c_char_p, ctypes.c_uint64, ctypes.POINTER(ctypes.c_char_p)]
    error = ctypes.c_char_p()
    if apply(profile.encode(), 0, ctypes.byref(error)):
        raise SystemExit(2)


def _top(path):
    """Root containing a package, or the tests directory for loose modules."""
    while path != Path(".") and (path / "__init__.py").is_file():
        path = path.parent
    return path


def _worker():
    # -I -S omits the project, environment, user packages and site hooks.
    import unittest

    # Resolve trusted stdlib extensions linked to non-system libraries (e.g.
    # Homebrew SQLite) without granting the project access to those directories.
    for name in ("_sqlite3", "_ssl", "_lzma", "_bz2", "_zstd", "_decimal"):
        try:
            importlib.import_module(name)
        except ImportError:
            pass

    fd, job, paths, extra = json.loads(sys.argv[1])
    source, scratch = Path.cwd() / "src", Path.cwd() / "tmp"
    _isolate(source, scratch)
    return _checks(fd, job, paths, extra, source)


def _checks(fd, job, paths, extra, source, scope=()):
    """Shared unittest logic. Each launcher must establish its isolation first."""
    import unittest

    os.write(fd, b"S")
    os.chdir(source)
    sys.argv = ["unittest"]
    if job == "build":
        files = list(Path(".").rglob("*.py"))
        for path in files:
            compile(path.read_bytes(), str(path), "exec")
        print(f"Compiled {len(files)} Python sources in memory.")
        os.write(fd, b"B")
        return 0

    requested = {source / name for name in paths}
    seen, ids = set(), []

    class Result(unittest.TextTestResult):
        # Keep track of the new tests actually executed. Imported tests from
        # other files and failures outside test methods cannot prove the bug.
        def startTest(self, test):
            module = sys.modules.get(type(test).__module__)
            origin = getattr(module, "__file__", None)
            self.regression = origin and Path(origin) in requested
            if self.regression:
                seen.add(Path(origin))
                ids.append(test.id())
            super().startTest(test)

        def assertion(self, test, err):
            if not self.regression or not issubclass(err[0], AssertionError):
                return False
            method = getattr(test, getattr(test, "_testMethodName", ""), None)
            trace = err[2]
            while trace:
                if trace.tb_frame.f_code is getattr(method, "__code__", None):
                    return True
                trace = trace.tb_next
            return False

        def addFailure(self, test, err):
            if job == "reproduction" and not self.assertion(test, err):
                self.addError(test, err)
            else:
                super().addFailure(test, err)

        def addSubTest(self, test, subtest, err):
            if err and job == "reproduction" and not self.assertion(test, err):
                self.addError(subtest, err)
            else:
                super().addSubTest(test, subtest, err)

    sys.path.insert(0, str(source))
    runner = unittest.TextTestRunner(resultclass=Result, verbosity=2)
    if extra is not None:
        result = unittest.main(module=None, argv=["unittest", *extra], exit=False, testRunner=runner).result
    else:
        suite = unittest.TestSuite()
        if job == "full" and not scope:
            # Discover from the root and from directories not reachable by
            # recursion into packages (e.g. tests/ without __init__.py).
            roots = {Path(".")} | {_top(p.parent) for p in Path(".").rglob("test*.py")}
            for root in sorted(roots):
                suite.addTests(unittest.TestLoader().discover(str(root)))
        else:
            for path in map(Path, [*paths,*(scope if job=="full" else ())]):
                tests = unittest.TestLoader().discover(str(path.parent), path.name, str(_top(path.parent)))
                if not tests.countTestCases():
                    print("A regression file yielded no tests.")
                    return 2
                suite.addTests(tests)
        result = runner.run(suite)
    if extra is None and seen != requested:
        print("Each requested file must define a runnable unittest case.")
        return 2
    if (result.errors or result.unexpectedSuccesses
            or result.testsRun <= len(result.skipped) + len(result.expectedFailures)
            or (job != "full" and (result.skipped or result.expectedFailures))):
        return 2
    if extra is None and any(test.id() in ids for test, _ in result.skipped + result.expectedFailures):
        print("A regression test was skipped or marked as an expected failure.")
        return 2
    digest = sha256(json.dumps(sorted(ids)).encode()).digest()
    if result.failures:
        os.write(fd, b"A" + digest)
        return 1
    if not result.wasSuccessful():
        return 2
    os.write(fd, b"P" + digest)
    return 0


if __name__ == "__main__":
    raise SystemExit(_worker())


def _commands(commands):
    if not isinstance(commands, list) or len(commands) > 4:
        raise Refused("Use at most four additional isolated unittest commands.")
    extras = []
    for argv in commands:
        if (not isinstance(argv, list) or not 3 <= len(argv) <= 32
                or any(not isinstance(s, str) or not re.fullmatch(r"[-A-Za-z0-9._/*?]{1,200}", s)
                       or s.startswith(("/", "-s/", "-t/", "-s..", "-t..")) or ".." in s.split("/") for s in argv)
                or argv[0] != "python3"):
            raise Refused("Use a relative python3 -m unittest command.")
        args = argv[2:] if argv[1] == "-B" else argv[1:]
        if args[:2] != ["-m", "unittest"]:
            raise Refused("Only python3 -m unittest is supported.")
        extras.append(args[2:])
    return extras


def _memory(pid):
    # Darwin's RLIMIT_AS aliases RSS and does not enforce an address-space cap.
    # proc_taskinfo's second uint64 is the resident size in bytes.
    info = (ctypes.c_uint64 * 12)()
    size = ctypes.sizeof(info)
    if ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo(pid, 4, 0, info, size) != size:
        return None
    return info[1]


def _launch(folder, job, tests, extra, guard):
    env = {"HOME": str(folder / "tmp"), "TMPDIR": str(folder / "tmp"), "PATH": ""}
    with TemporaryFile() as log, TemporaryFile() as receipt:
        fd = receipt.fileno()
        command = [str(Path(sys.executable).resolve()), "-I", "-B", "-S", "-u",
                   str(Path(__file__).resolve()), json.dumps([fd, job, tests, extra])]
        guard()
        deadline = time.monotonic() + _SECONDS
        process = subprocess.Popen(command, cwd=folder, env=env, stdin=subprocess.DEVNULL,
                                   stdout=log, stderr=subprocess.STDOUT, pass_fds=(fd,), start_new_session=True)
        code = None
        try:
            while True:
                try:
                    code = process.wait(timeout=0.1)
                    break
                except subprocess.TimeoutExpired:
                    guard()
                    if time.monotonic() >= deadline:
                        break
                    rss = _memory(process.pid)
                    if rss is None:
                        # On Darwin task info can disappear just before waitpid
                        # can reap the child. Require an actual exit followed
                        # by the usual receipt checks. Otherwise stop here.
                        try:
                            code = process.wait(timeout=min(0.05, max(0, deadline - time.monotonic())))
                        except subprocess.TimeoutExpired:
                            raise Refused(_UNAVAILABLE) from None
                        break
                    if rss > _MAX_RSS:
                        break
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
        guard()
        receipt.seek(0)
        marker = receipt.read(35)
        if not marker.startswith(b"S") and code is not None:
            raise Refused(_UNAVAILABLE)
        log.seek(0)
        output = log.read(_MAX_LOG)
        truncated = len(output) >= _MAX_LOG
        output = output.replace(os.fsencode(folder / "src") + b"/", b"").replace(os.fsencode(folder), b"<sandbox>")
        return _outcome(job, code, output, marker, truncated)


def _outcome(job, code, output, marker, truncated):
    if truncated:
        output += b"\nOutput limit exceeded.\n"
    if code is None:
        output += b"\nTime or memory limit exceeded.\n"
    expected = b"SA" if job == "reproduction" else b"SP"
    valid = marker == b"SB" if job == "build" else len(marker) == 34 and marker.startswith(expected)
    return code, output, marker[2:] if valid and not truncated else None


def run(work: Path, base: str, head: str, tests: list[str], commands: list[list[str]],
        artifacts: Path, guard: Callable[[], None]) -> dict:
    """Run against pinned objects only. Artifacts must be private and outside work."""
    if sys.platform != "darwin":
        raise Refused(_UNAVAILABLE)
    return _run(work, base, head, tests, commands, artifacts, guard, _launch)


def _run(work, base, head, tests, commands, artifacts, guard, launch):
    """Verify pinned Git inputs and compare the same test IDs on every runner."""
    if (not isinstance(tests, list) or not 1 <= len(tests) <= 16
            or any(not isinstance(name, str) or len(name) > 400
                   or not re.fullmatch(r"(?:[A-Za-z0-9_][-A-Za-z0-9_.]*/)*test[A-Za-z0-9_]*\.py", name)
                   for name in tests) or len(set(map(str.casefold, tests))) != len(tests)):
        raise Refused("Supply one to sixteen distinct new test*.py files.")
    extras = _commands(commands)
    guard()
    if (not all(isinstance(pin, str) and engineering._SHA.fullmatch(pin) for pin in (base, head))
            or base == head or engineering._head(work) != head
            or engineering._git(work, "rev-parse", "--verify", base+"^{commit}").strip() != base.encode()):
        raise Refused("Pin the exact base commit and current HEAD.")
    engineering._git(work, "merge-base", "--is-ancestor", base, head)
    if artifacts.is_symlink() or artifacts.resolve().is_relative_to(work.resolve()):
        raise Refused("Use a private log directory outside the checkout.")
    artifacts.mkdir(mode=0o700, exist_ok=True)
    if artifacts.stat().st_mode & 0o077 or any((artifacts / (job + ".log")).exists() for job in engineering._LOCAL):
        raise Refused("Use a fresh private log directory.")
    evidence, baseline = {}, None
    for job in engineering._LOCAL:
        reproduction = job == "reproduction"
        commit, expected = (base, 1) if reproduction else (head, 0)
        logs = bytearray()
        for extra in ([None, *extras] if job == "full" else [None]):
            guard()
            with TemporaryDirectory(prefix="studio-ci-") as tmp:
                folder = Path(tmp).resolve()
                source = folder / "src"
                source.mkdir()
                (folder / "tmp").mkdir()
                manifest = engineering._checkout(work, commit, source, raw_tree=True)
                if reproduction:
                    overlay = folder / "overlay"
                    overlay.mkdir()
                    added = engineering._checkout(work, head, overlay, raw_tree=True)
                    for name in tests:
                        path = source / name
                        if path.exists() or overlay / name not in added:
                            raise Refused("Every regression must be a new tracked test file.")
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes((overlay / name).read_bytes())
                if not reproduction and any(source / name not in manifest for name in tests):
                    raise Refused("The head is missing a regression file.")
                code, output, token = launch(folder, job, tests, extra, guard)
                logs.extend(output)
                if reproduction:
                    baseline = token
                valid = token is not None and code == expected
                if valid and job in ("repeat", "focused", "full") and extra is None and baseline is not None:
                    if token != baseline:
                        logs.extend(b"\nThe selected regression tests changed between runs.\n")
                        valid = False
                if not valid:
                    break
        status = "timeout" if code is None else "passed" if valid else "failed"
        engineering._write(artifacts / (job + ".log"), logs)
        evidence[job] = dict(status=status, exit=code, expected=expected, commit=commit,
                             log_sha256=sha256(logs).hexdigest())
    guard()
    if engineering._head(work) != head:
        raise Refused("The pinned HEAD changed during testing.")
    return evidence
