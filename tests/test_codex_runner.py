from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from studio import codex_runner as runner
from studio.swarm import INVESTIGATION, StepError, Swarm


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

    def request(self, name="researcher", **kwargs):
        return runner.request(name, kwargs.pop("model", "codex-default"), {"evidence": "private-field"},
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

    def test_first_reset_rechecks_both_windows_instead_of_pinning_the_week(self):
        now = int(time.time())
        account = {"rateLimits": {
            "rateLimitReachedType": "rate_limit_reached",
            "primary": {"windowDurationMins": 300, "usedPercent": 100, "resetsAt": now + 120},
            "secondary": {"windowDurationMins": 10080, "usedPercent": 10, "resetsAt": now + 604800},
        }}
        self.quota.return_value = runner.codex_quota._windows(account)
        with patch.object(time, "time", return_value=now) as clock:
            with self.assertRaises(StepError) as limit:
                self.request()
            self.assertTrue(limit.exception.unspent)
            self.assertEqual(limit.exception.wait, 120)
            clock.return_value += 121
            self.quota.return_value = [{**self.week, "minutes": 300, "used_percent": 2}, self.week]
            self.assertTrue(runner.available())
            # A healthy dashboard reading cannot override a changed weekly reserve at launch.
            self.quota.return_value = [{**self.week, "used_percent": 95}]
            with self.assertRaisesRegex(StepError, "reserve"):
                self.request()
        self.launch.assert_not_called()

    def test_rate_rejection_requeues_once_with_a_charged_attempt(self):
        app = Swarm(Path(self.temp) / "studio.sqlite", Path(__file__).resolve().parents[1] / "sources")
        now = int(time.time())
        def limited(*_):
            raise runner._failure(b"", b"rate_limit_exceeded", [self.week])
        self.launch.side_effect = limited
        with patch.object(time, "time", return_value=now) as clock, patch.object(app, "_planning", return_value={}):
            ident = app.create_run("How is Syscoin merge mined?", 2, "openai", presentation_format=INVESTIGATION)
            self.assertTrue(app.tick())
            with app._connection() as db:
                row = db.execute("""SELECT t.status,t.attempts,t.available_at,r.api_calls FROM runs r
                                    JOIN tasks t ON r.id=t.run_id WHERE r.id=?""", (ident,)).fetchone()
                self.assertEqual(tuple(row), ("queued", 1, now + 60, 1))
            self.assertFalse(app.tick())
            clock.return_value += 61
            self.assertTrue(app.tick())
            clock.return_value += 61
            self.assertFalse(app.tick())
            with app._connection() as db:
                row = db.execute("""SELECT t.status,t.attempts,r.api_calls FROM runs r
                                    JOIN tasks t ON r.id=t.run_id WHERE r.id=?""", (ident,)).fetchone()
                self.assertEqual(tuple(row), ("failed", 2, 2))
        self.assertEqual(self.launch.call_count, 2)

    def test_slow_idle_probe_is_shared_and_does_not_block_status(self):
        entered, release = threading.Event(), threading.Event()
        def slow(*_):
            entered.set()
            release.wait(2)
            return True
        self.auth.side_effect = slow
        try:
            before = time.monotonic()
            status = runner.status()
            self.assertLess(time.monotonic() - before, 0.5)
            self.assertTrue(entered.wait(0.5))
            self.assertEqual(status["auth"], "checking")
            for _ in range(30):
                self.assertFalse(runner.available())
            self.auth.assert_called_once()
            self.quota.assert_not_called()
        finally:
            release.set()
            runner._cached["probe"].join(1)
        self.assertTrue(runner.available())
        self.quota.assert_called_once()

    def test_ui_remains_available_during_fresh_preflight_and_keeps_the_snapshot(self):
        self.assertTrue(runner.available())
        entered, release = threading.Event(), threading.Event()
        def slow(*_):
            entered.set()
            release.wait(2)
            return True
        self.auth.side_effect = slow
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(self.request)
            try:
                self.assertTrue(entered.wait(1))
                before = time.monotonic()
                status = runner.status()
                self.assertLess(time.monotonic() - before, 0.5)
                self.assertEqual((status["active"], status["available"]), (1, False))
                with self.assertRaisesRegex(StepError, "in progress"):
                    self.request()
                self.launch.assert_not_called()
            finally:
                release.set()
            self.assertEqual(job.result(timeout=1), ({"message": "hello"}, (17, 8)))
        self.assertTrue(runner.available())
        self.launch.assert_called_once()
        self.assertEqual(self.auth.call_count, 2)
        self.assertEqual(self.quota.call_count, 2)

    def test_fresh_meet_and_private_voice_can_pass_a_stalled_worker_probe(self):
        entered, release = threading.Event(), threading.Event()
        sent = []

        def auth(*_):
            if not entered.is_set():
                entered.set()
                self.assertTrue(release.wait(5))
            return True

        self.auth.side_effect = auth
        with ThreadPoolExecutor(max_workers=2) as pool:
            worker = pool.submit(self.request, "organization_turn", before_send=lambda: sent.append("worker"))
            try:
                self.assertTrue(entered.wait(1))
                for name in ("standup_conversation", "organization_reply"):
                    voice = pool.submit(self.request, name, before_send=lambda n=name: sent.append(n))
                    self.assertEqual(voice.result(timeout=2)[1], (17, 8))
                self.assertEqual(sent, ["standup_conversation", "organization_reply"])
                self.assertNotIn("windows", runner._cached)
            finally:
                release.set()
            self.assertEqual(worker.result(timeout=2)[1], (17, 8))
        self.assertEqual(sent[-1], "worker")
        self.assertEqual(self.auth.call_count, 3)
        self.assertEqual(self.quota.call_count, 3)
        self.assertEqual(runner.status()["windows"], [self.week])

    def test_voice_reserve_during_worker_preflight_blocks_both_before_authorization(self):
        # A valid dashboard reading does not authorize the voice request.
        self.assertTrue(runner.available())
        entered, release = threading.Event(), threading.Event()

        def quota(*_):
            if not entered.is_set():
                entered.set()
                self.assertTrue(release.wait(5))
                return [self.week]
            return [{**self.week, "used_percent": 95}]

        self.quota.side_effect = quota
        def reject():
            self.fail("No authorization expected")
        with ThreadPoolExecutor(max_workers=2) as pool:
            worker = pool.submit(self.request, "organization_turn", before_send=reject)
            try:
                self.assertTrue(entered.wait(1))
                voice = pool.submit(self.request, "standup_conversation", before_send=reject)
                with self.assertRaisesRegex(StepError, "reserve") as blocked:
                    voice.result(timeout=2)
                self.assertTrue(blocked.exception.unspent)
            finally:
                release.set()
            with self.assertRaisesRegex(StepError, "reserve") as sibling:
                worker.result(timeout=2)
            self.assertTrue(sibling.exception.unspent)
        self.launch.assert_not_called()

    def test_voice_without_login_never_probes_quota_or_authorizes(self):
        self.auth.return_value = False
        with self.assertRaisesRegex(StepError, "Sign in") as error:
            self.request("organization_reply", before_send=lambda: self.fail("No authorization expected"))
        self.assertTrue(error.exception.unspent)
        self.quota.assert_not_called()
        self.launch.assert_not_called()

    def test_three_members_and_one_voice_can_run_together(self):
        entered, release = threading.Barrier(2), threading.Event()
        authorized = []

        def wait_for_release(*args):
            entered.wait(3)
            self.assertTrue(release.wait(5))
            return {"message": "done"}, (17, 8)

        self.launch.side_effect = wait_for_release
        names = ["organization_turn"] * 3 + ["standup_conversation"]
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = []
            try:
                for name in names:
                    jobs.append(pool.submit(self.request, name, before_send=lambda n=name: authorized.append(n)))
                    entered.wait(3)
                state = runner.status()
                self.assertEqual((state["active"], state["maximum_parallel"]), (4, 4))
                self.assertFalse(runner.available() or runner.available(voice=True))
                for name in ("organization_turn", "standup_conversation", "organization_reply", "researcher"):
                    with self.assertRaisesRegex(StepError, "in progress") as busy:
                        self.request(name, before_send=lambda: authorized.append("blocked"))
                    self.assertTrue(busy.exception.unspent)
            finally:
                release.set()
            for job in jobs:
                self.assertEqual(job.result()[1], (17, 8))
        self.assertEqual(authorized, names)
        self.assertEqual((self.launch.call_count, self.auth.call_count, self.quota.call_count), (4, 4, 4))
        self.assertEqual(runner.status()["active"], 0)

    def test_file_slots_preserve_ordinary_task_and_voice_isolation(self):
        def allowed():
            pass

        with runner._slot:
            self.assertTrue(runner.available(voice=True))
            for name in ("researcher", "organization_turn", "standup_conversation", "organization_reply"):
                with self.assertRaisesRegex(StepError, "in progress"):
                    self.request(name)
            with self.assertRaisesRegex(StepError, "in progress"):
                self.request("researcher", before_send=allowed)
            self.request("organization_reply", before_send=allowed)
        handles = []
        try:
            handles.append(runner._file_slot(runner._voice_slot))
            for name in ("organization_reply", "standup_conversation"):
                with self.assertRaisesRegex(StepError, "in progress"):
                    self.request(name, before_send=allowed)
            for slot in runner._organization_slots:
                self.request("organization_turn", before_send=allowed)
                handles.append(runner._file_slot(slot))
            with self.assertRaisesRegex(StepError, "in progress"):
                self.request("organization_turn", before_send=allowed)
        finally:
            for handle in handles:
                os.close(handle)
        self.assertEqual(self.launch.call_count, 4)
        self.assertEqual(runner.status()["active"], 0)

    def test_cross_slot_backoff_during_preflight_prevents_authorization(self):
        def limited(*args):
            runner._backoff("Codex reported a temporary rate limit.", 60)
            return True

        self.guard.side_effect = limited
        for name in ("standup_conversation", "organization_turn", "researcher"):
            with self.assertRaisesRegex(StepError, "temporary rate limit") as failure:
                self.request(name, before_send=lambda: self.fail("No authorization expected"))
            self.assertTrue(failure.exception.unspent)
        self.quota.assert_called_once()
        self.launch.assert_not_called()

    def test_concurrent_probe_cannot_replace_a_failed_allowance_check(self):
        probe = runner._probe
        self.quota.side_effect = [[{**self.week, "used_percent": 95}], [self.week]]

        def interleaved(*args):
            first = probe(*args)
            probe(*args)
            return first

        with patch.object(runner, "_probe", side_effect=interleaved), self.assertRaisesRegex(StepError, "reserve"):
            self.request("standup_conversation", before_send=lambda: self.fail("No authorization expected"))
        self.launch.assert_not_called()

    def test_io_error_after_launch_cannot_claim_an_unspent_attempt(self):
        self.launch.side_effect = OSError("private diagnostic")
        with self.assertRaises(StepError) as failure:
            self.request()
        self.assertFalse(failure.exception.retryable or failure.exception.unspent)
        self.assertNotIn("private diagnostic", str(failure.exception))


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

    def test_exact_limit_is_retryable_but_mixed_or_ambiguous_output_is_not(self):
        error = b'{"type":"turn.failed","error":{"code":"rate_limit_exceeded","message":"private detail"}}'
        with patch.object(runner, "_backoff"), self.assertRaises(StepError) as limited:
            runner._read_result(b'{"type":"turn.started"}\n' + error)
        self.assertTrue(limited.exception.retryable)
        self.assertFalse(limited.exception.unspent)
        self.assertEqual(limited.exception.wait, 60)
        self.assertNotIn("private", str(limited.exception))
        for out, err in ((events({"message":"partial"}), b"rate_limit_exceeded"),
                         (b'{"type":"item.started","item":{"type":"reasoning"}}', error),
                         (error, b"unexpected disconnect"), (b"", b"rate limit after stream failure"),
                         (b"", b"private detail usage_limit_reached"), (b"", b"unknown_error")):
            with self.subTest(out=out, err=err), patch.object(runner, "_backoff"):
                failure = runner._failure(out, err, [])
                self.assertFalse(failure.retryable or failure.unspent)
                self.assertNotIn("private", str(failure))

    def test_fixed_cli_diagnostics_do_not_echo_provider_details(self):
        for code, category in (("rollout_budget_exceeded", "completion budget"),
                               ("context_length_exceeded", "context window"),
                               ("invalid_json_schema", "structured draft format"),
                               ("model_not_found", "model is unavailable")):
            payload = json.dumps({"type":"turn.failed", "error":{"code":code, "message":"private detail"}}).encode()
            with self.subTest(code=code), self.assertRaisesRegex(StepError, category) as failure:
                runner._read_result(payload)
            self.assertNotIn("private", str(failure.exception))
            self.assertFalse(failure.exception.retryable or failure.exception.unspent)

    def test_failure_metadata_is_diagnostic_only(self):
        for code, category in (("max_output_tokens_exceeded", "completion budget"),
                               ("invalid_response_format", "structured draft format"),
                               ("context_length_exceeded", "context window"),
                               ("rate_limit_exceeded", "could not finish")):
            error = {"type": "turn.failed", "turn_id": "private",
                     "error": {"code": code, "details": {"message": "private"}},
                     "usage": {"input_tokens": 17, "output_tokens": 8}}
            with self.subTest(code=code):
                with self.assertRaisesRegex(StepError, category) as failure:
                    runner._read_result(json.dumps(error).encode())
                self.assertEqual(failure.exception.usage, (17, 8))
                self.assertFalse(failure.exception.retryable or failure.exception.unspent)
                self.assertNotIn("private", str(failure.exception))
        item = b'{"type":"item.completed","item":{"type":"error","id":"private","code":"token_budget_exceeded"}}'
        with self.assertRaisesRegex(StepError, "completion budget"):
            runner._read_result(item)

    def test_failure_uses_one_valid_terminal_receipt_from_stdout_only(self):
        receipt = b'{"type":"turn.completed","usage":{"input_tokens":17,"output_tokens":8}}'
        error = b'{"type":"error","message":"private"}'
        for row in (receipt, receipt + b"\n" + receipt, receipt.replace(b"17", b"true"),
                    receipt.replace(b"8", b"-1"), receipt.replace(b"17", b"9223372036854775808"),
                    receipt.replace(b"turn.completed", b"item.completed")):
            expected = (17, 8) if row == receipt else None
            with self.subTest(row=row):
                with self.assertRaises(StepError) as failure:
                    runner._read_result(error + b"\n" + row, stderr=receipt)
                self.assertEqual(failure.exception.usage, expected)
        for bad in (b"bad", b'{"type":"item.completed","item":"bad"}'):
            with self.assertRaisesRegex(StepError, "invalid event stream") as failure:
                runner._read_result(bad + b"\n" + receipt)
            self.assertEqual(failure.exception.usage, (17, 8))

    def test_only_fixed_cli_output_is_returned_and_time_is_bounded(self):
        with tempfile.TemporaryDirectory() as cwd:
            script = 'import os,sys;sys.stdin.buffer.read();os.write(1,' + repr(events({"message": "ok"})) + ')'
            result = runner._run([sys.executable, "-c", script], b"task", cwd, {}, 2, [])
            self.assertEqual(result, ({"message": "ok"}, (17, 8)))
            with self.assertRaises(StepError) as failure:
                runner._run([sys.executable, "-c", script + ";sys.exit(1)"], b"task", cwd, {}, 2, [])
            self.assertEqual(failure.exception.usage, (17, 8))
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
