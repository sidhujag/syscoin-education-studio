import json
import os
from pathlib import Path
import shlex
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from studio.codex_quota import _windows, read_windows


class CodexQuotaTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.env = {"HOME": str(self.root), "PATH": os.defpath, "OPENAI_API_KEY": "dummy-key",
                    "HTTPS_PROXY": "http://proxy.example.test", "OPENAI_BASE_URL": "https://example.test"}

    def executable(self, source):
        program = self.root / "codex"
        # The installed venv sits under Application Support. A shebang cannot
        # quote interpreter paths that contain spaces.
        child = self.root / "quota.py"
        child.write_text(source)
        command = shlex.join([sys.executable, str(child)])
        program.write_text(f'#!/bin/sh\nexec {command} "$@"\n')
        program.chmod(0o700)
        return program

    def test_reads_only_codex_subscription_windows(self):
        window = {"windowDurationMins": 300, "usedPercent": 42.5, "resetsAt": 2_000_000_000}
        secondary = {"windowDurationMins": 10080, "usedPercent": 8, "resetsAt": 2_000_080_000}
        payload = {"id": 2, "result": {
            "rateLimits": {"limitId": "other", "primary": window},
            "rateLimitsByLimitId": {"codex": {"primary": window, "secondary": secondary,
                                             "credits": {"balance": "private balance"}},
                                    "other": {"primary": window}},
        }}
        program = self.executable(f"""
import json, os, sys
assert sys.argv[1:5] == ['--no-daemon', 'app-server', '--listen', 'stdio://']
assert 'chatgpt_base_url="https://chatgpt.com/backend-api/"' in sys.argv
assert 'openai_base_url="https://api.openai.com/v1"' in sys.argv
assert all(not arg.startswith('sqlite_home=') for arg in sys.argv)
assert sys.argv[-1].startswith('log_dir=')
assert os.path.samefile(json.loads(sys.argv[-1].split('=', 1)[1]), os.getcwd())
assert 'OPENAI_API_KEY' not in os.environ
assert 'HTTPS_PROXY' not in os.environ and 'OPENAI_BASE_URL' not in os.environ
init = json.loads(sys.stdin.readline())
assert init['id'] == 1 and init['method'] == 'initialize'
print('{{"id": 1, "result": {{}}}}', flush=True)
assert json.loads(sys.stdin.readline()) == {{'method': 'initialized'}}
assert json.loads(sys.stdin.readline()) == {{'id': 2, 'method': 'account/rateLimits/read'}}
print('{{"method":"account/rateLimits/updated", "params": {{}}}}', flush=True)
print({json.dumps(payload)!r}, flush=True)
""")
        self.assertEqual(read_windows(program, self.env), [
            {"minutes": 300, "used_percent": 42.5, "resets_at": 2_000_000_000},
            {"minutes": 10080, "used_percent": 8, "resets_at": 2_000_080_000},
        ])

    def test_missing_codex_bucket_does_not_substitute_another_product(self):
        program = self.executable("""
import json, sys
json.loads(sys.stdin.readline())
print('{"id":1,"result":{}}', flush=True)
json.loads(sys.stdin.readline())
json.loads(sys.stdin.readline())
value = {'primary': {'windowDurationMins': 300, 'usedPercent': 100, 'resetsAt': 2_000_000_000}}
result = {'rateLimits': value, 'rateLimitsByLimitId': {'other-product': value}}
print(json.dumps({'id': 2, 'result': result}), flush=True)
""")
        self.assertEqual(read_windows(program, self.env), [])

    def test_reached_type_and_spend_control_close_stale_below_limit_windows(self):
        window = {"windowDurationMins": 10080, "usedPercent": 12, "resetsAt": 2_000_000_000}
        for marker in ({"rateLimitReachedType": "workspace_member_usage_limit_reached"},
                       {"rateLimitReachedType": "rate_limit_reached"}, {"spendControlReached": True}):
            with self.subTest(marker=marker):
                self.assertEqual(_windows({"rateLimitsByLimitId": {"codex": {"secondary": window, **marker}}}), [
                    {"minutes": 10080, "used_percent": 100, "resets_at": 2_000_000_000},
                ])

    def test_malformed_applicable_bucket_cannot_pass_on_other_windows(self):
        window = {"windowDurationMins": 300, "usedPercent": 1, "resetsAt": 2_000_000_000}
        good = {"limitId": "codex", "primary": window}
        for malformed in ({"secondary": {**window, "usedPercent": float("nan")}},
                          {"secondary": []}, {"primary": {**window, "resetsAt": None}},
                          {"rateLimitReachedType": False}, {"limitId": "other"}):
            with self.subTest(malformed=malformed):
                self.assertEqual(_windows({"rateLimits": good,
                                           "rateLimitsByLimitId": {"codex": {**good, **malformed}}}), [])
        self.assertEqual(_windows({"rateLimits": good, "rateLimitsByLimitId": {}}), [])
        self.assertEqual(_windows({"rateLimits": good}), [
            {"minutes": 300, "used_percent": 1, "resets_at": 2_000_000_000},
        ])

    def test_timeout_reaps_the_child(self):
        pid_file = self.root / "server.pid"
        program = self.executable(f"""
import os, time
from pathlib import Path
Path({str(pid_file)!r}).write_text(str(os.getpid()))
time.sleep(15)
""")
        before = time.monotonic()
        with patch("studio.codex_quota._TIMEOUT", 0.5):
            self.assertEqual(read_windows(program, self.env), [])
        self.assertLess(time.monotonic() - before, 2)
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pid_file.read_text()), 0)


if __name__ == "__main__":
    unittest.main()
