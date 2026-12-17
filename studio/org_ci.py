"""Regression and receipt logic shared with the isolated cloud test runner."""
from hashlib import sha256

import json

import os

from pathlib import Path

import re

import sys

from tempfile import TemporaryDirectory
from . import org_engineering as engineering
from .org_engineering import Refused

_MAX_LOG = 1024 * 1024

def _top(path):
    """Root containing a package, or the tests directory for loose modules."""
    while path != Path(".") and (path / "__init__.py").is_file():
        path = path.parent
    return path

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

def _outcome(job, code, output, marker, truncated):
    if truncated:
        output += b"\nOutput limit exceeded.\n"
    if code is None:
        output += b"\nTime or memory limit exceeded.\n"
    expected = b"SA" if job == "reproduction" else b"SP"
    valid = marker == b"SB" if job == "build" else len(marker) == 34 and marker.startswith(expected)
    return code, output, marker[2:] if valid and not truncated else None

def _run(work, base, head, tests, commands, artifacts, guard, launch, *, native=None):
    """Verify pinned Git inputs and compare the same test IDs on every runner."""
    if native:
        from . import org_native
        if tests != [org_native.regression(native)] or commands:
            raise Refused("Use the single approved native regression and no custom commands.")
    elif (not isinstance(tests, list) or not 1 <= len(tests) <= 16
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
