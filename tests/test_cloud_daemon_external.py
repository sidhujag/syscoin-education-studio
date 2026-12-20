"""Two independent workers on a disposable PostgreSQL schema. No real models or services."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
import signal
import struct
from threading import Event
import time
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from tests import test_pg_dispatch as dispatch
import psycopg
import studio
from studio import cloud_daemon as daemon, cloud_meet_host, org_semantic, pg_encoder


class Encoder:
    tag = pg_encoder.MODEL
    row = (tag,struct.pack("<384f",1,*([0]*383)))

    def __init__(self):
        self.documents = Event()
        self.queries = []
        self.closed = 0

    def encode(self, texts, *, query=False):
        if self.closed:
            raise AssertionError("Encoder closed during use.")
        if query:
            self.queries.append(texts)
        else:
            self.documents.set()
        return [self.row]*len(texts)

    def close(self):
        self.closed += 1


class External(TestCase):
    def setUp(self):
        f = self.f = dispatch.SharedDispatch()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.enterContext(patch.dict(os.environ, STUDIO_REMOTE_WORKER="1", VERCEL="0"))
        self.enterContext(patch.object(daemon.cloud_source,"configure",return_value=True))
        self.pull = self.enterContext(patch.object(daemon.org_runtime,"process_one"))
        self.addCleanup(self.pull.assert_not_called)
        self.meet = self.enterContext(patch.object(cloud_meet_host,"run",side_effect=self.host))
        self.load = self.enterContext(patch.object(daemon,"_memory_index",
            side_effect=lambda:org_semantic.Index(Encoder())))
        self.executor = self.enterContext(ThreadPoolExecutor(max_workers=2))

    def host(self, service):
        service.started.set()
        service.swarm.org_shutdown.wait(12)
        service.draining.set()
        service.release.wait(10)

    def service(self, deployment="worker-a"):
        service = self.f.cold(replace(self.f.config,deployment=deployment))
        service.org_pull = None
        service.swarm.org_server_capacity = None
        service.calendar_reader = SimpleNamespace(tick=Mock())
        service.started,service.draining,service.release = Event(),Event(),Event()
        service.pulse = Event()
        service.heartbeat = service.pulse.set
        service.release.set()
        self.addCleanup(service.release.set)
        self.addCleanup(service.swarm.org_shutdown.set)
        return service

    def start(self, service):
        job = self.executor.submit(daemon.run,service,interval=.05,heartbeat=.1)
        self.assertTrue(service.started.wait(4))
        self.assertTrue(service.pulse.wait(4))
        self.assertIsNotNone(service.swarm.org_index)
        return job,service.swarm.org_index.encoder

    def query(self, service):
        client = pg_encoder.Client(self.f.pool,service.swarm.db_path.record_namespace,
                                   service.config.deployment)
        try:
            deadline = time.monotonic()+5
            while True:
                try:
                    return client.encode(["Where is the tram?"],query=True)
                except RuntimeError:
                    if time.monotonic()>=deadline:
                        raise
                    time.sleep(.04)
        finally:
            client.close()

    def test_single_scheduler_even_across_deployments_and_shutdown_drain(self):
        first,other = self.service(),self.service("worker-b")
        saved = self.f.action("message",member_id="coordinator",body="Remember the tram.",
                              version=1,request_id="one")
        unread = "SELECT id FROM org_events WHERE kind='message' AND unread=1"
        self.assertIn((saved["event_id"],),self.f.rows(self.f.owner,unread))
        first.release.clear()
        running,encoder = self.start(first)
        self.assertTrue(encoder.documents.wait(4))
        self.assertEqual(self.query(first),[encoder.row])
        self.assertIn(["Where is the tram?"],encoder.queries)
        for draining in (False,True):
            if draining:
                first.swarm.org_shutdown.set()
                self.assertTrue(first.draining.wait(4))
            with self.assertRaisesRegex(RuntimeError,"already owns"):
                self.executor.submit(daemon.run,other).result(timeout=4)
            self.assertFalse(other.pulse.is_set())
            self.assertEqual((self.load.call_count,self.meet.call_count,encoder.closed),(1,1,0))
        first.release.set()
        running.result(timeout=5)
        self.assertEqual(encoder.closed,1)
        self.assertIsNone(first.swarm.org_index)
        running,next_encoder = self.start(other)
        self.assertEqual(self.query(other),[next_encoder.row])
        other.swarm.org_shutdown.set()
        running.result(timeout=5)
        self.assertEqual(next_encoder.closed,1)
        self.assertIn((saved["event_id"],),self.f.rows(self.f.owner,unread))
        self.assertFalse(self.f.calls)

    def test_lost_control_session_stops_old_host_and_allows_restart(self):
        first,second = self.service(),self.service()
        running,encoder = self.start(first)
        self.assertEqual(self.query(first),[encoder.row])
        with self.f.pool.connection() as pg:
            killed = pg.execute("""SELECT pg_terminate_backend(pid,1000) FROM pg_locks
                WHERE locktype='advisory' AND granted AND objsubid=2
                AND classid=hashtext(current_schema())::oid AND objid=hashtext('studio_daemon')::oid""")
            self.assertEqual(killed.fetchall(),[(True,)])
        self.assertTrue(first.swarm.org_shutdown.wait(5))
        with self.assertRaises((psycopg.Error,RuntimeError)):
            running.result(timeout=5)
        self.assertTrue(first.draining.is_set())
        self.assertEqual(encoder.closed,1)
        next_run,_ = self.start(second)
        self.assertEqual(self.query(second),[encoder.row])
        second.swarm.org_shutdown.set()
        next_run.result(timeout=5)

    def test_required_threads_ending_without_shutdown_are_fatal(self):
        for module,name in ((pg_encoder,"serve"),(org_semantic.Index,"run"),
                            (cloud_meet_host,"run"),(daemon,"_schedule")):
            with self.subTest(task=name),patch.object(module,name,return_value=None):
                service = self.service()
                with self.assertRaisesRegex(RuntimeError,"stopped early"):
                    self.executor.submit(daemon.run,service).result(timeout=5)
                self.assertTrue(service.swarm.org_shutdown.is_set())
                self.assertIsNone(service.swarm.org_index)

    def test_missing_index_rejects_before_scheduling_or_meet(self):
        service = self.service()
        with patch.object(daemon,"_memory_index",return_value=None):
            with self.assertRaisesRegex(RuntimeError,"local memory model"):
                daemon.run(service)
        self.meet.assert_not_called()
        self.assertFalse(service.pulse.is_set())
        running,_ = self.start(service)
        service.swarm.org_shutdown.set()
        running.result(timeout=5)

    def test_external_main_registers_both_stop_signals_and_closes_pool(self):
        for sig in (signal.SIGTERM,signal.SIGINT):
            service = self.service()
            connector = SimpleNamespace(connect=Mock(return_value=service))
            handlers = {}
            def pulse():
                handlers[sig](sig,None)
            service.heartbeat = pulse
            with self.subTest(sig=sig),patch.object(studio,"cloud_worker",connector,create=True), \
                    patch.object(daemon,"configured_service") as hosted, \
                    patch.object(signal,"signal",side_effect=handlers.__setitem__), \
                    patch.object(service.pool,"close",wraps=service.pool.close) as close:
                daemon.main()
                connector.connect.assert_called_once_with()
                hosted.assert_not_called()
                self.assertTrue(service.swarm.org_shutdown.is_set())
                self.assertIsNone(service.swarm.org_index)
                close.assert_called_once_with()

    def test_vercel_does_not_start_an_external_worker(self):
        connector = SimpleNamespace(connect=Mock())
        with patch.dict(os.environ,VERCEL="1"),patch.object(daemon,"configured_service") as hosted, \
                patch.object(studio,"cloud_worker",connector,create=True):
            with self.assertRaises(SystemExit):
                daemon.main()
            hosted.assert_not_called()
            connector.connect.assert_not_called()
            self.load.assert_not_called()
            self.meet.assert_not_called()

    def test_hosted_worker_keeps_the_old_optional_index_and_needs_no_listener(self):
        service = self.service()
        service.heartbeat = service.swarm.org_shutdown.set
        with patch.dict(os.environ,VERCEL="1",STUDIO_REMOTE_WORKER=""), \
                patch.object(daemon,"_memory_index",return_value=None), \
                patch.object(service.pool,"listener") as listener:
            daemon.run(service)
            listener.assert_not_called()
        index = org_semantic.Index(Encoder())
        index.run(None,service.swarm.org_shutdown)
        self.assertEqual(index.encoder.closed,1)
