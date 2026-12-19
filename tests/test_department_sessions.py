"""Managed spend for departments named after the workspace was created."""
from unittest import TestCase

from studio import cloud_sessions, org_sessions, org_store as store
from tests import test_session_budgets as budgets


FIELD = "Investigación 北"
LAB = "Lab & QA"


class DepartmentLimits(TestCase):
    def setUp(self):
        self.t = t = budgets.TeamLimits()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.f = t.f

    def rename(self, before, after):
        self.f.update("UPDATE org_members SET sector=? WHERE sector=?", after, before)

    def approve(self, caps, daily=100, revision=None):
        if revision is None:
            revision = self.t.overview()["department_revision"]
        return self.t.configure(daily, team_caps=caps, department_revision=revision)

    def independent(self, *actors):
        from studio import org_arrivals
        with self.t.db() as db:
            org_arrivals.install(db)
            db.executemany("""INSERT INTO org_arrivals(state,member,reference,identity,invite_hash,expires)
                VALUES('placed',?,?,?,'fixture',?)""", [(a,a,a,self.f.now+500) for a in actors])

    def test_new_department_needs_a_limit_even_with_available_shared_funds(self):
        t = self.t
        self.assertNotIn("department_revision", t.configure(team_caps={"engineering":40}))
        old = t.offer("rpc")
        self.rename("engineering", FIELD)
        self.assertFalse(t.offer("rpc"))
        with self.assertRaises(store.Conflict):
            t.stage(ctx=old)
        plan = t.overview()
        self.assertEqual(plan["team_caps"], {"engineering":40})
        self.assertEqual(set(plan["teams"]), {*org_sessions.TEAMS, FIELD})
        self.assertTrue(plan["teams"][FIELD]["can_set"])
        self.assertEqual(plan["teams"][FIELD]["remaining"], 0)
        self.assertEqual(plan["teams"]["marketing"]["remaining"], 100)
        with self.assertRaises(store.Conflict):
            t.configure(team_caps={FIELD:10})
        for name, cents in ((LAB,10),(FIELD.upper(),10),(FIELD,101),(FIELD,True),(FIELD,1.5)):
            with self.subTest(name=name,cents=cents), self.assertRaises(ValueError):
                self.approve({name:cents})
        self.assertEqual(t.overview()["revision"], plan["revision"])
        self.approve({FIELD:0})
        self.assertFalse(t.offer("rpc"))
        caps = {FIELD:30, "studio":10}
        self.assertEqual(self.approve(caps)["team_caps"], caps)
        self.assertEqual(t.offer("rpc")["session_offer"]["remaining_cents"], 30)
        self.assertEqual(t.offer("coordinator")["session_offer"]["remaining_cents"], 10)
        t.stage()
        self.assertEqual(t.offer("operations")["session_offer"]["remaining_cents"], 10)
        self.assertEqual(t.offer("marketing")["session_offer"]["remaining_cents"], 80)

    def test_coordinator_can_plan_and_reassign_without_creating_or_resetting_limits(self):
        from studio import org_formation, org_team_plan
        from tests import test_org_formation as chart
        t = self.t

        def move(before, after):
            with t.db() as db:
                packet = org_formation.packet(db, "", self.f.now, reorganize=True)
                rows = list(chart.current(packet).values())
                for row in rows:
                    if row["sector"] == before:
                        row["sector"] = after
                org_formation.apply(db, "", self.f.now, dict(placements=rows), reorganize=True)

        t.configure(team_caps={"engineering":10})
        with t.db() as db:
            org_team_plan.replace(db, [dict(name=FIELD, purpose="Test new prototypes.")])
        self.assertNotIn(FIELD, t.overview()["teams"])
        move("engineering", FIELD)
        self.assertFalse(t.offer("rpc"))
        self.approve({FIELD:40})
        t.stage()
        move("marketing", LAB)
        self.assertFalse(t.offer("marketing"))
        self.assertEqual(t.offer("operations")["session_offer"]["remaining_cents"], 20)
        self.assertTrue(t.tick())
        self.assertEqual(len(t.requests), 1)

    def test_original_charge_stays_with_the_department_after_move_and_restart(self):
        t = self.t
        self.rename("engineering", FIELD)
        self.approve({FIELD:55}, daily=70)
        t.stage()
        self.assertTrue(t.tick())
        t.remote.status = "failed"
        t.remote.spend_control.consumed = 25
        t.tick()
        self.rename(FIELD, LAB)
        self.f.restart()
        plan = t.overview()
        self.assertEqual(plan["team_caps"], {FIELD:55})
        historical = plan["teams"][FIELD]
        self.assertEqual(historical["models"][t.model]["reported"], 25)
        self.assertEqual(historical["reserved"], 25)
        self.assertFalse(historical["can_set"])
        self.assertTrue(historical["stale"])
        self.assertFalse(t.offer("operations"))
        self.assertEqual(plan["teams"][LAB]["reserved"], 0)
        with self.assertRaises(ValueError):
            self.approve({FIELD:55})
        approved = self.approve({LAB:65}, daily=70)
        self.assertEqual(approved["teams"][FIELD]["reserved"], 25)
        self.assertEqual(t.offer("operations")["session_offer"]["remaining_cents"], 45)
        self.f.now += store.DAY
        self.assertNotIn(FIELD, t.overview()["teams"])
        self.assertEqual(t.offer("operations")["session_offer"]["remaining_cents"], 65)

    def test_replacing_a_lead_during_review_needs_a_new_confirmation(self):
        self.rename("engineering", FIELD)
        old = self.t.overview()
        self.rename(FIELD, LAB)
        self.rename("marketing", FIELD)
        with self.assertRaises(store.Conflict):
            self.approve({FIELD:40}, revision=old["department_revision"])
        self.assertEqual(self.t.overview()["revision"], old["revision"])
        self.approve({FIELD:40})
        self.assertFalse(self.t.offer("rpc"))
        self.assertEqual(self.t.offer("marketing")["session_offer"]["remaining_cents"], 40)

    def test_departure_and_return_cannot_restore_an_old_grant_even_during_launch(self):
        t = self.t
        self.rename("engineering", FIELD)
        old = self.approve({FIELD:60})
        prior = t.offer("operations")
        t.stage()
        job = cloud_sessions._claim(self.f.swarm, lambda:self.f.now)
        self.assertIsNotNone(job)
        self.rename(FIELD, LAB)
        self.rename(LAB, FIELD)
        self.assertFalse(cloud_sessions._begin(t.service, job, lambda:self.f.now))
        self.f.restart()
        current = t.overview()
        self.assertEqual(current["team_caps"], old["team_caps"])
        self.assertTrue(current["teams"][FIELD]["stale"])
        self.assertEqual(current["teams"][FIELD]["remaining"], 0)
        self.assertFalse(t.offer("rpc"))
        with self.assertRaises(store.Conflict):
            t.stage("operations", ctx=prior)
        with self.assertRaises(store.Conflict):
            self.approve({FIELD:60}, revision=old["department_revision"])
        self.approve({FIELD:60})
        self.assertEqual(t.offer("rpc")["session_offer"]["remaining_cents"], 60)
        self.assertFalse(t.requests)

    def test_independent_members_cannot_use_a_managed_team_cap(self):
        t = self.t
        self.rename("engineering", FIELD)
        self.approve({FIELD:60})
        t.stage()
        self.independent("rpc", "marketing")
        self.assertFalse(t.tick())
        self.assertFalse(t.offer("rpc"))
        self.assertFalse(t.offer("marketing"))
        self.assertFalse(t.requests)
        self.assertEqual(t.offer("operations")["session_offer"]["remaining_cents"], 60)
        with t.db() as db:
            rest = [actor for actor, in db.execute(
                "SELECT id FROM org_members WHERE sector=? AND id!='rpc'", (FIELD,))]
        self.independent(*rest)
        self.assertFalse(t.overview()["teams"][FIELD]["can_set"])
        with self.assertRaises(ValueError):
            self.approve({FIELD:60})

    def test_new_external_binding_prevents_steering_without_refunding_a_live_task(self):
        from studio import org_steering
        t = self.t
        self.rename("engineering", FIELD)
        self.approve({FIELD:50})
        t.stage()
        self.assertTrue(t.tick())
        with t.db() as db:
            self.assertTrue(org_steering.active(db,self.f.now,"rpc"))
        self.independent("rpc")
        with t.db() as db:
            self.assertFalse(org_steering.active(db,self.f.now,"rpc"))
        self.assertTrue(t.tick())
        self.assertEqual(t.events, ["agent.session.input.cancel"])
        self.assertEqual(t.overview()["teams"][FIELD]["reserved"], 20)
        self.assertEqual(len(t.requests), 1)

    def test_corrupt_or_unbound_cap_fails_closed_and_owner_can_correct_it(self):
        t = self.t
        self.rename("engineering", FIELD)
        self.approve({FIELD:60})
        t.stage()
        for raw in ("broken", "[]", store.compact({FIELD:60}), store.compact({FIELD:[60,"bad"]}),
                    store.compact({FIELD:[True,"0"*64]})):
            with self.subTest(raw=raw):
                self.f.update("UPDATE org_session_policy SET team_caps=?", raw)
                self.assertEqual(t.overview()["teams"][FIELD]["reserved"], 20)
                self.assertFalse(t.offer("operations"))
                self.assertFalse(t.offer("marketing"))
        self.assertFalse(t.tick())
        self.assertFalse(t.requests)
        self.assertEqual(self.approve({FIELD:40})["teams"][FIELD]["remaining"], 40)

    def test_legacy_allowance_rolls_forward_without_funding_a_new_department(self):
        t = self.t
        t.configure()
        t.stage()
        self.rename("marketing", LAB)
        with t.db() as db:
            db.execute("ALTER TABLE org_session_policy DROP COLUMN team_caps")
            for _ in range(2):
                view = org_sessions.overview(db, self.f.now)
                self.assertEqual(view["teams"][LAB]["remaining"], 0)
                self.assertEqual(view["teams"]["engineering"]["remaining"], 80)
                org_sessions.install(db)
        self.assertFalse(t.offer("marketing"))
        self.assertTrue(t.tick())
        self.assertEqual(len(t.requests), 1)


class DepartmentPortal(TestCase):
    def test_overview_before_workspace_initialization_is_read_only(self):
        db = store.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("PRAGMA query_only=ON")
        plan = org_sessions.overview(db, 0)
        self.assertEqual(plan["daily"], 0)
        self.assertEqual(set(plan["teams"]), set(org_sessions.TEAMS))

    def test_http_confirmation_tracks_current_lead_and_plain_unicode_keys(self):
        from tests import test_cloud_portal_requests as portal
        p = portal.PortalRequests()
        self.addCleanup(p.doCleanups)
        p.setUp()
        path = p.service.swarm.db_path
        long_name = "北"*60
        with store.database(path, write=True) as db:
            db.executemany("UPDATE org_members SET sector=? WHERE sector=?",
                           [(long_name, "marketing"), ("__proto__", "engineering")])
            before = org_sessions.overview(db, 0)
        data = dict(p.allow, team_caps={long_name:0, "__proto__":120},
                    department_revision=before["department_revision"])
        p.post("sessions", dict(data, department_revision="outdated"), 409)
        p.post("sessions", dict(data, team_caps={long_name:True}), 400)
        saved = p.post("sessions", data)
        self.assertEqual(saved["team_caps"], data["team_caps"])
        self.assertEqual(saved["teams"][long_name]["remaining"], 0)
        self.assertEqual(saved["teams"]["__proto__"]["remaining"], 120)
        with store.database(path, write=True) as db:
            db.executemany("UPDATE org_members SET sector=? WHERE sector=?",
                           [(LAB,long_name), (long_name,"__proto__"), ("__proto__",LAB)])
            after = org_sessions.overview(db, 0)
        self.assertTrue(after["teams"]["__proto__"]["stale"])
        self.assertEqual(after["teams"]["__proto__"]["remaining"], 0)
        p.post("sessions", dict(data, revision=saved["revision"]), 409)
        stop = p.post("sessions", dict(daily=0, revision=saved["revision"]))
        self.assertFalse(stop["daily"])
