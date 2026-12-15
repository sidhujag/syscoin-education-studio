"""Exercise the operator adapter with disposable reports only."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import operations as ops, operator_feed as feed, runtime

NOW = 1_798_000_000
EXECUTOR = {"name": "block_executor", "state": "idle", "specific_state": "waiting_for_transaction"}


class OperatorFeedTests(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.data = self.folder / "data"
        self.data.mkdir()
        self.source = self.folder / "excluded-text.json"
        self.target = self.data / ops.OPERATOR_FILE
        self.clock = self.enterContext(patch("time.time", return_value=NOW))
        self.enterContext(patch.object(feed.credentials, "default_data", return_value=self.data))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Local files only")))
        self.enterContext(patch.object(ops, "connect", side_effect=AssertionError("No database access")))

    def sample(self, **fields):
        report = {"chain_id": 57057, "observed_at": NOW - 42, **fields}
        self.source.write_text(json.dumps(report))
        return report

    def check(self, *args, ok=True):
        output = StringIO()
        with redirect_stdout(output):
            result = feed.main(list(map(str, args)))
        text = output.getvalue()
        self.assertEqual(result, 0 if ok else 1, text)
        self.assertNotIn("excluded-text", text)
        return text

    def save(self, *, ok=True):
        return self.check("--source", self.source, "--import", ok=ok)

    def readings(self):
        return ops._operator(self.data / "studio.sqlite", self.clock.return_value)

    def test_unconnected_export_and_missing_service_have_distinct_guidance(self):
        self.assertIn("No operator report connected", self.check(ok=False))
        self.assertIn("No operator report connected", self.readings()["sequencer"]["detail"])
        self.assertIn("Missing local export", self.check("--source", self.source, ok=False))
        self.target.write_text(json.dumps(self.sample(bridge="unknown")))
        text = self.check()
        self.assertIn("Operator reports unknown", text)
        self.assertIn("No reading for sequencer", text)
        self.assertTrue(all(row["status"] == "unavailable" for row in self.readings().values()))

    def test_check_and_import_keep_observation_time_and_skip_unmeasured_services(self):
        report = self.sample(sequencer="idle", validators="down", bridge="paused")
        before = self.source.stat()
        self.assertIn("Checked only", self.check("--source", self.source))
        self.assertEqual(list(self.data.iterdir()), [])
        self.assertIn("Saved operator-health.json", self.save())
        self.assertEqual(before.st_mtime_ns, self.source.stat().st_mtime_ns)
        self.assertEqual(json.loads(self.target.read_text()), report)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o600)
        self.assertEqual(list(self.data.iterdir()), [self.target])
        self.assertIn("42s ago", self.check("--data", self.data))
        rows = self.readings()
        self.assertEqual(rows["sequencer"]["detail"], ops.IDLE_REPORT)
        self.assertEqual(rows["validators"]["status"], "warning")
        self.assertEqual(rows["bridge"]["observed_at"], NOW - 42)
        self.assertIsNone(rows["servers"]["observed_at"])
        self.assertEqual(rows["servers"]["status"], "unavailable")

    def test_import_replay_does_not_refresh_or_rollback_status(self):
        current = self.sample(servers="down")
        self.save()
        first = self.target.stat()
        self.clock.return_value += 60
        self.assertIn("Already imported", self.save())
        self.assertEqual(first.st_mtime_ns, self.target.stat().st_mtime_ns)
        for at in (NOW - 42, NOW - 43):
            self.sample(servers="healthy", observed_at=at)
            self.assertIn("conflicting", self.save(ok=False))
            self.assertEqual(json.loads(self.target.read_text()), current)
        self.sample(bridge="healthy", observed_at=NOW)
        self.save()
        self.assertEqual(self.readings()["servers"]["status"], "unavailable")

    def test_stale_source_cannot_be_refreshed_by_copying_touching_or_reimporting(self):
        self.sample(sequencer="idle", observed_at=NOW - ops.REPORT_TTL)
        self.save()
        self.clock.return_value += 1
        self.target.touch()
        self.source.touch()
        self.assertIn("Expired", self.save(ok=False))
        self.assertNotIn("reports idle", self.check(ok=False))
        self.assertEqual(self.readings()["sequencer"]["status"], "stale")
        self.assertEqual(self.readings()["sequencer"]["observed_at"], NOW - ops.REPORT_TTL)

    def test_malformed_inputs_fail_without_becoming_outage_or_disclosing_data(self):
        for overrides, issue in [
            ({"chain_id": 57}, "57057"), ({"chain_id": 57057.0}, "57057"),
            ({"observed_at": NOW + 1}, "future-dated"), ({"observed_at": True}, "Unix seconds"),
            ({"observed_at": 0}, "Unix seconds"), ({"excluded-text": 1}, "Unexpected fields"),
            ({"bridge": "excluded-text"}, "Invalid"), ({"bridge": "idle"}, "Invalid"),
            ({"bridge": {}}, "Invalid"), ({"bridge": False}, "Invalid"),
        ]:
            with self.subTest(issue=issue, overrides=overrides):
                self.sample(**{"bridge": "healthy", **overrides})
                self.assertIn(issue, self.save(ok=False))
                self.assertFalse(self.target.exists())
                self.target.write_bytes(self.source.read_bytes())
                item = self.readings()["bridge"]
                self.assertEqual(item["status"], "unavailable")
                self.assertIn(issue, item["detail"])
                self.assertNotIn("excluded-text", json.dumps(item))
                self.target.unlink()

    def test_invalid_json_duplicate_key_nonfile_and_size_limits(self):
        for data in (b'"excluded-text"', b'{', b'\xff', b'{"chain_id":57057,"chain_id":57057}',
                     b' ' * 65537):
            self.source.write_bytes(data)
            self.save(ok=False)
        self.assertIn("64 KiB", self.save(ok=False))
        self.target.write_bytes(b' ' * 4097)
        self.assertIn("4 KiB", self.check(ok=False))
        self.assertIn("4 KiB", self.readings()["sequencer"]["detail"])
        self.source.unlink()
        self.source.symlink_to(self.target)
        self.assertIn("regular file", self.save(ok=False))
        self.source.unlink()
        os.mkfifo(self.source)
        self.assertIn("regular file", self.save(ok=False))
        self.assertIn("regular file", self.check("--source", self.data, ok=False))

    def test_authorized_pipeline_reduces_to_timestamped_status_only(self):
        self.sample(sequencer_pipeline=[
            {"name": "block_applier", "state": "idle", "specific_state": "idle"},
            {**EXECUTOR, "processed": {"timestamp": NOW - 21 * 3600, "block_number": 12003},
             "lag": {"extra": "excluded-text" * 500}}],
            txpool_status={"pending": "0x0", "queued": 0}, validators="unknown")
        self.assertIn("waiting for transactions", self.save())
        self.assertEqual(json.loads(self.target.read_text()), {
            "chain_id": 57057, "observed_at": NOW-42, "sequencer": "idle", "validators": "unknown"})
        self.assertEqual(self.readings()["sequencer"]["detail"], ops.IDLE_REPORT)
        self.assertLess(self.target.stat().st_size, 4096)

    def test_generic_idle_health_and_other_waits_do_not_confirm_idle(self):
        for state, specific in [("idle", "waiting_for_command"), ("idle", "configured_block_limit_reached"),
                                ("active", "waiting_for_transaction"), ("idle", "waiting_for_tx"),
                                ("active", "execution"), ("idle", "excluded-text")]:
            with self.subTest(state=state, specific=specific):
                self.sample(sequencer_pipeline=[{**EXECUTOR, "specific_state": specific, "state": state}])
                self.assertIn("cannot confirm idle", self.save())
                self.assertEqual(self.readings()["sequencer"]["status"], "unavailable")
        self.sample(healthy=True)
        self.assertIn("Unexpected fields", self.save(ok=False))
        self.sample()
        self.assertIn("No operator readings supplied", self.save(ok=False))

    def test_nonempty_or_invalid_transaction_counts_never_confirm_idle(self):
        for pool in ({"pending": 1, "queued": 0}, {"pending": "0x0", "queued": "0xa"}):
            self.sample(sequencer_pipeline=[EXECUTOR], txpool_status=pool)
            self.assertIn("Idle is unconfirmed", self.save())
            self.assertEqual(self.readings()["sequencer"]["status"], "unavailable")
        for value in (None, 0.0, False, -1, "0x00", "excluded-text", 2**64):
            self.sample(sequencer_pipeline=[EXECUTOR], txpool_status={"pending": 1, "queued": value})
            self.assertIn("txpool_status", self.save(ok=False))

    def test_wrong_or_ambiguous_pipeline_rejected_before_writing(self):
        for data in ({"sequencer_pipeline": []}, {"sequencer_pipeline": [EXECUTOR, EXECUTOR]},
                     {"sequencer_pipeline": [{"name": "block_executor", "state": "idle"}]},
                     {"sequencer_pipeline": [{"name": "external_node_command_source"}, EXECUTOR]},
                     {"sequencer_pipeline": [{**EXECUTOR, "lag": float("nan")}]},
                     {"sequencer_pipeline": [EXECUTOR], "sequencer": "healthy"},
                     {"sequencer_pipeline": [EXECUTOR], "txpool_status": {"pending": 0}},
                     {"sequencer_pipeline": [EXECUTOR], "chain_id": 5700},
                     {"sequencer_pipeline": [EXECUTOR], "observed_at": 0}):
            self.sample(**data)
            self.save(ok=False)
            self.assertFalse(self.target.exists())

    def test_import_preserves_source_and_rejects_unsafe_or_unavailable_target(self):
        self.sample(sequencer="healthy")
        self.target.symlink_to(self.source)
        self.assertIn("regular file", self.save(ok=False))
        self.assertTrue(self.target.is_symlink())
        self.target.unlink()
        with patch.object(feed.os, "replace", side_effect=OSError("excluded-text")):
            self.save(ok=False)
        self.assertEqual(list(self.data.iterdir()), [])
        (self.data / "organization.sqlite").touch()
        self.assertIn("Standalone", self.save(ok=False))
        self.assertIn("Standalone", self.check(ok=False))
        self.assertFalse(self.target.exists())

    def test_import_requires_explicit_opt_in_and_rechecks_freshness(self):
        self.sample(bridge="paused", observed_at=NOW-ops.REPORT_TTL)
        for args in (["--source", str(self.source), "--imp"], ["--import"]):
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                feed.main(args)
        self.clock.side_effect = [NOW, NOW+1]
        self.assertIn("no longer current", self.save(ok=False))
        self.assertFalse(self.target.exists())


class OperatorSamplingTests(TestCase):
    def test_imported_reading_ages_independently_of_public_poll_and_alerts_count_it_once(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        source = folder / "export.json"
        swarm = SimpleNamespace(db_path=folder / "studio.sqlite")
        self.enterContext(patch.dict(os.environ, {"STUDIO_MONITOR": "1"}))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("No network")))
        clock = self.enterContext(patch("time.time", return_value=NOW))
        source.write_text(json.dumps({"chain_id": 57057, "observed_at": NOW-60, "servers": "down",
                                      "sequencer_pipeline": [EXECUTOR]}))
        with redirect_stdout(StringIO()):
            self.assertEqual(feed.main(["--source", str(source), "--data", str(folder), "--import"]), 0)

        def public(key, prior, now):
            if key != "zksys_rpc":
                return {}
            samples = {k: ops._sample("healthy", "Responded.", now) for k in ops.CHECKS if k not in ops.OPERATOR}
            samples["zksys_rpc"] = ops._sample("healthy", "Responded.", now, head=12003)
            samples["zksys_head"] = ops._sample("waiting", "No change.", now, head=12003, delta=0)
            return samples

        self.enterContext(patch.object(ops, "_public", side_effect=public))
        for step in (0, 60, 120):
            clock.return_value = NOW+step
            self.assertTrue(ops.poll(swarm))
        snapshot = {row["id"]: row for row in ops.state(swarm.db_path)["checks"]}
        self.assertEqual(snapshot["sequencer"]["detail"], ops.IDLE_REPORT)
        self.assertEqual(snapshot["servers"]["status"], "warning")
        self.assertIsNone(runtime._since(snapshot["servers"], {"warning"}))
        self.assertIn("Operator reports idle", ops.answer(swarm.db_path, "Is Genesis idle?"))
        clock.return_value = NOW+241
        self.assertTrue(ops.poll(swarm))
        snapshot = {row["id"]: row for row in ops.state(swarm.db_path)["checks"]}
        self.assertEqual(snapshot["sequencer"]["status"], "stale")
        self.assertEqual(snapshot["sequencer"]["observed_at"], NOW-60)
        self.assertEqual(snapshot["zksys_rpc"]["status"], "healthy")
        self.assertNotIn("Operator reports idle", ops.answer(swarm.db_path, "Is Genesis idle?"))
