"""Exercise the CLI boundary with synthetic output only."""

import json
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import codex_runner as runner
from studio.swarm import StepError
from tests import test_codex_runner as scripted


class RecoveryTests(TestCase):
    def setUp(self):
        self.f = scripted.CodexTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.authorize = Mock()
        self.sleep = self.enterContext(patch.object(runner.time, "sleep"))

    def request(self):
        return self.f.request("organization_reply", before_send=self.authorize)

    def test_voice_handoff_rechecks_file_slot_before_one_authorization(self):
        original = runner._file_slot
        handle = original(runner._voice_slot)
        self.sleep.side_effect = lambda _: runner.os.close(handle)
        self.assertEqual(self.request()[1], (17, 8))
        self.sleep.assert_called_once()
        self.authorize.assert_called_once_with()
        self.f.launch.assert_called_once()
        self.assertFalse(runner._voice_slot.locked())

    def test_missing_allowance_gets_one_fresh_read_and_one_send(self):
        self.f.quota.side_effect = [[], [self.f.week]]
        self.assertEqual(self.request()[1], (17, 8))
        self.assertEqual((self.f.auth.call_count, self.f.quota.call_count), (2, 2))
        self.authorize.assert_called_once_with()
        self.f.launch.assert_called_once()

    def test_missing_read_twice_and_real_reserve_both_fail_closed(self):
        for first, expected in (([], 2), ([{**self.f.week, "used_percent": 95}], 1)):
            runner._cooldown_until = 0
            self.f.quota.reset_mock()
            self.f.quota.return_value = first
            with self.assertRaises(StepError) as failure:
                self.request()
            self.assertTrue(failure.exception.unspent)
            self.assertEqual(self.f.quota.call_count, expected)
        self.authorize.assert_not_called()
        self.f.launch.assert_not_called()

    def test_new_cooldown_wins_during_recheck(self):
        self.f.quota.side_effect = [[], [self.f.week]]
        self.sleep.side_effect = lambda _: runner._backoff("Busy", 60)
        with self.assertRaisesRegex(StepError, "Busy"):
            self.request()
        self.f.quota.assert_called_once()
        self.authorize.assert_not_called()
        self.f.launch.assert_not_called()

    def test_stop_after_recovery_still_prevents_launch(self):
        self.f.quota.side_effect = [[], [self.f.week]]
        self.authorize.side_effect = InterruptedError()
        with self.assertRaises(InterruptedError):
            self.request()
        self.authorize.assert_called_once_with()
        self.f.launch.assert_not_called()
        self.assertFalse(runner._voice_slot.locked())

    def test_never_retry_the_body_of_a_reservation(self):
        for spent in (True, False):
            self.f.launch.side_effect = StepError("Busy", unspent=not spent, retryable=True)
            with self.assertRaises(StepError):
                self.request()
        self.assertEqual((self.f.launch.call_count, self.authorize.call_count), (2, 2))
        self.sleep.assert_not_called()

    def test_diagnostics_are_fixed_and_cannot_authorize_a_retry(self):
        for detail, expected in (({"message":"stream disconnected before completion"}, "lost the connection"),
                                 ({"message":"You have hit your usage limit."}, "subscription usage limit"),
                                 ({"message":"Rollout token budget exceeded"}, "completion budget"),
                                 ({"message":"unexpected status 503"}, "service interruption"),
                                 ({"code":"server_error"}, "service interruption"),
                                 ({"code":"rate_limit_exceeded"}, "rate limit")):
            payload = json.dumps({"type":"turn.failed", "turn_id":"private",
                                  "error":{**detail, "message":detail.get("message", "") + " private"}}).encode()
            with self.subTest(detail=detail), patch.object(runner, "_backoff") as cooldown:
                with self.assertRaisesRegex(StepError, expected) as error:
                    runner._read_result(payload)
                self.assertFalse(error.exception.retryable or error.exception.unspent)
                self.assertNotIn("private", str(error.exception))
                cooldown.assert_not_called()

    def test_reconnect_needs_one_complete_unambiguous_turn(self):
        thread, start, answer, receipt = scripted.events({"message":"hello"}).splitlines()
        notice = b'{"type":"error","message":"Reconnecting... 1/5"}'
        result = runner._read_result(b"\n".join((thread, start, notice, notice.replace(b"1/", b"2/"), answer, receipt)))
        self.assertEqual(result, ({"message":"hello"}, (17, 8)))
        for rows in ((notice, answer, receipt), (start, notice, answer), (start, notice, receipt, answer),
                     (start, notice, answer, receipt, receipt), (start, notice, answer, answer, receipt),
                     (start, notice, start, answer, receipt), (start, answer, notice, receipt),
                     (start, notice, answer, receipt, b'{"type":"turn.failed"}'),
                     (start, notice.replace(b"1/", b"7/"), answer, receipt),
                     (start, answer, receipt, receipt), (start, receipt, answer)):
            with self.subTest(rows=rows), self.assertRaises(StepError) as failure:
                runner._read_result(b"\n".join(rows))
            self.assertFalse(failure.exception.unspent or failure.exception.retryable)
