"""Read-only Calendar scheduling with a synthetic clock, workspace and reader."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud_daemon, cloud_servers
from tests import test_external_worker as worker


class CalendarWorker(TestCase):
    def setUp(self):
        self.f = f = worker.ExternalWorker()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.addCleanup(f.process.assert_not_called)
        self.times = []
        self.tick = Mock(side_effect=lambda service:self.times.append(f.now))
        f.service.calendar_reader = SimpleNamespace(tick=self.tick)

    def test_optional_slot_and_no_extra_workspace_reads(self):
        sizes = []
        class Workers(ThreadPoolExecutor):
            def __init__(self, *, max_workers, thread_name_prefix):
                if thread_name_prefix=="organization":
                    sizes.append(max_workers)
                super().__init__(max_workers=max_workers,thread_name_prefix=thread_name_prefix)

        f = self.f
        with patch.object(worker,"ThreadPoolExecutor",Workers):
            reader = f.service.calendar_reader
            del f.service.calendar_reader
            f.run_cycles(7)
            f.service.calendar_reader = None
            f.run_cycles(7)
            self.tick.assert_not_called()
            f.service.calendar_reader = reader
            start = f.now
            f.run_cycles(7)
        self.assertEqual(sizes,[sizes[0],sizes[0],sizes[0]+1])
        self.assertEqual(f.reads,[False]*21)
        self.assertEqual(self.times,[start,start+30])
        self.tick.assert_called_with(f.service)

    def test_standby_only_heartbeats_and_stop_allows_checks(self):
        f = self.f
        f.swarm.org_deployment = "other"
        f.run_cycles(7)
        self.assertEqual(f.service.heartbeat.call_count,2)
        self.tick.assert_not_called()
        f.update("UPDATE org_control SET enabled=0, epoch=epoch+1")
        cloud_daemon.cloud_source.configure.return_value = None
        start = f.now
        f.run_cycles(7)
        self.assertEqual(self.times,[start,start+30])

    def test_losing_authority_during_configuration_skips_that_pulse(self):
        f = self.f
        start = f.now
        cloud_daemon.cloud_source.configure.side_effect = [None,[]]
        f.run_cycles(7)
        self.assertEqual(self.times,[start+30])

    def test_slow_reader_does_not_overlap_or_block_other_monitors(self):
        f = self.f
        self.assertEqual(f.run_cycles(13,blocked=self.tick),1)
        self.assertEqual(f.service.heartbeat.call_count,3)
        self.assertEqual(cloud_servers.tick.call_count,3)

    def test_busy_model_slot_does_not_suppress_calendar(self):
        f = self.f
        f.ready.return_value = True
        start = f.now
        self.assertEqual(f.run_cycles(13,blocked=f.process),1)
        self.assertEqual(self.times,[start,start+30,start+60])

    def test_failure_waits_until_next_heartbeat_to_retry(self):
        f = self.f
        self.tick.side_effect = [RuntimeError("private details"),False]
        with self.assertLogs(cloud_daemon.LOG,level="ERROR") as logs:
            f.run_cycles(7,failures=1)
        self.assertNotIn("private details",str(logs.output))
        self.assertEqual(self.tick.call_count,2)
        self.assertEqual(f.service.heartbeat.call_count,2)
