"""Alert lifecycles use distinct observations, including across process restarts."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import runtime

NOW = 1_798_000_000


def check(key, *statuses, step=60, repeats=1, now=NOW):
    history = []
    for index, status in enumerate(statuses):
        at = now - step * (len(statuses) - 1 - index)
        history.append({"at": at, "observed_at": at - step * (index % repeats), "status": status})
    return {"id": key, "label": key, "detail": "Local sample", "status": statuses[-1], "history": history}


class MonitorLifecycle(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "studio.sqlite"
        self.clock = self.enterContext(patch("time.time", return_value=NOW))
        self.enqueue = runtime.attention.enqueue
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

    def test_interrupted_after_recovery_poll_rearms_only_the_previous_incident(self):
        self.clock.return_value = NOW - 360
        self.observe(check("bridge_routes", *["warning"] * 3, now=NOW - 360), checked=NOW - 360)
        runtime.init(self.path)
        # The good polls were committed but the process missed the last
        # signal_changes call. Only their historical readings remain.
        self.clock.return_value = NOW
        recovered = check("bridge_routes", *(["warning"] * 3 + ["healthy"] * 3 + ["warning"] * 3))
        self.observe(recovered)
        self.observe(recovered)
        self.assertEqual([c.kwargs["event_key"] for c in self.inbox.call_args_list],
                         [f"network:{at}:bridge_routes@v32" for at in (NOW - 480, NOW - 120)])

    def test_replayed_recovery_requires_distinct_operator_reports(self):
        self.clock.return_value = NOW - 360
        self.observe(check("sequencer", *["warning"] * 3, now=NOW - 360), checked=NOW - 360)
        runtime.init(self.path)
        self.clock.return_value = NOW
        history = check("sequencer", *(["healthy"] * 3 + ["warning"] * 3))
        for row in history["history"][:3]:
            row["observed_at"] = NOW - 300
        self.observe(history)
        self.inbox.assert_called_once()

    def test_resolved_group_receipt_survives_interrupted_ack_and_changed_members(self):
        saved = []

        def interrupt(path, **kwargs):
            saved.append(self.enqueue(path, **kwargs))
            raise InterruptedError("after the owner inbox committed")

        self.inbox.side_effect = interrupt
        inbound = check("bridge_routes", *["warning"] * 3)
        core = check("core_node", *["unavailable"] * 4)
        with self.assertRaises(InterruptedError):
            self.observe(inbound, core)
        runtime.attention.act(self.path, saved[0], "resolve", note="Reviewed both.")
        runtime.init(self.path)
        self.inbox.side_effect = self.enqueue
        outbound = check("bridge_reverse", *["warning"] * 3)
        self.observe(outbound, check("core_node", "healthy"), inbound)
        self.observe(inbound, core, outbound)
        self.assertEqual(self.inbox.call_count, 2)
        self.assertEqual(self.inbox.call_args.kwargs["event_key"], f"network:{NOW - 120}:bridge_reverse@v32")
        self.assertEqual(runtime.attention.get_item(self.path, saved[0])["status"], "resolved")

    def test_failed_group_without_receipt_retries_only_supported_members(self):
        inbound = check("bridge_routes", *["warning"] * 3)
        outbound = check("bridge_reverse", *["warning"] * 3)
        self.inbox.side_effect = OSError("before the owner inbox committed")
        with self.assertRaises(OSError):
            self.observe(inbound, outbound)
        runtime.init(self.path)
        self.inbox.side_effect = self.enqueue
        self.observe(inbound, check("bridge_reverse", "healthy"))
        self.observe(outbound, inbound)
        self.assertEqual([c.kwargs["event_key"] for c in self.inbox.call_args_list], [
            f"network:{NOW - 120}:bridge_reverse@v32,bridge_routes@v32",
            f"network:{NOW - 120}:bridge_routes@v32",
            f"network:{NOW - 120}:bridge_reverse@v32"])

    def test_archived_bridge_incidents_neither_suppress_nor_count_toward_v32_alerts(self):
        with closing(runtime.connect(self.path)) as db, db:
            db.executemany("INSERT INTO operations_incidents VALUES(?,?,?)", [
                ("bridge_routes", NOW-300, 1), ("bridge_reverse", NOW-300, 0)])
        self.observe(check("bridge_routes", "warning", "warning"))
        self.inbox.assert_not_called()
        self.observe(check("bridge_routes", "warning", "warning", "warning"))
        self.inbox.assert_called_once()
        alert = self.inbox.call_args.kwargs
        self.assertIn("bridge_routes@v32", alert["event_key"])
        self.assertIn(str(NOW - 120), alert["event_key"])
        self.assertNotIn("bridge_reverse", alert["body"])
        self.observe(check("bridge_routes", "healthy", "healthy", "healthy"))
        with closing(runtime.connect(self.path)) as db:
            rows = list(db.execute("SELECT check_id FROM operations_incidents ORDER BY check_id"))
            self.assertEqual([row[0] for row in rows], ["bridge_reverse", "bridge_routes"])
