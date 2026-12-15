"""Opt-in offline execution uses only the preinstalled, pinned GCC image."""
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_engineering as eng, org_native_ci as ci


IMAGE = "sha256:fa4be2f0a762fb14cc745289227d29aa32f0b55057c301d0d61a5eba46c85d99"
PLAN = {
    "image": IMAGE, "test_pattern": "tests/test_*.cpp",
    "guidance": "Add tests/test_answer.cpp against src/answer.cpp. Print answer mismatch and return 1 if the value is wrong.",
    "build": [["g++", "-std=c++17", "src/answer.cpp", "tests/test_answer.cpp", "-o", "regression"],
              ["g++", "-std=c++17", "src/answer.cpp", "tests/existing.cpp", "-o", "existing"]],
    "targeted": ["./regression"], "full": [["./regression"], ["./existing"]],
    "expected_failure": 1, "failure_marker": "answer mismatch",
}
TEST = """#include <iostream>
#include <cstdlib>
#include <fstream>
#include <unistd.h>
int answer();
int main() {
    if (getuid() == 0 || std::getenv("CI_FIXTURE_PRIVATE") || std::ifstream(".git/HEAD")
        || std::ifstream("untracked") || !std::ifstream("tests/test_answer.cpp")) return 8;
    if (answer() != 42) { std::cerr << "answer mismatch" << std::endl; return 1; }
    std::cout << "fixed" << std::endl;
    return 0;
}
"""


class Native(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.work = self.root / "repo"
        self.work.mkdir()
        self.logs = self.root / "logs"
        self.git("init", "-q", "--template=")
        (self.work / "src").mkdir()
        (self.work / "tests").mkdir()
        (self.work / "tests/existing.cpp").write_text(
            '#include <iostream>\nint answer(); int main(){ std::cout << "existing" << std::endl; return answer()<1; }')
        (self.work / "src/answer.cpp").write_text("int answer(){return 41;}")
        self.base = self.commit()
        self.test_path = "tests/test_answer.cpp"
        (self.work / self.test_path).write_text(TEST)
        (self.work / "src/answer.cpp").write_text("int answer(){return 42;}")
        self.head = self.commit()
        (self.work / "untracked").write_text("not part of the commits")
        (self.work / "src/answer.cpp").write_text("owner edit")

    def git(self, *args):
        return eng._git(self.work, "-c", "user.name=Fixture", "-c", "user.email=ci@example.invalid", *args)

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "Fixture")
        return eng._head(self.work)

    def check(self, plan=PLAN, guard=lambda: None):
        return ci.run(self.work, self.base, self.head, [self.test_path], plan, self.logs, guard)

    @skipUnless(os.environ.get("STUDIO_TEST_NATIVE_CI") == "1", "Opt in with the pinned local GCC image.")
    def test_offline_gcc(self):
        with patch.dict(os.environ, CI_FIXTURE_PRIVATE="synthetic"):
            result = self.check()
        self.assertEqual(tuple(result), eng._LOCAL)
        for job, record in result.items():
            log = self.logs / (job + ".log")
            self.assertEqual(record["status"], "passed", log.read_text())
            self.assertEqual(log.stat().st_mode & 0o777, 0o600)
            self.assertEqual(record["log_sha256"], sha256(log.read_bytes()).hexdigest())
            self.assertEqual(record["exit"], record["expected"])
            self.assertEqual(record["commit"], self.base if job == "reproduction" else self.head)
        self.assertIn("answer mismatch", (self.logs / "reproduction.log").read_text())
        self.assertIn("existing", (self.logs / "full.log").read_text())
        self.assertIn("fixed", (self.logs / "full.log").read_text())
        self.assertEqual((self.work / "src/answer.cpp").read_text(), "owner edit")

    def simulate(self, *, on_command=None, image=None, cleanup=0):
        import tarfile
        self.history = []
        self.uploads = []
        self.removed = []
        self.ids = []
        self.enterContext(patch.object(ci, "_client", return_value="/fixture/docker"))

        def call(docker, args, *, stdin=None, cleanup=False):
            self.history.append(args)
            if args[0] == "image":
                return 0, image if image is not None else (IMAGE + " null").encode()
            if args[0] == "run":
                cid = str(len(self.ids) + 1) * 64
                self.ids.append(cid)
                file = next(x.removeprefix("--cidfile=") for x in args if x.startswith("--cidfile="))
                Path(file).write_text(cid)
                return 0, cid.encode()
            if args[0] == "rm":
                self.assertTrue(cleanup)
                self.assertIn(args[-1], self.ids)
                self.removed.append(args[-1])
                return cleanup_code, b""
            self.assertEqual(args[0], "exec")
            cid = self.ids[-1]
            cmd = args[args.index(cid) + 1:]
            if cmd[0] == "/bin/tar":
                stdin.seek(0)
                with tarfile.open(fileobj=stdin, mode="r:") as archive:
                    self.uploads.append({m.name: archive.extractfile(m).read() for m in archive})
                return 0, b""
            if cmd[0] == "/usr/bin/sha256sum":
                stdin.seek(0)
                self.assertIn(sha256(TEST.encode()).hexdigest().encode(), stdin.read())
            if on_command:
                override = on_command(len(self.ids), cmd)
                if override is not None:
                    return override
            if cmd[0] == "./regression" and len(self.ids) == 1:
                return 1, b"answer mismatch"
            return 0, b"ok"

        cleanup_code = cleanup
        self.enterContext(patch.object(ci._Docker, "call", new=call))

    def test_plan_is_canonical_and_refuses_unsafe_or_ambiguous_input(self):
        normalized = ci.validate(PLAN)
        self.assertEqual(normalized["targeted"], [PLAN["targeted"]])
        self.assertEqual(ci.validate(normalized), normalized)
        for changes in ({"image":"gcc:12.4"}, {"expected_failure":True}, {"expected_failure":125},
                        {"build":["/bin/sh", "-c", "pass"]}, {"targeted":["cmd", "$(fixture)"]},
                        {"build":"make"}, {"full":[]}, {"full":[[]]}, {"full":["--privileged"]},
                        {"test_pattern":"../*"}, {"test_pattern":"/tests/*"}, {"failure_marker":"  "},
                        {"guidance":"token github_pat_" + "x" * 20}, {"environment":{}}):
            with self.subTest(changes=changes), self.assertRaises(eng.Refused):
                ci.validate({**PLAN, **changes})

    def test_canonical_plan_runs_offline_without_a_host_mount(self):
        self.simulate()
        result = self.check(ci.validate(PLAN))
        self.assertTrue(all(record["status"] == "passed" for record in result.values()))
        self.assertEqual(self.removed, ["1" * 64, "2" * 64])
        for args in self.history:
            if args[0] == "run":
                for flag in ("--pull=never", "--network=none", "--cap-drop=ALL", "--read-only", "--rm",
                             "--security-opt=no-new-privileges=true", "--user=65534:65534", "--cpus=2",
                             "--pids-limit=128", "--memory=3g", "--memory-swap=3g", IMAGE):
                    self.assertIn(flag, args)
                self.assertFalse(any(x.startswith(("--mount", "--volume", "-v", "--privileged")) for x in args))
        self.assertEqual(sum("g++" in a for a in self.history), 4)
        self.assertEqual(sum("./regression" in a for a in self.history), 4)
        self.assertEqual(sum("./existing" in a for a in self.history), 1)
        first, second = self.uploads
        self.assertEqual(set(first), {"src/answer.cpp", "tests/existing.cpp", self.test_path})
        self.assertEqual(first[self.test_path], second[self.test_path])
        self.assertIn(b"41", first["src/answer.cpp"])
        self.assertIn(b"42", second["src/answer.cpp"])

    def test_reject_existing_test_and_unmapped_file_before_container_start(self):
        self.simulate()
        for name in ("tests/existing.cpp", "tests/test_missing.cpp", "../test_answer.cpp"):
            self.test_path = name
            with self.subTest(name=name), self.assertRaises(eng.Refused):
                self.check({**PLAN, "test_pattern":"tests/*.cpp"})
        self.assertEqual(self.history, [])

    def test_refuse_unexpected_image_volume_before_container_start(self):
        self.simulate(image=(IMAGE + ' {"/data":{}}').encode())
        with self.assertRaises(eng.Refused):
            self.check()
        self.assertEqual(len(self.history), 1)

    def test_failing_build_cannot_prove_reproduction_with_the_same_marker(self):
        self.simulate(on_command=lambda n, c: (1, b"answer mismatch") if c[0] == "g++" else None)
        result = self.check()
        self.assertEqual(result["reproduction"]["exit"], 1)
        self.assertTrue(all(item["status"] == "failed" for item in result.values()))
        self.assertEqual(self.ids, self.removed)

    def test_marker_must_come_from_final_targeted_failure(self):
        def commands(n, cmd):
            if n == 1 and cmd[0] == "./regression":
                return 1, b"unrelated failure"
            if n == 1:
                return 0, b"answer mismatch"
            if cmd[0] == "./regression":
                return 0, b"answer mismatch"
        self.simulate(on_command=commands)
        result = self.check()
        self.assertEqual(result["reproduction"]["status"], "failed")
        self.assertEqual(result["repeat"]["status"], "failed")
        self.assertEqual(result["full"]["status"], "failed")

    def test_failed_prefix_is_not_a_successful_reproduction(self):
        self.simulate(on_command=lambda n, cmd: (1, b"answer mismatch") if cmd[0] == "prepare" else None)
        result = self.check({**PLAN, "targeted":[["prepare"], ["./regression"]]})
        self.assertEqual(result["reproduction"]["status"], "failed")

    def test_tracked_file_change_invalidates_build(self):
        self.simulate(on_command=lambda n, cmd: (1, b"") if cmd[0] == "/usr/bin/sha256sum" else None)
        result = self.check()
        self.assertEqual(result["build"]["status"], "failed")
        self.assertTrue(all(item["status"] == "failed" for item in result.values()))

    def test_timeout_aborts_container_and_suppresses_remaining_commands(self):
        def commands(n, cmd):
            if n == 2 and cmd[0] == "./regression":
                raise ci._Limit("timeout")
        self.simulate(on_command=commands)
        result = self.check()
        self.assertEqual(result["repeat"]["status"], "timeout")
        self.assertEqual(result["focused"]["status"], "failed")
        self.assertEqual(result["full"]["status"], "failed")
        self.assertEqual(self.ids, self.removed)

    def test_guard_stops_before_first_command_and_always_cleans_up(self):
        self.simulate()
        def guard():
            if self.ids:
                raise RuntimeError("cancelled")
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            self.check(guard=guard)
        self.assertEqual(self.removed, ["1" * 64])
        self.assertFalse(any("g++" in a for a in self.history))

    def test_cleanup_failure_never_produces_a_successful_receipt(self):
        self.simulate(cleanup=1)
        with self.assertRaisesRegex(eng.Refused, "removal"):
            self.check()

    def test_mid_command_stop_kills_the_local_client_and_has_blank_home(self):
        def stop():
            if process.called:
                raise RuntimeError("cancelled")
        with patch.object(ci, "_client", return_value="/fixture/docker"), \
                patch.object(ci.subprocess, "Popen") as process, patch.object(ci.selectors, "DefaultSelector"):
            process.return_value.poll.return_value = None
            client = ci._Docker(self.root, stop, ci.time.monotonic() + 60)
            with self.assertRaisesRegex(RuntimeError, "cancelled"):
                client.call(["exec", "placeholder"])
            process.return_value.kill.assert_called_once()
            args, opts = process.call_args
            self.assertEqual(args[0][1], "--host=unix:///var/run/docker.sock")
            self.assertEqual(opts["env"], {"HOME":str(self.root), "DOCKER_CONFIG":str(self.root), "PATH":os.defpath})
            self.assertNotIn("shell", opts)

    def test_reject_incomplete_overlay_and_changes_to_existing_matched_tests(self):
        self.simulate()
        (self.work / "tests/test_extra.cpp").write_text("// second regression")
        self.head = self.commit()
        with self.assertRaisesRegex(eng.Refused, "all newly added"):
            self.check()
        (self.work / "tests/existing.cpp").write_text("// changed")
        self.head = self.commit()
        with self.assertRaisesRegex(eng.Refused, "preserve existing"):
            ci.run(self.work, self.base, self.head, [self.test_path, "tests/test_extra.cpp"],
                   {**PLAN, "test_pattern":"tests/*.cpp"}, self.logs, lambda: None)
        self.assertEqual(self.history, [])
