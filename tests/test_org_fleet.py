"""Durable incidents using a real local workspace, without network or worker processes."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from studio import org_delivery, org_fleet as fleet, org_store as store

NOW = 1_800_000_000


class Incidents(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "studio.db"
        store.init(self.path, NOW)
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")

    def sample(self, seconds, state, metrics=None, revision=1):
        with store.database(self.path, write=True) as db:
            fleet.sample(db, "rpc", revision, "Testnet RPC", NOW+seconds, metrics or {}, service=state)

    def watch(self, seconds):
        with store.database(self.path, write=True) as db:
            fleet.watch(db, NOW+seconds)

    def events(self, *, unread=False):
        with store.database(self.path) as db:
            return db.execute("""SELECT * FROM org_events WHERE kind='infrastructure'
                                  AND (unread OR NOT ?) ORDER BY id""", (unread,)).fetchall()

    def test_alternating_never_restarts_timer(self):
        for index in range(20):
            symptom = ("failed", "activating")[index % 2]
            self.sample(index*30, symptom)
            self.watch(index*30+1)
            events = self.events(unread=True)
            self.assertEqual(len(events), int(index != 0))
            if index:
                self.assertIn(symptom, events[0]["title"])
                self.assertEqual(events[0]["created_at"], NOW+30)
        self.sample(600, "activating")
        self.assertEqual(len(self.events()), 1)
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT since FROM org_servers").fetchone()[0], NOW)
            self.assertIn("Testnet RPC", str(org_delivery.packet(db, "engineering")))

    def test_acknowledged_incident_follows_replacement_and_restart(self):
        self.sample(0, "failed")
        self.sample(24, "activating")
        self.assertFalse(self.events())
        store.init(self.path, NOW+25)
        self.watch(25)
        original, = self.events(unread=True)
        with store.database(self.path, write=True) as db:
            packet = org_delivery.packet(db, "engineering")[0]
            org_delivery.acknowledge(db, "engineering", {"messages": packet}, "Investigating")
        self.sample(30, "failed")
        self.assertFalse(self.events(unread=True))
        with store.database(self.path, write=True) as db:
            new = store.retire(db, NOW+31, store.member(db,"engineering"), "New lead", True, owner=True)
            db.execute("UPDATE org_minds SET next_at=? WHERE id=?", (NOW+900,new))
        store.init(self.path, NOW+32)
        self.watch(32)
        self.watch(33)
        transferred, = self.events()
        self.assertEqual((transferred["peer_id"],transferred["id"],transferred["unread"]),
                         (new,original["id"],1))
        with store.database(self.path) as db:
            self.assertIn("Testnet RPC", str(org_delivery.packet(db,new)))
            self.assertLessEqual(db.execute("SELECT next_at FROM org_minds WHERE id=?", (new,)).fetchone()[0], NOW+32)

    def test_missing_is_independent_until_verified_health(self):
        self.sample(0, "failed")
        self.watch(25)
        self.watch(89)
        first, = self.events()
        self.watch(90)
        self.watch(135)
        health, stale = self.events(unread=True)
        self.assertEqual(first["id"],health["id"])
        self.assertIn("overdue",stale["title"])
        self.sample(140, "activating")
        self.assertEqual([r["id"] for r in self.events(unread=True)], [first["id"]])
        self.sample(138, "active")  # out-of-order sample
        self.sample(141, "")        # no service confirmation
        self.assertEqual([r["id"] for r in self.events(unread=True)], [first["id"]])
        self.assertFalse(any("recovered" in r["title"] for r in self.events()))
        self.sample(150, "active")
        self.watch(151)
        self.assertFalse(self.events(unread=True))
        self.assertEqual(self.events()[0]["resolved_at"], NOW+150)
        self.assertEqual(sum("recovered" in r["title"] for r in self.events()),1)
        self.sample(160, "failed")
        self.watch(184)
        self.assertFalse(self.events(unread=True))
        self.watch(185)
        second, = self.events(unread=True)
        self.assertNotEqual(first["id"], second["id"])

    def test_monitor_only_gap_and_removal(self):
        with store.database(self.path,write=True) as db:
            fleet.configure(db,"rpc",1,"Testnet RPC",NOW)
        self.watch(89)
        self.assertFalse(self.events())
        self.watch(90)
        self.watch(180)
        row, = self.events(unread=True)
        self.assertIn("overdue", row["title"])
        self.sample(200, "active")
        self.assertFalse(self.events(unread=True))
        self.assertFalse(any("recovered" in r["title"] for r in self.events()))
        self.sample(201, "failed")
        self.watch(226)
        self.watch(291)
        self.assertEqual(len(self.events(unread=True)),2)
        with store.database(self.path,write=True) as db:
            fleet.configure(db,"rpc",2,"",NOW+292)
        self.assertFalse(self.events(unread=True))

    def test_stopped_and_mixed_symptoms(self):
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=0")
        self.sample(0, "failed")
        self.sample(29, "active", {"ram_available_mib": 512})
        self.assertFalse(self.events())
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
        self.watch(30)
        first, = self.events(unread=True)
        self.assertIn("memory", first["title"])
        self.sample(40, "active", {"ram_available_mib": 2048})
        self.assertFalse(self.events(unread=True))

    def test_multiple_symptoms_require_positive_evidence_for_each_recovery(self):
        self.sample(0,"failed", {"ram_available_mib":500})
        self.watch(26)
        first, = self.events(unread=True)
        self.assertIn("memory",first["title"])
        self.assertIn("failed",first["title"])
        self.sample(30,"active", {"cores":1,"load100":200})
        store.init(self.path,NOW+40)
        self.sample(50,"active", {"cores":1,"load100":5})
        remaining, = self.events(unread=True)
        self.assertEqual(remaining["id"],first["id"])
        self.assertIn("memory",remaining["title"])
        self.assertNotIn("CPU",remaining["title"])
        self.assertNotIn("failed",remaining["title"])
        self.sample(60,"active", {"ram_available_mib":2048})
        self.assertFalse(self.events(unread=True))
        self.assertEqual(len([r for r in self.events() if "recovered" in r["title"]]), 1)

    def test_alert_changes_while_answering_do_not_create_a_stale_reply_or_lesson(self):
        from tests.test_org_runtime import OrganizationRuntime
        for stage in ("before","during"):
            with self.subTest(stage=stage):
                run=OrganizationRuntime()
                self.addCleanup(run.doCleanups)
                run.setUp()
                def observe(status):
                    with store.database(run.path,write=True) as db:
                        fleet.sample(db,"rpc",1,"Testnet RPC",run.now,{},service=status)
                observe("failed")
                run.now+=30
                observe("failed")
                run.owner_action("message",member_id="engineering",body="Is Testnet RPC still down?")
                run.tick(after=1,report="Still down.",memory="Still down.",**{stage:lambda:observe("active")})
                with store.database(run.path) as db:
                    turn, = db.execute("SELECT status,charged FROM org_turns")
                    self.assertEqual(tuple(turn),("interrupted", int(stage=="during")))
                    for table in ("org_notes","org_events"):
                        self.assertFalse(db.execute(f"SELECT 1 FROM {table} WHERE body='Still down.'").fetchone())

    def test_partial_metrics_and_prior_revision_cannot_clear(self):
        self.sample(0, "", {"cores":1, "load100":125}, revision=2)
        self.watch(25)
        self.sample(30, "", {"cores":1}, revision=2)
        self.sample(35, "", {"cores":1,"load100":4}, revision=1)
        self.watch(45)
        row, = self.events(unread=True)
        self.assertIn("CPU", row["title"])
        self.sample(50, "", {"cores":1,"load100":4}, revision=2)
        self.assertFalse(self.events(unread=True))

    def test_upgrade_keeps_observations_and_distinguishes_a_later_pending_check(self):
        self.sample(0,"active")
        with store.database(self.path,write=True) as db:
            db.execute("ALTER TABLE org_server_observations DROP COLUMN sampled")
            first=fleet.begin_probe(db,"rpc",1)
            self.assertTrue(fleet.sample(db,"rpc",1,"RPC",NOW+2,{},service="active",probe=first))
            later=fleet.begin_probe(db,"rpc",1)
            self.assertGreater(later,first)
            row=db.execute("SELECT generation,sampled FROM org_server_observations WHERE slot='rpc'").fetchone()
            self.assertEqual(tuple(row),(later,first))

    def test_delayed_report_cannot_backdate_recovery_or_revive_removed_slot(self):
        self.sample(0, "failed")
        self.watch(25)
        self.watch(150)
        initial = [row["id"] for row in self.events(unread=True)]
        self.assertEqual(len(initial), 2)
        with store.database(self.path,write=True) as db:
            db.execute("DROP TABLE IF EXISTS org_server_observations")  # upgrade with both notices open
        store.init(self.path,NOW+150)
        self.sample(40, "active")
        self.watch(41)
        self.assertEqual([row["id"] for row in self.events(unread=True)],initial)
        self.sample(151, "active")
        self.assertFalse(self.events(unread=True))
        with store.database(self.path,write=True) as db:
            fleet.configure(db,"rpc",2,"",NOW+152)
        store.init(self.path,NOW+153)
        self.sample(154, "active")
        with store.database(self.path,write=True) as db:
            self.assertIsNone(fleet.begin_probe(db,"rpc",1))
            self.assertFalse(fleet.inventory(db,NOW+154))
            fleet.configure(db,"rpc",3,"Replacement",NOW+155)
        self.sample(156, "active", revision=3)
        with store.database(self.path) as db:
            self.assertEqual(fleet.inventory(db,NOW+156)[0]["label"],"Replacement")

    def test_upgrade_retains_legacy_overdue_and_last_failure(self):
        self.sample(0, "failed")
        with store.database(self.path,write=True) as db:
            old = store.event(db,NOW+90,"infrastructure","infrastructure",
                              "Testnet RPC · Capacity report overdue",peer="engineering",notify=True)
            db.execute("ALTER TABLE org_servers DROP COLUMN missing_notice")
            db.execute("ALTER TABLE org_servers ADD COLUMN attempted INTEGER DEFAULT 0")
            db.execute("UPDATE org_servers SET notice=?,issue='Capacity report overdue',since=?,attempted=?",
                       (old,NOW+90,NOW+100))
        self.watch(120)
        self.watch(121)
        overdue, service = self.events(unread=True)
        self.assertEqual(overdue["id"],old)
        self.assertIn("failed",service["title"])
        with store.database(self.path) as db:
            server, = fleet.inventory(db,NOW+121)
            self.assertEqual(server["unhealthy_since"],NOW)
            self.assertEqual(server["issue"],"Capacity report overdue")
            self.assertEqual(server["last_problem"],"Monitored service failed")
            self.assertEqual(db.execute("SELECT attempted FROM org_servers").fetchone()[0], NOW+100)
        self.sample(130,"activating")
        self.assertEqual([row["id"] for row in self.events(unread=True)], [service["id"]])

    def test_both_open_alerts_follow_new_lead_after_stopped_restart(self):
        self.sample(0, "failed")
        self.watch(25)
        self.watch(90)
        initial = [row["id"] for row in self.events(unread=True)]
        self.assertEqual(len(initial),2)
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=0")
            new = store.retire(db, NOW+95, store.member(db,"engineering"), "New lead", True, owner=True)
        store.init(self.path,NOW+100)
        self.watch(110)
        self.assertFalse(self.events(unread=True))
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
        self.watch(111)
        self.watch(112)
        alerts = self.events(unread=True)
        self.assertEqual([(row["id"],row["peer_id"]) for row in alerts],[(key,new) for key in initial])
        self.sample(113,"active")
        self.assertFalse(self.events(unread=True))
