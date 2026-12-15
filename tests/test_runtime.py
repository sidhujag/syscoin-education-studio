"""Alert lifecycles use distinct observations, including across process restarts."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import runtime

NOW = 1_798_000_000


def check(key, *statuses, step=60, repeats=1):
    history = []
    for index, status in enumerate(statuses):
        at = NOW - step * (len(statuses) - 1 - index)
        history.append({"at": at, "observed_at": at - step * (index % repeats), "status": status})
    return {"id": key, "label": key, "detail": "Local sample", "status": statuses[-1], "history": history}


class MonitorLifecycle(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "studio.sqlite"
        self.enterContext(patch("time.time", return_value=NOW))
        self.inbox = self.enterContext(patch("studio.attention.enqueue"))
        runtime.init(self.path)

    def observe(self, *items, checked=NOW):
        runtime.signal_changes(self.path, {"enabled": True, "checked_at": checked, "checks": items})

    def test_distinct_monitor_reports_and_recovery_survive_restart(self):
        down = check("sequencer", *["warning"] * 5, repeats=2)
        self.observe(check("sequencer", *["warning"] * 4, repeats=2))
        self.inbox.assert_not_called()
        self.observe(down)
        self.assertIn(str(NOW - 240), self.inbox.call_args.kwargs["event_key"])
        runtime.init(self.path)
        self.observe(check("sequencer", *["healthy"] * 5, repeats=5))
        self.observe(down)
        self.inbox.assert_called_once()
        self.observe(check("sequencer", *["healthy"] * 3))
        self.observe(check("sequencer", *["warning"] * 3))
        self.assertEqual(self.inbox.call_count, 2)

    def test_one_inbox_item_per_outage_group_and_no_missing_operator_alarm(self):
        checks = [check("core_node", *["unavailable"] * 3), check("bridge_routes", *["warning"] * 3),
                  check("servers", *["unavailable"] * 4)]
        self.observe(*checks)
        self.observe(*checks)
        self.inbox.assert_called_once()
        alert = self.inbox.call_args.kwargs
        self.assertIn("2 network checks", alert["title"])
        self.assertTrue(alert["require_owner"])
        self.assertNotIn("servers", alert["body"])

    def test_old_gapped_and_future_samples_are_not_alerts(self):
        normal = check("validators", *["warning"] * 3)
        self.observe(normal, checked=NOW - 3600)
        self.observe(normal, checked=NOW + 60)
        self.observe(check("bridge_routes", *["warning"] * 3, step=300))
        normal["history"][-1]["observed_at"] += 1
        self.observe(normal)
        self.inbox.assert_not_called()

    def test_distinct_polls_of_an_old_route_head_alert_once_and_rearm_after_recovery(self):
        old = check("bridge_reverse", "stale", "stale", "stale")
        self.observe(old)  # Expired snapshot without a current reading.
        self.inbox.assert_not_called()
        old["head"] = 91
        for sample in old["history"]:
            sample["head"] = 91
        self.observe(old, checked=NOW-3600)
        self.inbox.assert_not_called()
        self.observe(old)
        self.observe(old)
        self.inbox.assert_called_once()
        self.observe(check("bridge_reverse", "healthy", "healthy", "healthy"))
        self.observe(old)
        self.assertEqual(self.inbox.call_count, 2)

    def test_failed_inbox_write_never_replays_a_warning_for_a_good_sample(self):
        warning = check("bridge_reverse", *["warning"] * 3)
        self.inbox.side_effect = OSError("disk full")
        with self.assertRaises(OSError):
            self.observe(warning)
        self.inbox.side_effect = None
        self.observe(check("bridge_reverse", "warning", "warning", "healthy"))
        self.inbox.assert_called_once()
        self.observe(warning)
        self.assertEqual(self.inbox.call_count, 2)
        self.assertEqual(self.inbox.call_args_list[0].kwargs["event_key"], self.inbox.call_args.kwargs["event_key"])
