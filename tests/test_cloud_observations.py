"""Interleave scheduled and voice probes with an offline transport and registry."""
from contextlib import nullcontext
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import SkipTest, TestCase
from unittest.mock import Mock, patch

import studio

if not find_spec("psycopg") or not find_spec("cryptography"):
    raise SkipTest("Hosted worker dependencies required.")

from studio import cloud_servers as servers, org_fleet as fleet, org_store as store

NOW = 1_800_000_000
CONFIG = ("sequencer",1,dict(label="Sequencer",jobs=True))
METRICS = dict(cores=4,load100=55,disk_total_mib=65536,disk_free_mib=48000,ram_available_mib=8192)


class ProbeOrder(TestCase):
    def setUp(self):
        self.path=Path(self.enterContext(TemporaryDirectory()))/"test.db"
        store.init(self.path,NOW)
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
            fleet.sample(db,"sequencer",1,"Sequencer",NOW,METRICS,service="failed")
            fleet.watch(db,NOW+25)
        self.clock=NOW+30
        self.registry=Mock()
        self.transport=Mock()
        self.enterContext(patch.object(studio,"cloud_ssh",self.transport,create=True))
        self.enterContext(patch.object(servers,"_configs",return_value=[CONFIG]))
        self.enterContext(patch.object(servers,"time",SimpleNamespace(time=lambda:self.clock)))
        self.enterContext(patch.object(servers.vault,"_database",return_value=nullcontext((self.registry,None))))
        self.enterContext(patch.object(servers.org_runtime,"api_authorized",return_value=True))
        self.claim=self.enterContext(patch.object(servers.org_compute,"exchange",return_value={}))

    def poll(self, voice, state, during=None):
        def check(info, **options):
            self.assertEqual(options,{"timeout":8} if voice else {})
            if during:
                during()
            if state is None:
                raise ValueError("Unreachable")
            return METRICS,state,"sha256:"+"0"*64
        service=SimpleNamespace(swarm=SimpleNamespace(db_path=self.path,org_shutdown=Event()))
        with patch.object(self.transport,"call",side_effect=check):
            if voice:
                return servers.refresh(service)["refreshed"]
            servers.tick(service,Mock())

    def updates(self):
        return sum(call.args[0].startswith("UPDATE studio_resources")
                   for call in self.registry.execute.call_args_list)

    def test_standby_skips_periodic_probes_but_manual_monitoring_is_independent(self):
        with patch.object(servers.org_runtime,"api_authorized",return_value=False):
            self.poll(False,"active")
            self.assertEqual(self.updates(),0)
            self.assertEqual(self.poll(True,"active"),1)
            self.assertEqual(self.updates(),1)
            self.claim.assert_not_called()

    def test_old_probe_finishing_after_handover_cannot_change_availability(self):
        def handover():
            servers.org_runtime.api_authorized.return_value=False
        self.poll(False,"active",handover)
        self.assertEqual(self.updates(),0)
        self.claim.assert_not_called()

    def test_delayed_worker_success_cannot_close_newer_voice_failure_or_claim_work(self):
        def finish():
            self.clock=NOW+34
        def newer():
            self.clock=NOW+33
            self.assertEqual(self.poll(True,"failed",finish),1)
            self.clock=NOW+36
        self.poll(False,"active",newer)
        self.assertEqual(self.updates(),1)
        self.claim.assert_not_called()
        with store.database(self.path) as db:
            row,=db.execute("SELECT service,seen FROM org_servers")
            self.assertEqual(tuple(row),("failed",NOW+34))
            self.assertFalse(fleet.inventory(db,self.clock)[0]["available"])
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE unread").fetchone()[0],1)
        self.clock=NOW+42
        self.assertEqual(self.poll(True,"active"),1)
        with store.database(self.path) as db:
            self.assertTrue(fleet.inventory(db,self.clock)[0]["available"])
            first=db.execute("SELECT resolved_at FROM org_events WHERE kind='infrastructure' ORDER BY id").fetchone()
            self.assertEqual(first[0],self.clock)
        self.claim.assert_not_called()

    def test_same_second_old_voice_failure_cannot_withdraw_new_worker_offer(self):
        for state in ("failed",None):
            self.assertEqual(self.poll(True,state,lambda:self.poll(False,"active")),0)
            with store.database(self.path) as db:
                self.assertTrue(fleet.inventory(db,self.clock)[0]["available"])
        self.assertEqual(self.updates(),2)
        self.assertEqual(self.claim.call_count,2)

    def test_new_timeout_blocks_old_success_without_refreshing_last_seen(self):
        self.assertEqual(self.poll(True,"active"),1)
        self.clock+=3
        self.poll(False,"active",lambda:self.poll(True,None))
        self.assertEqual(self.updates(),1)
        self.claim.assert_not_called()
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT seen FROM org_servers").fetchone()[0],NOW+30)
            self.assertFalse(fleet.inventory(db,self.clock)[0]["available"])

    def test_replaced_settings_block_in_flight_and_cached_config(self):
        def replace():
            with store.database(self.path,write=True) as db:
                fleet.configure(db,"sequencer",2,"Replacement",self.clock)
        self.assertEqual(self.poll(True,"active",replace),0)
        self.assertEqual(self.poll(True,"active"),0)
        self.assertEqual(self.updates(),0)
        with store.database(self.path) as db:
            server,=fleet.inventory(db,self.clock)
            self.assertEqual((server["label"],server["available"]),("Replacement",False))

    def test_registry_revision_must_still_match_before_accepting_sample(self):
        self.registry.execute.return_value.fetchone.return_value=None
        self.registry.execute.return_value.rowcount=0
        self.poll(False,"active")
        self.claim.assert_not_called()
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT seen FROM org_servers").fetchone()[0],NOW)
