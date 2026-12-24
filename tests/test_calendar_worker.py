"""Neutral paired scheduler: fixtures never connect to a model or live service."""
from concurrent.futures import Future,ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,patch

from studio import cloud_daemon as daemon,cloud_email_invites,cloud_mail,cloud_readings,cloud_servers
from studio import cloud_service_authority as authority,org_store as store


class CalendarWorker(TestCase):
    def setUp(self):
        for path in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            guard=self.enterContext(patch(path,side_effect=AssertionError("Offline only")))
            self.addCleanup(guard.assert_not_called)
        self.now=1770000000
        self.path=Path(self.enterContext(TemporaryDirectory()))/"workspace.db"
        store.init(self.path,self.now)
        self.reads=[]
        self.swarm=SimpleNamespace(db_path=SimpleNamespace(org_database=self.open),
                                   org_shutdown=Event(),org_server_capacity=lambda:1,
                                   org_api_request=Mock(side_effect=AssertionError("No hosted call")),
                                   org_deployment="fixture")
        self.addCleanup(self.swarm.org_api_request.assert_not_called)
        self.service=SimpleNamespace(swarm=self.swarm,heartbeat=Mock())
        self.calendar=Mock()
        self.service.calendar_reader=SimpleNamespace(tick=self.calendar)
        self.enterContext(patch.object(daemon,"time",SimpleNamespace(time=lambda:self.now,monotonic=lambda:self.now)))
        self.servers=self.enterContext(patch.object(cloud_servers,"tick"))
        self.readings=self.enterContext(patch.object(cloud_readings,"tick"))
        self.readings_on=self.enterContext(patch.object(cloud_readings,"enabled",return_value=False))
        self.mail=self.enterContext(patch.object(cloud_mail,"tick"))
        self.mail_due=self.enterContext(patch.object(cloud_mail,"pending",return_value=False))
        self.invite=self.enterContext(patch.object(cloud_email_invites,"tick"))
        self.invite_due=self.enterContext(patch.object(cloud_email_invites,"due",return_value=False))

    @contextmanager
    def open(self,write=False):
        self.reads.append(write)
        with store.database(self.path,write=write) as db:
            if not write:db.execute("PRAGMA query_only=ON")
            yield db

    def cycles(self,count,*,blocked=None,failures=0):
        pending=[];blocked_calls=[];errors=[]
        class Workers(ThreadPoolExecutor):
            def submit(self,fn,*args,**kwargs):
                if fn is blocked:
                    blocked_calls.append(fn)
                    return Future()
                result=super().submit(fn,*args,**kwargs)
                pending.append(result)
                return result
        def advance(stop,*args):
            nonlocal count
            for f in pending:
                if e:=f.exception(timeout=5):errors.append(e)
            pending.clear();count-=1;self.now+=5
            if not count:stop.set()
        self.swarm.org_shutdown.clear()
        with patch.object(daemon,"ThreadPoolExecutor",Workers),patch.object(daemon,"_wait",side_effect=advance):
            daemon._schedule(self.service,5,30)
        self.assertEqual(len(errors),failures,errors)
        return len(blocked_calls)

    def test_calendar_and_monitor_only_on_heartbeat_no_extra_workspace_reads(self):
        self.cycles(7)
        self.assertEqual(self.reads,[False]*7)
        self.assertEqual(self.service.heartbeat.call_count,2)
        self.assertEqual(self.calendar.call_count,2)
        self.assertEqual(self.servers.call_count,2)
        self.mail.assert_not_called();self.invite.assert_not_called();self.readings.assert_not_called()

    def test_calendar_optional_without_suppressing_services(self):
        self.service.calendar_reader=None
        self.mail_due.return_value=True
        self.cycles(2)
        self.calendar.assert_not_called()
        self.assertEqual(self.mail.call_count,2)
        self.servers.assert_called_once()

    def test_legacy_enabled_without_model_does_not_block_calendar_or_signed_lanes(self):
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1,budget=1")
        self.mail_due.return_value=True
        self.invite_due.return_value=True
        self.readings_on.return_value=True
        self.cycles(7)
        self.assertEqual((self.calendar.call_count,self.servers.call_count,self.readings.call_count),(2,2,2))
        self.assertEqual((self.mail.call_count,self.invite.call_count),(7,7))

    def test_slow_calendar_does_not_overlap_or_block_other_monitors(self):
        self.assertEqual(self.cycles(13,blocked=self.calendar),1)
        self.assertEqual(self.service.heartbeat.call_count,3)
        self.assertEqual(self.servers.call_count,3)

    def test_failed_queue_hint_does_not_block_other_lanes(self):
        self.mail_due.side_effect=RuntimeError("private diagnostics")
        self.invite_due.return_value=True
        with self.assertLogs(daemon.LOG,level="ERROR") as logs:
            self.cycles(2)
        self.assertNotIn("private diagnostics",str(logs.output))
        self.assertEqual(self.mail.call_count,2)
        self.assertEqual(self.invite.call_count,2)
        self.calendar.assert_called_once()

    def test_calendar_failure_waits_until_next_heartbeat(self):
        self.calendar.side_effect=[RuntimeError("private details"),False]
        with self.assertLogs(daemon.LOG,level="ERROR") as logs:
            self.cycles(7,failures=1)
        self.assertNotIn("private details",str(logs.output))
        self.assertEqual(self.calendar.call_count,2)
        self.assertEqual(self.service.heartbeat.call_count,2)

    def test_legacy_reconciliation_gate_is_not_a_sending_authority(self):
        with store.database(self.path,write=True) as db:
            self.assertTrue(authority.maintenance_allowed(db,self.swarm))
            db.execute("UPDATE org_control SET enabled=1,epoch=3")
            self.assertFalse(authority.maintenance_allowed(db,self.swarm))
            self.assertFalse(authority.maintenance_allowed(db,self.swarm,epoch=3))
            self.assertTrue(authority.maintenance_allowed(db,self.swarm,epoch=2))
            self.swarm.org_shutdown.set()
            self.assertFalse(authority.maintenance_allowed(db,self.swarm,epoch=2))
