"""Resource lifetime on idle workers and concurrent calls, without model weights."""
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import nullcontext
import gc
from threading import Barrier, Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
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
    def test_queue_poll_and_heartbeat_need_no_workspace_revision_reads(self):
        from studio import cloud_email_invites, cloud_readings
        now = 0
        polls, pulses = [], []
        stop = Event()
        path = SimpleNamespace(revision=Mock(side_effect=lambda: now))
        swarm = SimpleNamespace(org_shutdown=stop, db_path=path)
        service = SimpleNamespace(swarm=swarm, heartbeat=lambda: pulses.append(now))

        def advance(delay):
            nonlocal now
            now += delay
            if now >= 14:
                stop.set()
            return stop.is_set()

        with (patch.object(stop, "wait", advance),
              patch.object(cloud_daemon, "time", SimpleNamespace(time=lambda: now, monotonic=lambda: now)),
              patch.object(cloud_daemon.org_store, "database", return_value=nullcontext(None)),
              patch.object(cloud_daemon, "_external", side_effect=lambda db, swarm, at: polls.append(at) or ()),
              patch.object(cloud_email_invites, "due", return_value=False),
              patch.object(cloud_readings, "enabled", return_value=False)):
            cloud_daemon._schedule(service, interval=5, heartbeat=7)
        self.assertEqual(polls, [0, 5, 7, 12])
        self.assertEqual(pulses, [0, 7])
        path.revision.assert_not_called()

    def test_overdue_poll_rechecks_immediately_but_failure_backs_off(self):
        from studio import cloud_email_invites, cloud_readings
        now = 0
        polls, waits = [], []
        stop = Event()
        swarm = SimpleNamespace(org_shutdown=stop, db_path=None)
        service = SimpleNamespace(swarm=swarm, heartbeat=lambda: None)

        def poll(db, swarm, at):
            nonlocal now
            polls.append(at)
            if len(polls) == 3:
                stop.set()
                return ()
            now += 6  # The queue snapshot outlives its five-second interval.
            if len(polls) == 2:
                raise OSError("Temporary queue failure")
            return ()

        def advance(delay):
            nonlocal now
            if not stop.is_set():
                waits.append(delay)
                now += delay
            return stop.is_set()

        with (patch.object(stop, "wait", advance),
              patch.object(cloud_daemon, "time", SimpleNamespace(time=lambda: now, monotonic=lambda: now)),
              patch.object(cloud_daemon.org_store, "database", return_value=nullcontext(None)),
              patch.object(cloud_daemon, "_external", poll),
              patch.object(cloud_email_invites, "due", return_value=False),
              patch.object(cloud_readings, "enabled", return_value=False),
              self.assertLogs(cloud_daemon.LOG, level="ERROR")):
            cloud_daemon._schedule(service, interval=5, heartbeat=30)
        self.assertEqual(polls, [0, 6, 17])
        self.assertEqual(waits, [5])

    def test_idle_service_scheduler_releases_failed_callback_without_replaying_it(self):
        stop=Event()
        swarm=SimpleNamespace(org_shutdown=stop,db_path=None)
        service=SimpleNamespace(swarm=swarm,heartbeat=lambda:None)
        seen,polls=[],[]
        clock=[0]
        class Request:
            pass

        def fail(service):
            request=Request()
            seen.append(ref(request))
            raise RuntimeError("Synthetic service failure")

        class Pool(nullcontext):
            def __init__(self,**kwargs):
                super().__init__(self)
            def submit(self,fn,*args):
                done=Future()
                try:
                    done.set_result(fn(*args))
                except RuntimeError as error:
                    done.set_exception(error)
                return done

        def poll(*args):
            gc.collect()
            polls.append(sum(request() is not None for request in seen))
            clock[0]+=1
            if len(polls)==3:
                stop.set()

        from studio import cloud_email_invites,cloud_readings
        for target,name,value in (
            (cloud_daemon,"ThreadPoolExecutor",Pool),
            (cloud_daemon,"_wait",poll),
            (cloud_daemon,"_external",lambda *_:(fail,) if not seen else ()),
            (cloud_daemon.org_store,"database",lambda *_:nullcontext(None)),
            (cloud_daemon.time,"monotonic",lambda:clock[0]),
            (cloud_email_invites,"due",lambda *_:False),
            (cloud_readings,"enabled",lambda:False),
        ):
            self.enterContext(patch.object(target,name,value))
        with self.assertLogs(cloud_daemon.LOG,level="ERROR") as logs:
            cloud_daemon._schedule(service,1,30)
        self.assertEqual(len(logs.records),1)
        self.assertEqual(len(seen),1)
        self.assertEqual(polls,[1,0,0])

    def test_inflight_lane_is_not_reaped_or_duplicated(self):
        running=Future()
        done=Future()
        done.set_result("finished")
        cancelled=Future()
        cancelled.cancel()
        lanes={"active":running,"finished":done,"cancelled":cancelled}
        cloud_daemon._reap(lanes)
        self.assertEqual(lanes,{"active":running})
        self.assertFalse(running.done())
