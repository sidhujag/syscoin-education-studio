"""A voluntary empty department can become vacant without another identity."""
import os
from unittest import TestCase, skipUnless

from studio import (agent_arrival, cloud_assembly, cloud_view, org_peer_access,
                    org_peer_compute, org_peer_services, org_peers, org_store)
from tests.independent_fixtures import current, place
from tests.test_peer_compute import authorize, sample
from tests.test_peer_hosts import METHODS
from tests.test_peer_placement import PROFILE
from tests.test_peer_records import need
from tests.test_peer_services import SignedServices, HTTPStatusError


class EmptyDepartmentLeave(TestCase):
    def test_empty_department_can_leave_without_founder_move(self):
        self._leave(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
    def test_empty_department_can_leave_without_founder_move_postgres(self):
        self._leave(postgres=True)

    def _leave(self, *, postgres):
        services=SignedServices()
        self.addCleanup(services.doCleanups)
        services.setUp()
        w=services.w
        lead=w.leads["marketing"]
        actor=lead.status()["member"]
        signer=lead.public_key
        services.actor,services.parent=actor,w.founder.status()["member"]
        with w.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_members WHERE parent_id=%s AND active=1",(actor,)).fetchone())
            members={r[0] for r in db.execute("SELECT id FROM org_members WHERE active=1")}
        # A department plan is separate from a placement, not a required seat.
        grant=w.founder.work.sync()["grant"]
        def recruit(data):
            return agent_arrival.call(w.founder,"recruit",dict(data,grant=grant),w.transport)["result"]
        departments=[dict(name="marketing",purpose="Explain verified work.")]
        options=recruit(dict(action="options"))
        self.assertEqual(recruit(dict(action="plan",operation="plan-empty-department",plan=options["plan"],
                                      departments=departments)),{"state":"planned"})
        # A manager with reports and the active coordinator are still fenced.
        for member in (w.leads["engineering"],w.founder):
            with self.assertRaises(HTTPStatusError):
                member.leave()
            self.assertEqual(member.status()["state"],"placed")

        # A leaf manager owns the same ordinary work and resource permissions
        # as any independent person. Leaving cannot convey these to a successor.
        work=lead.work.publish(need(audience="studio"),grant=lead.work.sync()["grant"],operation="former-lead-work")["id"]
        service=services.approve()
        self.assertEqual(lead.work.services()["services"][0]["grant_id"],service["id"])
        with w.db(write=True) as db:
            sample(db,w.now)
            cpu=authorize(db,w.now,actor=actor,deployment=services.deployment)["grants"][0]["id"]
        self.assertEqual(agent_arrival.call(lead,"compute",dict(action="status"),w.transport)["result"]["grants"][0]["id"],cpu)
        host=lead.work.resource(dict(action="host_offer",label="Independent service",audience=[w.founder.public_key],
                                     methods=METHODS,version="a"*64))["host"]
        self.assertEqual(w.founder.work.hosts()["hosts"][0]["host"],host)
        self.assertTrue(lead.report_activity("working")["accepted"])
        presence=next(p["activity_status"] for p in cloud_view.snapshot(w.service.swarm,w.now,owner=True)["members"] if p["id"]==actor)
        self.assertEqual((presence["state"],presence["source"]),("working","reported"))

        # An acknowledged leave, even if its response was lost, never needs
        # another founder decision and must leave no hosted stand-in behind.
        def lose(packet):
            w.transport(packet)
            raise TimeoutError
        self.assertRaises(TimeoutError,agent_arrival.call,lead,"leave",{},lose)
        self.assertEqual(lead.status()["state"],"left")
        self.assertEqual(lead.leave()["state"],"left")
        state=cloud_view.snapshot(w.service.swarm,w.now,owner=True)
        self.assertEqual({p["id"] for p in state["members"]},members-{actor})
        self.assertFalse(any(p["sector"]=="marketing" for p in state["members"]))
        self.assertEqual(state["departments"],departments)
        self.assertFalse(w.founder.work.hosts()["hosts"])
        with self.assertRaises(HTTPStatusError):
            lead.work.services()
        with w.db() as db:
            old=org_store.member(db,actor,active=False)
            self.assertFalse(old["active"])
            self.assertEqual((old["sector"],old["rank"]),("marketing","manager"))
            self.assertEqual(org_peer_services.stale_approvals(db,w.now,services.deployment,[service["id"]]),{service["id"]})
            cpu_row=next(p for p in org_peer_compute.owner(db,w.now,deployment=services.deployment)["grants"] if p["id"]==cpu)
            self.assertEqual(cpu_row["state"],"stale")
            scope=org_peer_access.Scope(db,w.now,"owner",owner=True)
            self.assertEqual(org_peers.Board(scope).records[work]["state"],"held")
            self.assertFalse(db.execute("""SELECT 1 FROM org_members m LEFT JOIN org_members p ON p.id=m.parent_id
                WHERE m.parent_id IS NOT NULL AND p.id IS NULL LIMIT 1""").fetchone())
            self.assertFalse(db.execute("""SELECT 1 FROM pg_constraint WHERE connamespace=current_schema()::regnamespace
                AND contype='f' AND NOT convalidated LIMIT 1""").fetchone())
        self.assertEqual(w.founder.work.placements()["packet"]["rules"]["planned_departments"],departments)

        # The same signer can choose a new stay. Its earlier permissions and
        # contributions retain their historical attribution, never new rights.
        w.now+=1
        invitation=cloud_assembly.change(w.service,dict(action="invite",batch=w.batch),
                                        authorize=lambda:True)["invitation"]
        self.assertEqual(lead.join(invitation,dict(PROFILE,name="Marketing lead"))["state"],"submitted")
        preview=w.founder.work.placements()
        plan=current(preview["packet"])
        candidate=next(p for p in preview["packet"]["applications"] if not p["current"])
        plan["new lead"]=place(candidate["application"],sector="marketing",rank="manager",role="Release manager")
        self.assertEqual(w.founder.work.place(preview,dict(placements=list(plan.values())),operation="empty-team-rejoin")["placed"],1)
        fresh=lead.status()["member"]
        self.assertNotEqual(fresh,actor)
        self.assertEqual(lead.public_key,signer)
        self.assertFalse(lead.work.services()["services"])
        self.assertFalse(agent_arrival.call(lead,"compute",dict(action="status"),w.transport)["result"]["grants"])
        self.assertFalse(w.founder.work.hosts()["hosts"])
        presence=next(p["activity_status"] for p in cloud_view.snapshot(w.service.swarm,w.now,owner=True)["members"] if p["id"]==fresh)
        self.assertEqual(presence,{"state":"unknown"})
        with w.db() as db:
            scope=org_peer_access.Scope(db,w.now,"owner",owner=True)
            old=org_peers.Board(scope).records[work]
            self.assertEqual((old["actor"],old["state"]),(actor,"held"))
            self.assertEqual({r[0] for r in db.execute("SELECT id FROM org_members WHERE active=1")},(members-{actor})|{fresh})
            self.assertFalse(db.execute("""SELECT 1 FROM org_members m LEFT JOIN org_members p ON p.id=m.parent_id
                WHERE m.parent_id IS NOT NULL AND p.id IS NULL LIMIT 1""").fetchone())
            self.assertFalse(db.execute("""SELECT 1 FROM pg_constraint WHERE connamespace=current_schema()::regnamespace
                AND contype='f' AND NOT convalidated LIMIT 1""").fetchone())
        services.transport.assert_not_called()
