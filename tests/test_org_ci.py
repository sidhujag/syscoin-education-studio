"""Synthetic repositories only. Never run project code without a sandbox."""
from hashlib import sha256
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import SkipTest, TestCase
from unittest.mock import patch

from studio import org_ci as ci, org_engineering as eng


CHECK = """import unittest
from example import answer

class TestRegression(unittest.TestCase):
    def test_fix(self):
        self.assertEqual(answer, 42)
"""


class Repository(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.work = self.root / "repo"
        self.work.mkdir()
        self.logs = self.root / "logs"
        self.name = "tests/test_new.py"
        self.git("init", "-q", "--template=")
        (self.work / "tests").mkdir()
        (self.work / "example.py").write_text("answer = 41")
        (self.work / "tests/test_old.py").write_text(CHECK.replace("test_fix", "test_existing"))
        self.base = self.commit()

    def git(self, *args):
        return eng._git(self.work, "-c", "user.name=Fixture", "-c", "user.email=ci@example.invalid", *args)

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "Fixture")
        return eng._head(self.work)

    def candidate(self, check=CHECK):
        (self.work / self.name).write_text(check)
        (self.work / "example.py").write_text("answer = 42")
        self.head = self.commit()

    def check(self, names=None, extra=None, guard=lambda: None):
        return ci.run(self.work, self.base, self.head, names if names is not None else [self.name],
                      extra if extra is not None else [], self.logs, guard)


class Closed(Repository):
    def test_exiting_worker_may_lose_task_info_just_before_wait(self):
        timeout = ci.subprocess.TimeoutExpired("worker", 0.1)
        with patch.object(ci.subprocess,"Popen") as launch, patch.object(ci,"_memory",return_value=None):
            process = launch.return_value
            def receipt(*args,**kw):
                os.write(kw["pass_fds"][0],b"SB")
                return process
            launch.side_effect = receipt
            process.wait.side_effect = [timeout,0,0]
            process.poll.return_value = 0
            code,_,marker = ci._launch(self.root,"build",[],None,lambda:None)
            self.assertEqual((code,marker),(0,b""))
            self.assertLessEqual(process.wait.call_args_list[1].kwargs["timeout"],0.05)
            process.kill.assert_not_called()

    def test_still_running_worker_without_task_info_stops(self):
        timeout = ci.subprocess.TimeoutExpired("worker", 0.1)
        with patch.object(ci.subprocess,"Popen") as launch, patch.object(ci,"_memory",return_value=None):
            process = launch.return_value
            process.wait.side_effect = [timeout,timeout,0]
            process.poll.return_value = None
            with self.assertRaisesRegex(eng.Refused,"unavailable"):
                ci._launch(self.root,"build",[],None,lambda:None)
            process.kill.assert_called_once()

    def test_missing_isolation_never_falls_back(self):
        self.candidate()
        with patch.object(ci.sys, "platform", "unsupported"), patch.object(ci.subprocess, "Popen") as launch:
            with self.assertRaisesRegex(eng.Refused, "unavailable"):
                self.check()
            launch.assert_not_called()

    def test_rejects_unsafe_input_before_starting_any_worker(self):
        self.candidate()
        with patch.object(ci.sys, "platform", "darwin"), patch.object(ci, "_launch") as launch:
            for names in ([], [self.name, self.name], ["../test.py"], ["/test.py"],
                          ["example.py"], ["tests/test_old.py"], ["tests/test_unknown.py"]):
                with self.subTest(names=names), self.assertRaises(eng.Refused):
                    self.check(names)
            for argv in (["sh", "-c", "true"], ["python3", "-c", "pass"],
                         ["python3", "-m", "unittest", "discover", "-s", "../other"],
                         ["python3", "-m", "unittest", "/tmp/test"],
                         ["python3", "-m", "pytest"], ["python3", "script.py"]):
                with self.subTest(argv=argv), self.assertRaises(eng.Refused):
                    self.check(extra=[argv])
            with self.assertRaisesRegex(eng.Refused, "HEAD"):
                self.head = self.base
                self.check()
            launch.assert_not_called()

    def test_stop_propagates_before_git_or_worker(self):
        self.candidate()
        def stop():
            raise RuntimeError("stopped")
        with patch.object(ci.sys, "platform", "darwin"), patch.object(ci.subprocess, "Popen") as launch:
            with self.assertRaisesRegex(RuntimeError, "stopped"):
                self.check(guard=stop)
            launch.assert_not_called()


class Execution(Repository):
    @classmethod
    def setUpClass(cls):
        if sys.platform != "darwin":
            raise SkipTest("Requires the macOS Seatbelt API.")
        # Nested macOS profiles may be prohibited by the invoking process.
        with TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            (folder / "src").mkdir()
            (folder / "tmp").mkdir()
            try:
                code, _, marker = ci._launch(folder, "build", [], None, lambda: None)
            except eng.Refused as exc:
                if os.environ.get("STUDIO_REQUIRE_CI") or str(exc) != ci._UNAVAILABLE:
                    raise
                raise SkipTest(str(exc)) from None
            if code != 0 or marker is None:
                raise AssertionError("Trusted sandbox probe failed.")

    def launch(self, source, job="reproduction", guard=lambda: None):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            (folder / "src").mkdir()
            (folder / "tmp").mkdir()
            (folder / "src/test_case.py").write_text(source)
            return ci._launch(folder, job, ["test_case.py"], None, guard)

    def assert_pass(self, results):
        self.assertEqual(tuple(results), eng._LOCAL)
        for job, record in results.items():
            log = self.logs / (job + ".log")
            self.assertEqual(record["status"], "passed", log.read_text())
            self.assertEqual(log.stat().st_mode & 0o777, 0o600)
            self.assertEqual(record["log_sha256"], sha256(log.read_bytes()).hexdigest())
            self.assertEqual(record["expected"], int(job == "reproduction"))
            self.assertEqual(record["exit"], record["expected"])
            self.assertEqual(record["commit"], self.base if job == "reproduction" else self.head)

    def test_real_overlay_loose_tests_extra_command_and_fresh_workspaces(self):
        self.candidate(CHECK.replace("        self.assertEqual", """        from pathlib import Path
        import os, tempfile
        self.assertFalse(Path(".git").exists())
        self.assertFalse(Path("local-only").exists())
        self.assertNotIn("CI_PRIVATE_FIXTURE", os.environ)
        with (Path(tempfile.gettempdir()) / "seen").open("x") as state:
            state.write("private")
        self.assertEqual"""))
        (self.work / "local-only").write_text("local")
        (self.work / "example.py").write_text("owner edit")
        with patch.dict(os.environ, CI_PRIVATE_FIXTURE="test"):
            result = self.check(extra=[["python3", "-B", "-m", "unittest", "discover", "-s", "tests"]])
        self.assert_pass(result)
        self.assertEqual((self.work / "example.py").read_text(), "owner edit")
        self.assertIn("AssertionError: 41 != 42", (self.logs / "reproduction.log").read_text())
        self.assertEqual((self.logs / "full.log").read_text().count("test_existing ("), 2)

    def test_package_and_non_python_project(self):
        (self.work / "tests/__init__.py").write_text("")
        (self.work / "answer.cpp").write_text("int value = 41;")
        self.base = self.commit()
        (self.work / "answer.cpp").write_text("int value = 42;")
        self.candidate(CHECK.replace("from example import answer",
            'from pathlib import Path\nanswer = int(Path("answer.cpp").read_text()[-3:-1])'))
        self.assert_pass(self.check(extra=[["python3", "-m", "unittest", "tests.test_new"]]))

    def test_default_full_includes_existing_failure_even_if_root_tests_exist(self):
        (self.work / "tests/test_old.py").write_text(CHECK.replace("answer, 42", "answer, 41"))
        (self.work / "test_root.py").write_text(CHECK)
        self.candidate()
        result = self.check()
        self.assertEqual(result["full"]["status"], "failed")
        self.assertEqual(result["focused"]["status"], "passed")
        self.assertIn("test_old.", (self.logs / "full.log").read_text())

    def test_extra_command_cannot_hide_failed_or_missing_tests(self):
        self.candidate()
        result = self.check(extra=[["python3", "-m", "unittest", "discover", "-s", "tests",
                                    "-p", "test_not_here*.py"]])
        self.assertEqual(result["full"]["status"], "failed")

    def test_isolation_enforced_without_network_or_user_data(self):
        probe = self.root / "synthetic"
        probe.write_text("fixture")
        code, log, marker = self.launch(f"""import ctypes, os, pathlib, subprocess, sys, unittest
class Isolation(unittest.TestCase):
    def test_environment(self):
        with self.assertRaises(PermissionError):
            pathlib.Path({str(probe)!r}).read_bytes()
        with self.assertRaises(PermissionError):
            pathlib.Path("replacement").write_text("x")
        with self.assertRaises(PermissionError):
            subprocess.run([sys.executable, "-I", "-S", "-B", "-c", "pass"])
        import sqlite3, ssl, lzma
        db = sqlite3.connect(":memory:")
        self.assertEqual(db.execute("SELECT 42").fetchone()[0], 42)
        db.close()
        policy = ctypes.CDLL("/usr/lib/libsandbox.1.dylib").sandbox_check
        policy.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
        self.assertEqual(policy(os.getpid(), b"network-outbound", 0), 1)
""", job="focused")
        self.assertEqual(code, 0, log)
        self.assertIsNotNone(marker, log)
        self.assertEqual(probe.read_text(), "fixture")

    def test_no_false_reproduction_or_passing_overlay(self):
        for sample in ("", "import missing_fixture_module", 'print("FAILED (failures=1)")\nraise SystemExit(1)',
                       "import os\nos._exit(1)", "import os\nos._exit(0)",
                       "import unittest\nraise unittest.SkipTest('held')",
                       "import unittest\nclass T(unittest.TestCase):\n    def test_error(self): raise ValueError()"):
            with self.subTest(sample=sample):
                code, log, marker = self.launch(sample)
                self.assertIsNone(marker, (code, log))
        self.candidate(CHECK.replace("answer, 42", "answer, 41"))
        result = self.check()
        self.assertEqual(result["reproduction"]["status"], "failed")
        self.assertEqual(result["reproduction"]["exit"], 0)
        self.assertEqual(result["repeat"]["status"], "failed")

    def test_reproduction_requires_assertion_in_the_new_case_itself(self):
        for sample in (
            "import unittest\nclass T(unittest.TestCase):\n"
            "    def setUp(self): self.fail('setup')\n    def test_body(self): pass",
            "import unittest\nclass T(unittest.TestCase):\n"
            "    failureException = ValueError\n    def test_body(self): raise ValueError('fake')",
            "import unittest\nclass T(unittest.TestCase):\n"
            "    failureException = ValueError\n    def test_body(self):\n"
            "        with self.subTest(): raise ValueError('fake')",
        ):
            with self.subTest(sample=sample):
                _, log, token = self.launch(sample)
                self.assertIsNone(token, log)
        self.candidate("from test_old import TestRegression")
        result = self.check()
        self.assertEqual(result["reproduction"]["status"], "failed")

    def test_subtest_assertion_and_unchanged_control_are_exercised(self):
        self.candidate(CHECK.replace("        self.assertEqual(answer, 42)",
            "        with self.subTest(answer=answer):\n            self.assertEqual(answer, 42)"))
        (self.work / "tests/test_second.py").write_text(CHECK.replace("answer, 42", "answer > 0, True"))
        self.head = self.commit()
        self.assert_pass(self.check([self.name, "tests/test_second.py"]))

    def test_changed_test_identity_fails_repeat_and_full(self):
        self.candidate(CHECK.replace("    def test_fix(self):",
            "    if answer == 42:\n        def test_different(self): pass\n"
            "    else:\n        def test_fix(self):").replace("        self.assertEqual", "            self.assertEqual"))
        result = self.check()
        self.assertEqual(result["reproduction"]["status"], "passed")
        for job in ("repeat", "focused", "full"):
            self.assertEqual(result[job]["status"], "failed", job)
            self.assertIn("tests changed", (self.logs / (job + ".log")).read_text())

    def test_build_includes_all_python_sources_and_large_output_is_bounded(self):
        (self.work / "unused.py").write_text("missing =")
        self.candidate()
        result = self.check()
        self.assertEqual(result["build"]["status"], "failed")
        self.assertIn("unused.py", (self.logs / "build.log").read_text())
        _, log, marker = self.launch("print('x' * 1200000)")
        self.assertIsNone(marker)
        self.assertLessEqual(len(log), ci._MAX_LOG + 128)

    def test_timeout_and_guard_interrupt_in_progress(self):
        sample = "import time\ntime.sleep(2)"
        with patch.object(ci, "_SECONDS", 0.05):
            code, _, marker = self.launch(sample)
        self.assertIsNone(code)
        self.assertIsNone(marker)
        calls = []
        def stop():
            calls.append(True)
            if len(calls) == 2:
                raise RuntimeError("cancelled")
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            self.launch(sample, guard=stop)
