"""Durable incidents using a real local workspace, without network or worker processes."""
from unittest import TestCase

from studio import org_fleet as fleet, org_roster, org_store as store
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace
from tests.native_pg_metrics import trace_statements

NOW = 1_800_000_000


class Incidents(TestCase):
    def setUp(self):
        self.path=seeded_roster.init(self,NOW)

    def tearDown(self):
        with store.database(self.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE kind='infrastructure'").fetchone())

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

    def status(self, seconds):
        with store.database(self.path) as db:
            server, = fleet.inventory(db, NOW+seconds)
            return server

    def test_alternating_never_restarts_timer(self):
        for index in range(20):
            symptom = ("failed", "activating")[index % 2]
            self.sample(index*30, symptom)
            self.watch(index*30+1)
            status = self.status(index*30+1)
            self.assertIn(symptom, status["issue"])
            self.assertEqual(status["unhealthy_since"], NOW)

    def test_monitoring_survives_replacement_and_restart(self):
        self.sample(0, "failed")
        self.watch(30)
        with store.database(self.path,write=True) as db:
            self.replace_coordinator(db,NOW+31)
        self.restart()
        self.watch(100)
        stale=self.status(100)
        self.assertEqual(stale["last_problem"],"Monitored service failed")
        self.assertEqual(stale["unhealthy_since"],NOW)
        self.sample(101,"active")
        self.assertFalse(self.status(101)["issue"])

    def test_missing_is_independent_until_verified_health(self):
        self.sample(0, "failed")
        self.watch(25)
        self.watch(89)
        self.assertIn("failed",self.status(89)["issue"])
        self.watch(90)
        self.watch(135)
        self.assertIn("overdue",self.status(135)["issue"])
        self.assertIn("failed",self.status(135)["last_problem"])
        self.sample(140, "activating")
        self.assertEqual(self.status(140)["issue"],"Monitored service activating")
        self.sample(138, "active")  # out-of-order sample
        self.assertIn("activating",self.status(140)["issue"])
        self.sample(141, "")        # no service confirmation
        self.assertIn("unknown",self.status(141)["issue"])
        self.assertEqual(self.status(141)["unhealthy_since"],NOW)
        self.sample(150, "active")
        self.watch(151)
        self.assertFalse(self.status(151)["issue"])
        self.assertNotIn("unhealthy_since",self.status(151))
        self.sample(160, "failed")
        self.assertEqual(self.status(160)["unhealthy_since"],NOW+160)

    def test_monitor_only_gap_and_removal(self):
        with store.database(self.path,write=True) as db:
            fleet.configure(db,"rpc",1,"Testnet RPC",NOW)
        self.watch(89)
        self.assertFalse(self.status(89)["issue"])
        self.watch(90)
        self.watch(180)
        self.assertIn("overdue", self.status(180)["issue"])
        self.sample(200, "active")
        self.assertFalse(self.status(200)["issue"])
        self.sample(201, "failed")
        self.watch(291)
        self.assertIn("failed",self.status(291)["last_problem"])
        with store.database(self.path,write=True) as db:
            fleet.configure(db,"rpc",2,"",NOW+292)
            self.assertFalse(fleet.inventory(db,NOW+292))

    def test_multiple_symptoms_require_positive_evidence_for_each_recovery(self):
        self.sample(0,"failed", {"ram_available_mib":500})
        self.watch(26)
        first = self.status(26)
        self.assertIn("memory",first["issue"])
        self.assertIn("failed",first["issue"])
        self.sample(30,"active", {"cores":1,"load100":200})
        self.assertIn("CPU",self.status(30)["issue"])
        self.restart()
        self.sample(50,"active", {"cores":1,"load100":5})
        remaining = self.status(50)
        self.assertEqual(remaining["unhealthy_since"],first["unhealthy_since"])
        self.assertIn("memory",remaining["issue"])
        self.assertNotIn("CPU",remaining["issue"])
        self.assertNotIn("failed",remaining["issue"])
        self.sample(60,"active", {"ram_available_mib":2048})
        self.assertFalse(self.status(60)["issue"])

    def test_recovered_incident_does_not_dispatch_a_hosted_reply_or_lesson(self):
        self.sample(0,"failed")
        self.watch(30)
        with store.database(self.path,write=True) as db:
            question=store.event(db,NOW+31,"owner","message","Question","Is Testnet RPC still down?",
                        peer="coordinator",notify=True)
        self.sample(32,"active")
        self.assertFalse(self.status(32)["issue"])
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE id=%s",
                                        (question,)).fetchone()[0],1)
            self.assertFalse(db.table_exists("org_turns"))
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE body='Still down.'").fetchone())

    def test_partial_metrics_and_prior_revision_cannot_clear(self):
        self.sample(0, "", {"cores":1, "load100":125}, revision=2)
        self.watch(25)
        self.sample(30, "", {"cores":1}, revision=2)
        self.sample(35, "", {"cores":1,"load100":4}, revision=1)
        self.watch(45)
        self.assertIn("CPU", self.status(45)["issue"])
        self.sample(50, "", {"cores":1,"load100":4}, revision=2)
        self.assertFalse(self.status(50)["issue"])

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
        initial = self.status(150)
        self.assertIn("failed",initial["last_problem"])
        self.restart()
        self.sample(40, "active")
        self.watch(41)
        self.assertEqual(self.status(150),initial)
        self.sample(151, "active")
        self.assertFalse(self.status(151)["issue"])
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
        initial = self.status(90)
        self.assertIn("overdue",initial["issue"])
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_servers SET attempted=%s", (NOW+100,))
        self.restart()
        self.watch(120)
        self.watch(121)
        self.assertEqual(self.status(121),initial)
        with store.database(self.path) as db:
            server, = fleet.inventory(db,NOW+121)
            self.assertEqual(server["unhealthy_since"],NOW)
            self.assertEqual(server["issue"],"Capacity report overdue")
            self.assertEqual(server["last_problem"],"Monitored service failed")
            self.assertEqual(db.execute("SELECT attempted FROM org_servers").fetchone()[0], NOW+100)
        self.sample(130,"activating")
        self.assertIn("activating",self.status(130)["issue"])
        self.assertEqual(self.status(130)["unhealthy_since"],NOW)
