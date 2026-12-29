"""Durable incidents using a real local workspace, without network or worker processes."""
from unittest import TestCase

from studio import org_delivery, org_fleet as fleet, org_roster, org_store as store
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace
from tests.native_pg_metrics import trace_statements

NOW = 1_800_000_000


class Incidents(TestCase):
    def setUp(self):
        self.path=seeded_roster.init(self,NOW)
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")

    def restart(self):
        previous=self.path
        self.path=reopen_workspace(self,previous)
        previous.pool.close()

    def replace_coordinator(self, db, now):
        # Model the public reporting-tree transition from accepted succession.
        # The signed founder lifecycle itself has independent native coverage.
        old = org_roster.coordinator(db)
        new = "new-coordinator"
        db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id=%s",(now,old))
        db.execute(org_roster._INSERT,(new,None,"studio","coordinator","New lead",
                                     "Coordinator","Global","","",now))
        db.execute("INSERT INTO org_minds(id) VALUES(%s)",(new,))
        db.execute("UPDATE org_members SET parent_id=%s WHERE parent_id=%s AND active=1",(new,old))
        self.assertEqual(org_roster.coordinator(db),new)
        return new

    def sample(self, seconds, state, metrics=None, revision=1):
        with store.database(self.path, write=True) as db:
            fleet.sample(db, "rpc", revision, "Testnet RPC", NOW+seconds, metrics or {}, service=state)

    def watch(self, seconds):
        with store.database(self.path, write=True) as db:
            fleet.watch(db, NOW+seconds)

    def events(self, *, unread=False):
        with store.database(self.path) as db:
            return db.execute("""SELECT * FROM org_events WHERE kind='infrastructure'
                                  AND (unread=1 OR NOT %s::boolean) ORDER BY id""", (unread,)).fetchall()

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
            self.assertIn("Testnet RPC",str(db.execute("SELECT title FROM org_events WHERE kind='infrastructure' AND peer_id=%s AND unread=1",("coordinator",)).fetchone()[0]))

    def test_acknowledged_incident_follows_replacement_and_restart(self):
        self.sample(0, "failed")
        self.sample(24, "activating")
        self.assertFalse(self.events())
        self.restart()
        self.watch(25)
        original, = self.events(unread=True)
        with store.database(self.path, write=True) as db:
            packet=dict(original)
            self.assertEqual(packet["peer_id"],"coordinator")
            org_delivery.acknowledge(db,"coordinator",packet,NOW+25)
        self.sample(30, "failed")
        self.assertFalse(self.events(unread=True))
        with store.database(self.path, write=True) as db:
            # Replacing a department does not move the incident or wake someone else.
            store.retire(db, NOW+31, store.member(db,"engineering"), "New manager", True, owner=True)
        self.watch(31)
        same, = self.events()
        self.assertEqual((same["peer_id"],same["id"],same["unread"]),("coordinator",original["id"],0))
        with store.database(self.path, write=True) as db:
            new = self.replace_coordinator(db,NOW+31)
            db.execute("UPDATE org_minds SET next_at=%s WHERE id=%s", (NOW+900,new))
        self.restart()
        self.watch(32)
        self.watch(33)
        transferred, = self.events()
        self.assertEqual((transferred["peer_id"],transferred["id"],transferred["unread"]),
                         (new,original["id"],1))
        with store.database(self.path) as db:
            self.assertIn("Testnet RPC",db.execute("SELECT title FROM org_events WHERE id=%s AND peer_id=%s AND unread=1",(original["id"],new)).fetchone()[0])
            self.assertLessEqual(db.execute("SELECT next_at FROM org_minds WHERE id=%s", (new,)).fetchone()[0], NOW+32)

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
        self.restart()
        self.sample(50,"active", {"cores":1,"load100":5})
        remaining, = self.events(unread=True)
        self.assertEqual(remaining["id"],first["id"])
        self.assertIn("memory",remaining["title"])
        self.assertNotIn("CPU",remaining["title"])
        self.assertNotIn("failed",remaining["title"])
        self.sample(60,"active", {"ram_available_mib":2048})
        self.assertFalse(self.events(unread=True))
        self.assertEqual(len([r for r in self.events() if "recovered" in r["title"]]), 1)

    def test_recovered_incident_does_not_dispatch_a_hosted_reply_or_lesson(self):
        self.sample(0,"failed")
        self.watch(30)
        original,=self.events(unread=True)
        with store.database(self.path,write=True) as db:
            store.event(db,NOW+31,"owner","message","Question","Is Testnet RPC still down?",
                        peer="coordinator",notify=True)
        self.sample(32,"active")
        self.assertFalse(self.events(unread=True))
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT resolved_at FROM org_events WHERE id=%s",
                                        (original["id"],)).fetchone()[0],NOW+32)
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE body='Still down.'").fetchone())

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

    def test_reopen_keeps_observations_and_distinguishes_a_later_pending_check(self):
        self.sample(0,"active")
        self.restart()
        with store.database(self.path,write=True) as db:
            with trace_statements() as queries:
                first=fleet.begin_probe(db,"rpc",1)
                self.assertTrue(fleet.sample(db,"rpc",1,"RPC",NOW+2,{},service="active",probe=first))
                later=fleet.begin_probe(db,"rpc",1)
            self.assertFalse(any(q.lstrip().upper().startswith(("CREATE","ALTER","DROP")) for q in queries),queries)
            self.assertGreater(later,first)
            row=db.execute("SELECT generation,sampled FROM org_server_observations WHERE slot='rpc'").fetchone()
            self.assertEqual(tuple(row),(later,first))

    def test_delayed_report_cannot_backdate_recovery_or_revive_removed_slot(self):
        self.sample(0, "failed")
        self.watch(25)
        self.watch(150)
        initial = [row["id"] for row in self.events(unread=True)]
        self.assertEqual(len(initial), 2)
        self.restart()
        self.sample(40, "active")
        self.watch(41)
        self.assertEqual([row["id"] for row in self.events(unread=True)],initial)
        self.sample(151, "active")
        self.assertFalse(self.events(unread=True))
        with store.database(self.path,write=True) as db:
            fleet.configure(db,"rpc",2,"",NOW+152)
        self.restart()
        self.sample(154, "active")
        with store.database(self.path,write=True) as db:
            self.assertIsNone(fleet.begin_probe(db,"rpc",1))
            self.assertFalse(fleet.inventory(db,NOW+154))
            fleet.configure(db,"rpc",3,"Replacement",NOW+155)
        self.sample(156, "active", revision=3)
        with store.database(self.path) as db:
            self.assertEqual(fleet.inventory(db,NOW+156)[0]["label"],"Replacement")

    def test_reopen_retains_overdue_and_last_failure(self):
        self.sample(0, "failed")
        self.watch(90)
        service, overdue = self.events(unread=True)
        self.assertIn("overdue",overdue["title"])
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_servers SET attempted=%s", (NOW+100,))
        self.restart()
        self.watch(120)
        self.watch(121)
        self.assertEqual([r["id"] for r in self.events(unread=True)], [service["id"], overdue["id"]])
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
            new = self.replace_coordinator(db,NOW+95)
            db.execute("UPDATE org_minds SET next_at=%s WHERE id=%s",(NOW+900,new))
        self.restart()
        self.watch(110)
        # A paused workspace keeps the old incident records without waking the successor.
        self.assertEqual([(row["id"],row["peer_id"]) for row in self.events(unread=True)],
                         [(key,"coordinator") for key in initial])
        with store.database(self.path,write=True) as db:
            self.assertEqual(db.execute("SELECT next_at FROM org_minds WHERE id=%s",(new,)).fetchone()[0],NOW+900)
            db.execute("UPDATE org_control SET enabled=1")
        self.watch(111)
        self.watch(112)
        alerts = self.events(unread=True)
        self.assertEqual([(row["id"],row["peer_id"]) for row in alerts],[(key,new) for key in initial])
        with store.database(self.path) as db:
            self.assertLessEqual(db.execute("SELECT next_at FROM org_minds WHERE id=%s",(new,)).fetchone()[0],NOW+111)
        self.sample(113,"active")
        self.assertFalse(self.events(unread=True))
