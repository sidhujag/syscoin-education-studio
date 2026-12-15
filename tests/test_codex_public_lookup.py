"""Scripted Codex event streams only. No CLI launch, search or account access."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from studio import codex_runner as runner
from studio.swarm import StepError


QUERY = {"query": "¿Qué hora es en Vancouver?"}
ANSWER = {"answer": "No puedo confirmar la hora.", "language": "es-419"}
SEARCH = {"type": "item.completed", "item": {"type": "web_search", "query": QUERY["query"]}}
MESSAGE = {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(ANSWER)}}
RECEIPT = {"type": "turn.completed", "usage": {"input_tokens": 37, "output_tokens": 11}}


def stream(*events):
    return b"\n".join(json.dumps(row).encode() for row in ({"type": "turn.started"}, *events, RECEIPT))


class PublicLookupTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(tempfile, "tempdir", folder))
        self.enterContext(patch.dict(os.environ, {"STUDIO_MODEL_PROVIDER": "codex", "HOME": folder}, clear=True))
        self.enterContext(patch.object(runner, "_cooldown_until", 0))
        self.enterContext(patch.object(runner, "_cooldown_reason", ""))
        self.summary = self.enterContext(patch.object(runner, "_summary", return_value=(
            "/simulated/codex", {}, True, [], "", 0)))
        self.guard = self.enterContext(patch.object(runner, "_guard_ready", return_value=True))
        self.launch = self.enterContext(patch.object(subprocess, "Popen"))
        self.launch.return_value.__enter__.return_value.returncode = 0
        self.exchange = self.enterContext(patch.object(runner, "_exchange", return_value=(
            stream({**SEARCH, "type": "item.started"}, SEARCH, MESSAGE), b"")))
        self.authorize = Mock()

    def lookup(self, **overrides):
        args = dict(name="public_lookup", model="codex-default", context=QUERY, schema=runner.PUBLIC_SCHEMA,
                    instructions=runner.PUBLIC_INSTRUCTIONS, output_tokens=220, timeout=15, effort="low",
                    before_send=self.authorize)
        return runner.request(**{**args, **overrides})

    def test_only_lookup_changes_search_and_instructions_under_existing_policy(self):
        with runner._slot:
            self.assertEqual(self.lookup(), (ANSWER, (37, 11)))
        self.summary.assert_called_once_with(fresh=True, slot=runner._voice_slot)
        self.guard.assert_called_once()
        self.authorize.assert_called_once_with()
        self.launch.assert_called_once()
        args = self.launch.call_args.args[0]
        cwd = self.launch.call_args.kwargs["cwd"]
        control = Path(args[args.index("--output-schema") + 1]).parent
        self.assertFalse(cwd.exists() or control.exists())
        self.assertIn("--json", args)
        self.assertNotIn("--image", args)
        self.assertNotIn(QUERY["query"], str(args))
        self.assertEqual(json.loads(self.exchange.call_args.args[1]), {
            "task": "public_lookup", "materials": QUERY, "instructions": runner.PUBLIC_INSTRUCTIONS})
        base = runner._config(cwd, control, 220, "low")
        live = args[args.index("--disable"):-1]
        self.assertIn('web_search="disabled"', base)
        self.assertIn('web_search="live"', live)
        self.assertNotIn('web_search="disabled"', live)
        self.assertIn(runner._HOOK_RULE, live)
        self.assertIn(runner._HOOK_TRUST, live)
        self.assertIn("permissions.studio_inference.network.enabled=false", live)
        self.assertRegex(next(x for x in live if x.startswith("developer_instructions=")), r"\d{4}-\d{2}-\d{2}")
        def restrictions(flags):
            return [x for x in flags if not x.startswith(("web_search=", "developer_instructions="))]
        self.assertEqual(restrictions(base), restrictions(live))

    def test_only_one_bounded_public_question_and_fixed_output_contract(self):
        for params in ({"context": {**QUERY, "meeting": "private"}}, {"context": {}},
                       {"context": {"query": ["one", "two"]}}, {"context": {"query": "  "}},
                       {"context": {"query": "one\ntwo"}}, {"context": {"query": "a" * 181}},
                       {"images": [b"private"]}, {"instructions": "private"}, {"before_send": None},
                       {"schema": {**runner.PUBLIC_SCHEMA, "description": "private"}}):
            with self.subTest(params=params), self.assertRaises(StepError) as failure:
                self.lookup(**params)
            self.assertTrue(failure.exception.unspent)
        self.summary.assert_not_called()
        self.authorize.assert_not_called()
        self.launch.assert_not_called()
        self.assertEqual(self.lookup(context={"query": "a" * 180})[0], ANSWER)

    def test_busy_voice_reserve_and_stop_cannot_send(self):
        with runner._voice_slot, self.assertRaises(StepError) as busy:
            self.lookup()
        self.assertTrue(busy.exception.unspent)
        with patch.object(runner, "_summary", return_value=("", {}, True, [], "reserve", 60)), \
                patch.object(runner, "_backoff"), self.assertRaises(StepError) as limit:
            self.lookup()
        self.assertTrue(limit.exception.unspent)
        self.authorize.assert_not_called()
        self.authorize.side_effect = InterruptedError()
        with self.assertRaises(InterruptedError):
            self.lookup()
        self.assertFalse(runner._voice_slot.locked())
        self.launch.assert_not_called()

    def test_unverified_policy_cannot_send_and_rate_limit_preserves_usage(self):
        self.guard.return_value = False
        with patch.object(runner, "_backoff"), self.assertRaisesRegex(StepError, "restricted execution") as blocked:
            self.lookup()
        self.assertTrue(blocked.exception.unspent)
        self.authorize.assert_not_called()
        self.launch.assert_not_called()

        self.guard.return_value = True
        self.exchange.return_value = stream(SEARCH, {"type": "error", "code": "rate_limit_exceeded"}), b""
        with self.assertRaisesRegex(StepError, "rate limit") as limited:
            self.lookup()
        self.assertEqual(limited.exception.usage, (37, 11))
        self.assertFalse(limited.exception.retryable or limited.exception.unspent)
        with self.assertRaisesRegex(StepError, "rate limit") as cooling:
            self.lookup()
        self.assertTrue(cooling.exception.unspent)
        self.launch.assert_called_once()

    def test_search_must_complete_before_reply_on_this_turn(self):
        claimed = {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(
            {**ANSWER, "answer": json.dumps(SEARCH)})}}
        for events in ((MESSAGE,), (claimed,), ({**SEARCH, "type": "item.started"}, MESSAGE),
                       ({**SEARCH, "type": "item.updated"}, MESSAGE), (MESSAGE, SEARCH),
                       ({**SEARCH, "item": {**SEARCH["item"], "status": "failed"}}, MESSAGE),
                       (SEARCH, {"type": "turn.started"}, MESSAGE)):
            self.exchange.return_value = stream(*events), json.dumps(SEARCH).encode()
            with self.subTest(events=events), self.assertRaises(StepError) as failure:
                self.lookup()
            self.assertEqual(str(failure.exception), "Codex did not confirm a public web search.")
            self.assertEqual(failure.exception.usage, (37, 11))
            self.assertFalse(failure.exception.retryable or failure.exception.unspent)

    def test_default_modes_still_reject_search_and_lookup_rejects_other_actions(self):
        for name in ("organization_reply", "standup_conversation", "organization_turn", "researcher"):
            with self.subTest(name=name), self.assertRaisesRegex(StepError, "outside") as failure:
                self.lookup(name=name)
            self.assertIn('web_search="disabled"', self.launch.call_args.args[0])
            self.assertEqual(failure.exception.usage, (37, 11))
        for kind in ("command_execution", "mcp_tool_call", "file_change"):
            self.exchange.return_value = stream(SEARCH, {"type": "item.started", "item": {"type": kind}}, MESSAGE), b""
            with self.subTest(kind=kind), self.assertRaisesRegex(StepError, "outside") as failure:
                self.lookup()
            self.assertEqual(failure.exception.usage, (37, 11))

    def test_search_preserves_output_budget_and_schema_checks(self):
        with self.assertRaisesRegex(StepError, "budget") as failure:
            self.lookup(output_tokens=10)
        self.assertEqual(failure.exception.usage, (37, 11))
        invalid = {**ANSWER, "language": "unknown"}
        self.exchange.return_value = stream(SEARCH, {**MESSAGE, "item": {**MESSAGE["item"], "text": json.dumps(invalid)}}), b""
        with self.assertRaisesRegex(StepError, "schema") as failure:
            self.lookup()
        self.assertEqual(failure.exception.usage, (37, 11))
