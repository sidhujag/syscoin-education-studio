"""Resource lifetime on idle workers and concurrent calls, without model weights."""
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import nullcontext
import gc
from threading import Barrier, Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from weakref import ref

from studio import cloud_daemon, cloud_voice, org_semantic


class VoiceLoading(TestCase):
    def setUp(self):
        cloud_voice._load_voice_index.cache_clear()
        self.addCleanup(cloud_voice._load_voice_index.cache_clear)

    def test_overlapping_first_searches_share_one_encoder(self):
        start = Barrier(6, timeout=5)
        entered, release = Event(), Event()

        def load():
            entered.set()
            self.assertTrue(release.wait(5))
            return object()

        def search():
            start.wait()
            return cloud_voice._voice_index()

        with patch.object(org_semantic, "hosted_index", side_effect=load) as lookup:
            with ThreadPoolExecutor(max_workers=6) as workers:
                pending = [workers.submit(search) for _ in range(6)]
                try:
                    self.assertTrue(entered.wait(5))
                finally:
                    release.set()
                results = [job.result() for job in pending]
            self.assertTrue(all(index is results[0] for index in results))
            self.assertIs(results[0], cloud_voice._voice_index())
            lookup.assert_called_once_with()

    def test_failed_initialization_releases_lock_and_caches_fallback(self):
        with patch.object(org_semantic, "hosted_index", side_effect=[OSError, None]) as lookup:
            with self.assertRaises(OSError):
                cloud_voice._voice_index()
            self.assertIsNone(cloud_voice._voice_index())
            self.assertIsNone(cloud_voice._voice_index())
            self.assertEqual(lookup.call_count, 2)


class IdleWorker(TestCase):
    def test_idle_scheduler_releases_last_failed_turn_before_shutdown(self):
        stop = Event()
        swarm = SimpleNamespace(org_shutdown=stop, db_path=None)
        service = SimpleNamespace(swarm=swarm, config=SimpleNamespace(workers=1),
                                  heartbeat=lambda: None)
        seen = []
        polls = []

        class Request:
            pass

        def fail():
            request = Request()
            seen.append(ref(request))
            raise RuntimeError("Synthetic turn failure")

        class Pool(nullcontext):
            def __init__(self, **kwargs):
                super().__init__(self)

            def submit(self, *args):
                done = Future()
                try:
                    fail()
                except RuntimeError as error:
                    done.set_exception(error)
                return done

        def poll(*args):
            gc.collect()
            polls.append(sum(request() is not None for request in seen))
            if len(polls) == 3:
                stop.set()

        for target, name, value in (
            (cloud_daemon, "ThreadPoolExecutor", Pool),
            (cloud_daemon, "_wait", poll),
            (cloud_daemon, "_external", lambda *_: ()),
            (cloud_daemon.org_store, "database", lambda *_: nullcontext(None)),
            (cloud_daemon.org_store, "settings", lambda *_: dict(epoch=1, enabled=True)),
            (cloud_daemon.org_runtime, "api_authorized", lambda *_: True),
            (cloud_daemon.org_runtime, "_ready", lambda *_: not seen),
            (cloud_daemon.org_capacity, "available", lambda *_: 1),
            (cloud_daemon.cloud_source, "configure", lambda *a, **kw: True),
        ):
            self.enterContext(patch.object(target, name, value))
        with self.assertLogs(cloud_daemon.LOG, level="ERROR") as logs:
            cloud_daemon._schedule(service, 1, 30)
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(len(seen), 1)
        self.assertEqual(polls, [1, 0, 0])
