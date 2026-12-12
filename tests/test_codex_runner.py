import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from studio import codex_runner as runner
from studio.swarm import StepError


SCHEMA = {"type": "object", "properties": {"message": {"type": "string"}},
          "required": ["message"], "additionalProperties": False}


def events(result, warning=False):
    rows = [{"type": "thread.started"}, {"type": "turn.started"}]
    if warning:
        rows.append({"type": "item.completed", "item": {"type": "error",
                     "message": "Code Mode is unavailable because code-mode host is disabled. Code mode will fail closed."}})
    rows.extend([{"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(result)}},
                 {"type": "turn.completed", "usage": {"input_tokens": 17, "output_tokens": 8}}])
    return b"\n".join(json.dumps(row).encode() for row in rows)


class CodexTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {
            "STUDIO_MODEL_PROVIDER": "codex", "STUDIO_CODEX_BIN": sys.executable,
            "OPENAI_API_KEY": "sample-api", "OPENAI_BASE_URL": "https://example.org",
            "CHATGPT_BASE_URL": "https://example.org", "HTTPS_PROXY": "https://example.org",
            "STUDIO_X_TOKEN": "sample-social", "HOME": self.temp,
        }, clear=True))
        self.enterContext(patch.object(tempfile, "tempdir", self.temp))
        self.guard = self.enterContext(patch.object(runner, "_guard_ready", return_value=True))
        self.auth = self.enterContext(patch.object(runner, "_auth", return_value=True))
        self.week = {"minutes": 10080, "used_percent": 10, "resets_at": int(time.time()) + 3600}
        self.quota = self.enterContext(patch.object(runner.codex_quota, "read_windows", return_value=[self.week]))
        self.launch = self.enterContext(patch.object(runner, "_run", return_value=({"message": "hello"}, (17, 8))))
        runner._cached.clear()
        runner._cooldown_until = 0
        runner._cooldown_reason = ""
        self.addCleanup(runner._cached.clear)
        self.addCleanup(setattr, runner, "_cooldown_until", 0)

    def request(self, **kwargs):
        return runner.request("researcher", kwargs.pop("model", "codex-default"), {"evidence": "private-field"},
                              SCHEMA, "Explain the materials.", output_tokens=1600, timeout=20, **kwargs)

    def test_stills_exist_only_inside_this_temporary_job(self):
        frames = [b"\xff\xd8one", b"\xff\xd8two"]
        files = []
        def receive(args, prompt, cwd, env, timeout, windows):
            files.extend(Path(args[i+1]) for i, flag in enumerate(args) if flag=="--image")
            self.assertTrue(all(p.parent == cwd for p in files))
            self.assertEqual([p.read_bytes() for p in files], frames)
            self.assertEqual(args[-1], "-")
            return {"message":"hello"}, (1,2)
        self.launch.side_effect = receive
        self.request(images=frames)
        self.assertFalse(any(p.exists() for p in files))

    def test_fresh_allowance_and_safe_launch_boundaries(self):
        self.assertTrue(runner.status()["available"])
        def receive(args, prompt, cwd, env, timeout, windows):
            self.assertEqual(list(cwd.iterdir()), [])
            schema_path = Path(args[args.index("--output-schema") + 1])
            self.assertEqual(json.loads(schema_path.read_bytes()), SCHEMA)
            self.assertNotEqual(schema_path.parent, cwd)
            self.assertEqual(args[-1], "-")
            self.assertNotIn("--model", args)
            self.assertEqual(json.loads(prompt)["materials"]["evidence"], "private-field")
            self.assertNotIn("private-field", str(args))
            for flag in ("--ignore-user-config", "--ignore-rules", "--ephemeral", "--strict-config", "--no-daemon"):
                self.assertIn(flag, args)
            self.assertFalse(any('api.openai.com' in part for part in args))
            for item in ('openai_base_url="https://chatgpt.com/backend-api/codex"',
                         'forced_login_method="chatgpt"', 'default_permissions="studio_inference"',
                         'permissions.studio_inference.network.enabled=false', 'agents.enabled=false',
                         'features.multi_agent_v2={enabled=false,disable_native_tools=true,disable_direct_message=true}',
                         'web_search="disabled"', 'mcp_servers={}', 'shell_environment_policy.inherit="none"'):
                self.assertIn(item, args)
            self.assertTrue(any('/"="deny"' in entry for entry in args))
            self.assertNotIn("--dangerously-bypass-hook-trust", args)
            self.assertTrue(any("trusted_hash=" in entry for entry in args))
            self.assertTrue(any("permissionDecision" in entry for entry in args))
            for key in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "CHATGPT_BASE_URL", "HTTPS_PROXY", "STUDIO_X_TOKEN"):
                self.assertNotIn(key, env)
            self.assertEqual(windows, [self.week])
            return {"message": "ok"}, (17, 8)
        self.launch.side_effect = receive
        self.assertEqual(self.request(), ({"message": "ok"}, (17, 8)))
        self.assertEqual(self.quota.call_count, 2)

    def test_select_role_model_and_validate_schema(self):
        self.request(model="gpt-6.2-sol", effort="low")
        argv = self.launch.call_args.args[0]
        self.assertEqual(argv[argv.index("--model") + 1], "gpt-6.2-sol")
        self.assertIn('model_reasoning_effort="low"', argv)
        self.launch.return_value = ({"message": 12}, (17, 8))
        with self.assertRaises(StepError) as error:
            self.request()
        self.assertEqual(error.exception.usage, (17, 8))

    def test_unknown_expired_or_reserved_allowances_stop_before_spend(self):
        for rows in ([], [{**self.week, "minutes": 300}], [{**self.week, "resets_at": 12}],
                     [self.week, {**self.week, "minutes": 300, "used_percent": 95}],
                     [{**self.week, "used_percent": 100}]):
            with self.subTest(rows=rows):
                runner._cooldown_until = 0
                self.quota.return_value = rows
                with self.assertRaises(StepError) as error:
                    self.request()
                self.assertTrue(error.exception.unspent)
                self.assertTrue(error.exception.retryable)
                before = self.quota.call_count
                with self.assertRaises(StepError):
                    self.request()
                self.assertEqual(self.quota.call_count, before)
        self.launch.assert_not_called()

    def test_busy_and_expired_login_preserve_existing_task(self):
        with runner._slot, self.assertRaises(StepError) as busy:
            self.request()
        self.assertTrue(busy.exception.unspent)
        handle = runner._file_slot()
        try:
            with self.assertRaises(StepError) as busy:
                self.request()
            self.assertTrue(busy.exception.retryable)
        finally:
            os.close(handle)
        self.auth.return_value = False
        with self.assertRaises(StepError) as error:
            self.request()
        self.assertTrue(error.exception.unspent and error.exception.retryable)
        self.quota.assert_not_called()
        self.launch.assert_not_called()

    def test_unrecognized_cli_guard_stops_before_launch(self):
        self.guard.return_value = False
        with self.assertRaisesRegex(StepError, "restricted execution policy") as error:
            self.request()
        self.assertTrue(error.exception.unspent)
        self.launch.assert_not_called()

    def test_nonselected_transport_never_uses_api_fallback(self):
        self.assertTrue(runner.enabled())
        with patch.dict(os.environ, {"STUDIO_MODEL_PROVIDER": "api"}):
            with self.assertRaises(StepError):
                self.request()
        self.launch.assert_not_called()


class CliOutputTests(unittest.TestCase):
    def test_cli_login_cannot_substitute_api_key(self):
        for line, allowed in [(b"Logged in using ChatGPT\n", True),
                              (b"Logged in using an API key - sample", False),
                              (b"Not Logged in using ChatGPT", False)]:
            with self.subTest(line=line), patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(
                    ["codex"], 0, stdout=b"", stderr=line)):
                self.assertEqual(runner._auth("/bin/false", {}), allowed)

    def test_admitted_structured_events_and_denied_action(self):
        self.assertEqual(runner._read_result(events({"message": "local"}, True)), ({"message": "local"}, (17, 8)))
        for output in (b"bad", b'{"type":"turn.failed"}', b'{"type":"item.started","item":{"type":"command_execution"}}',
                       b'{"type":"turn.completed","usage":{"input_tokens":true,"output_tokens":0}}'):
            with self.assertRaises(StepError):
                runner._read_result(output)

    def test_only_fixed_cli_output_is_returned_and_time_is_bounded(self):
        with tempfile.TemporaryDirectory() as cwd:
            script = 'import os,sys;sys.stdin.buffer.read();os.write(1,' + repr(events({"message": "ok"})) + ')'
            result = runner._run([sys.executable, "-c", script], b"task", cwd, {}, 2, [])
            self.assertEqual(result, ({"message": "ok"}, (17, 8)))
            with patch.object(runner, "MAX_RESPONSE_BYTES", 10), self.assertRaisesRegex(StepError, "size limit"):
                runner._run([sys.executable, "-c", script], b"task", cwd, {}, 2, [])
            with patch.object(runner, "_backoff") as backoff, self.assertRaisesRegex(StepError, "timed out"):
                runner._run([sys.executable, "-c", "import time;time.sleep(5)"], b"task", cwd, {}, .05, [])
            backoff.assert_called_once()
            limited = 'import sys;sys.stderr.write("sample-confidential usage_limit_reached");sys.exit(1)'
            windows = [{"resets_at": int(time.time()) + 300}]
            with patch.object(runner, "_backoff") as backoff, self.assertRaises(StepError) as error:
                runner._run([sys.executable, "-c", limited], b"task", cwd, {}, 2, windows)
            self.assertNotIn("sample-confidential", str(error.exception))
            backoff.assert_called_once()
