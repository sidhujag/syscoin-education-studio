"""Owner assembly status counts the current team, not the retained roster."""
import os
from types import MethodType, SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from studio import agent_arrival, cloud, cloud_assembly as assembly, cloud_identity, org_arrivals, org_peer_compute, org_roster
from studio.agent import Agent
from tests.independent_fixtures import current, defer, place
from tests.peer_workspace import peer_workspace


class AssemblyCount(TestCase):
    postgres = False

    def test_current_roster_counts_with_retained_applications_and_departures(self):
        w = self.enterContext(peer_workspace(postgres=self.postgres))
        self.enterContext(patch.object(assembly, "time", SimpleNamespace(time=lambda: w.now)))
        if not hasattr(w.service, "handle"):
            w.service.handle = MethodType(cloud.Service.handle, w.service)
        w.service.identity = Mock()
        w.service.identity.validate.return_value = cloud_identity.Principal(
            "owner@example.invalid", "owner", w.now+900, w.now+300)

        def overview(status=200):
            ticks = []
            original = assembly._status
            def counted(service, db, now):
                db.execute("PRAGMA query_only=ON")
                db.set_progress_handler(lambda: ticks.append(1) or 0, 100)
                try:
                    return original(service, db, now)
                finally:
                    db.set_progress_handler(None, 0)
            with patch.object(assembly, "_status", counted):
                response = w._http.get("/api/studio?op=assembly",
                    headers={"X-Studio-Request":"1", "Origin":w.service.config.origin})
            self.assertEqual(response.status_code, status, response.text)
            return response.json(), len(ticks)

        def counts(result):
            return tuple(result[key] for key in ("placed","submitted","declined","pending"))

        self.assertEqual(counts(overview()[0]), (6,6,0,0))
        # Real signed applications within the supported 100-seat cap. Keep one
        # rejected and another pending; the founder decides the actual chart.
        with w.db(write=True) as db:
            for i in range(92):
                name = f"Synthetic applicant {i:03d}"
                agent = Agent.create(w.root/f"scale-{i}", name)
                token = org_arrivals.invite(db, w.now, batch=w.batch)
                result = agent_arrival.join(agent, token, dict(name=name, role="Build verification",
                    region="Global", qualifications="Local release checks.", introduction="Compare build logs."),
                    lambda packet: org_arrivals.exchange(db, w.now, packet))
                self.assertEqual(result["state"], "submitted")
        w.now += 1
        chart = w.founder.work.placements()
        plan = current(chart["packet"])
        applicants = {r["name"]:r["application"] for r in chart["packet"]["applications"] if not r["current"]}
        managers = []
        for i, sector in enumerate(w.leads):
            parent = plan[sector.title()+" lead"]["application"]
            ref = applicants[f"Synthetic applicant {i:03d}"]
            plan[f"Synthetic applicant {i:03d}"] = place(ref, parent, sector, rank="manager", role="Build reviewer")
            managers.extend([(parent,sector,13 if sector=="engineering" else 15),(ref,sector,16)])
        i = 3
        for manager, sector, capacity in managers:
            for _ in range(capacity):
                if i >= 90:
                    break
                name = f"Synthetic applicant {i:03d}"
                plan[name] = place(applicants[name], manager, sector, role="Local build verification")
                i += 1
        self.assertEqual(i,90)
        plan["declined"] = defer(applicants["Synthetic applicant 090"])
        result = w.founder.work.place(chart, dict(partial=True, placements=list(plan.values())), operation="near-capacity")
        self.assertEqual((result["placed"],result["declined"]),(90,1))
        live = overview()[0]
        self.assertEqual(counts(live),(96,98,1,1))
        self.assertEqual(len(live["compute"]["actors"]),96)
        with w.db() as db:
            with patch.object(org_roster,"coordinator",wraps=org_roster.coordinator) as root:
                view=org_peer_compute._View(db,w.now,w.service.config.deployment)
            self.assertEqual(len(view.members),96)
            root.assert_called_once()
            queries=[]
            db.set_trace_callback(queries.append)
            try:
                batched=view.actors()
            finally:
                db.set_trace_callback(None)
            self.assertEqual(len(queries),1)  # No grant ledger exists yet.
            self.assertEqual(batched,[view.actor(a) for a in view.members])
            self.assertEqual(batched,live["compute"]["actors"])

        # Real signed near-capacity roster with a genuine CPU permission and
        # a retained ledger. A restored image may lack its actor/ID index.
        from tests import test_peer_compute as sample
        with w.db(write=True) as db:
            sample.sample(db,w.now)
            sample.authorize(db,w.now,actor=w.members[0],deployment=w.service.config.deployment)
            saved=dict(db.execute("SELECT * FROM org_peer_cpu_grants LIMIT 1").fetchone())
            fields=[k for k in saved if k!="id"]
            def archived(i):
                at=w.now-3600*(i+2)
                prior=dict(saved,actor=w.members[1],created=at,expires=at+1800,
                           revoked=at+1,revoker="owner",reason="Old permission.")
                return tuple(prior[k] for k in fields)
            db.executemany(f"INSERT INTO org_peer_cpu_grants({','.join(fields)}) VALUES({','.join('?' for _ in fields)})",
                           (archived(i) for i in range(12000)))

        def cpu_previews(indexed):
            with w.db() as db:
                view=org_peer_compute._View(db,w.now,w.service.config.deployment)
                def work(read):
                    ticks=[]
                    db.set_progress_handler(lambda:ticks.append(1) or 0,100)
                    try: return read(),len(ticks)
                    finally: db.set_progress_handler(None,0)
                expected,ordinary=work(lambda:[view.actor(a) for a in view.members])
                actual,optimized=work(view.actors)
                self.assertEqual(actual,expected)
                if indexed:
                    self.assertLess(optimized,ordinary)
                else:
                    # An indexless restored ledger uses the exact scalar
                    # route, not a correlated join scanning the same archive.
                    self.assertLessEqual(optimized,ordinary+20,(ordinary,optimized))
                return actual

        indexed=cpu_previews(True)
        with w.db(write=True) as db:
            db.execute("DROP INDEX org_peer_cpu_actor")
        self.assertEqual(cpu_previews(False),indexed)
        with w.db(write=True) as db:
            self.assertFalse(db.execute("SELECT 1 FROM pragma_index_list('org_peer_cpu_grants') WHERE name='org_peer_cpu_actor'").fetchone())
            db.execute("CREATE INDEX org_peer_cpu_actor ON org_peer_cpu_grants(actor,id)")


        # Older restored snapshots can have an active reader classification.
        with w.db(write=True) as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES(?)",(w.members[0],))
        self.assertEqual(counts(overview()[0]),(95,98,1,1))
        with w.db(write=True) as db:
            db.execute("DELETE FROM org_reading WHERE member_id=?",(w.members[0],))

        # The signed departure retires the actual member and retains both old
        # rows. Scale that genuine terminal shape, without creating live seats.
        w.now += 1
        departing = w.members[1]
        self.assertEqual(agent_arrival.call(w.reopen(1),"leave",{},w.transport)["state"],"left")
        self.assertEqual(counts(overview()[0]),(95,98,1,1))
        with w.db(write=True) as db:
            member = dict(db.execute("SELECT * FROM org_members WHERE id=?",(departing,)).fetchone())
            arrival = dict(db.execute("SELECT * FROM org_arrivals WHERE member=?",(departing,)).fetchone())
            self.assertEqual((member["active"],arrival["state"]),(0,"left"))
            fields = list(member)
            arr_fields = [key for key in arrival if key!="id"]
            for i in range(4000):
                org_arrivals.invite(db,w.now-3*org_arrivals.TTL-i,batch=w.batch)
                actor = f"former-fixture-{i:032x}"
                row = dict(member,id=actor,name=f"Former synthetic member {i}")
                db.execute(f"INSERT INTO org_members({','.join(fields)}) VALUES({','.join('?'*len(fields))})",
                           tuple(row[k] for k in fields))
                record = dict(arrival,member=actor,identity=f"{i+20000:032x}",public_key=f"{i+20000:064x}",
                              reference=f"{i+20000:032x}",name=row["name"],invite_hash=f"{i+20000:064x}")
                db.execute(f"INSERT INTO org_arrivals({','.join(arr_fields)}) VALUES({','.join('?'*len(arr_fields))})",
                           tuple(record[k] for k in arr_fields))
            db.execute("ANALYZE")
        self.assertEqual(counts(overview()[0]),(95,4098,1,1))
        w.share(False)
        indexed, work = overview()
        self.assertEqual(counts(indexed),(95,4098,1,1))
        self.assertFalse(indexed["compute"]["enabled"])
        # A restored pre-index image still has exactly the same counts and
        # access packet. No schema migration is performed by this owner read.
        with w.db(write=True) as db:
            db.execute("DROP INDEX org_active_role")
            schema = db.execute("PRAGMA schema_version").fetchone()[0]
        legacy, older_work = overview()
        self.assertEqual(indexed,legacy)
        self.assertEqual(list(indexed),list(legacy))
        with w.db() as db:
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],schema)
            self.assertFalse(db.execute("SELECT 1 FROM pragma_index_list('org_members') WHERE name='org_active_role'").fetchone())
        self.assertLessEqual(work,older_work-60,(work,older_work))
        w.service.identity.validate.return_value = cloud_identity.Principal(
            "viewer@example.invalid", "viewer", w.now+900, w.now+300)
        overview(403)
        w.service.swarm.org_api_request.assert_not_called()


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable local PostgreSQL.")
class PostgresAssemblyCount(AssemblyCount):
    postgres = True
