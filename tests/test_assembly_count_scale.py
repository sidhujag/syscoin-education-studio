"""Owner assembly status counts the current team, not the retained roster."""
from types import MethodType, SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_arrival, cloud, cloud_assembly as assembly, cloud_identity, org_arrivals, org_peer_compute, org_roster
from studio.agent import Agent
from tests.independent_fixtures import current, defer, place
from tests.peer_workspace import peer_workspace
from tests.native_signed_checks import measured, assert_read_only, schema as native_schema
from tests.native_pg_metrics import index_exists, trace_statements


class AssemblyCount(TestCase):

    def test_current_roster_counts_with_retained_applications_and_departures(self):
        w = self.enterContext(peer_workspace())
        self.enterContext(patch.object(assembly, "time", SimpleNamespace(time=lambda: w.now)))
        if not hasattr(w.service, "handle"):
            w.service.handle = MethodType(cloud.Service.handle, w.service)
        w.service.identity = Mock()
        w.service.identity.validate.return_value = cloud_identity.Principal(
            "owner@example.invalid", "owner", w.now+900, w.now+300)

        def overview(status=200):
            work,sql=[],[]
            original = assembly._status
            def counted(service, db, now):
                with measured(db,work=work,sql=sql):
                    return original(service, db, now)
            with patch.object(assembly, "_status", counted):
                response = w._http.get("/api/studio?op=assembly",
                    headers={"X-Studio-Request":"1", "Origin":w.service.config.origin})
            self.assertEqual(response.status_code, status, response.text)
            if status==200:
                self.assertTrue(work)
            assert_read_only(sql)
            return response.json(),sum(work)
        def counts(result):
            return tuple(result[key] for key in ("placed","submitted","declined","pending"))

        self.assertEqual(counts(overview()[0]), (6,6,0,0))
        # Real signed applications across bounded independently reviewed pages. Keep one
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
        def chart():
            pages=list(w.founder.work.placement_pages())
            view=pages[0]
            self.assertTrue(all(p["stamp"]==view["stamp"] for p in pages))
            refs={row["name"]:row["application"] for p in pages for row in p["packet"]["applications"]}
            return view,refs
        # Deliberately choose the new manager seats before creating their
        # reports, then explicitly review fresh refs for each <=40-seat delta.
        leaders=[]
        managers=[]
        for i,sector in enumerate(w.leads):
            parent=sector.title()+" lead"
            child=f"Synthetic applicant {i:03d}"
            leaders.append((child,parent,sector,"manager","Build reviewer"))
            managers.extend([(parent,sector,13 if sector=="engineering" else 15),(child,sector,16)])
        staff=[]
        i=3
        for manager,sector,capacity in managers:
            for _ in range(capacity):
                if i>=90:
                    break
                staff.append((f"Synthetic applicant {i:03d}",manager,sector,"staff","Local build verification"))
                i+=1
        self.assertEqual(i,90)
        placed=declined=0
        for number,rows in enumerate([leaders,*[staff[i:i+40] for i in range(0,len(staff),40)]]):
            view,refs=chart()
            plan=[place(refs[name],refs[parent],sector,rank=rank,role=role) for name,parent,sector,rank,role in rows]
            result=w.founder.work.place(view,dict(partial=True,placements=plan),operation=f"formation-{number}")
            self.assertEqual(result["placed"],len(rows))
            placed+=result["placed"];declined+=result["declined"]
        view,refs=chart()
        result=w.founder.work.place(view,dict(partial=True,placements=[defer(refs["Synthetic applicant 090"])]),
                                    operation="defer-one")
        self.assertEqual((placed+result["placed"],declined+result["declined"]),(90,1))
        live = overview()[0]
        self.assertEqual(counts(live),(96,98,1,1))
        self.assertEqual(len(live["compute"]["actors"]),96)
        with w.db() as db:
            with patch.object(org_roster,"coordinator",wraps=org_roster.coordinator) as root:
                view=org_peer_compute._View(db,w.now,w.service.config.deployment)
            self.assertEqual(len(view.members),96)
            root.assert_called_once()
            with trace_statements() as queries:
                batched=view.actors()
            # Eager native ledger exists even before the first CPU grant;
            # one metadata check plus one batched actor query, never 96 reads.
            self.assertEqual(len(queries),2)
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
            db.executemany(f"INSERT INTO org_peer_cpu_grants({','.join(fields)}) VALUES({','.join('%s' for _ in fields)})",
                           (archived(i) for i in range(12000)))

        def cpu_previews(indexed):
            with w.db() as db:
                view=org_peer_compute._View(db,w.now,w.service.config.deployment)
                def work(read):
                    rows, sql, relations, plans = [], [], {}, []
                    with measured(db,work=rows,sql=sql,relation_work=relations,plans=plans):
                        value=read()
                    self.assertTrue(rows)
                    assert_read_only(sql)
                    self.assertEqual(len(plans),len(sql))
                    return value, sum(rows), sql, relations, plans
                expected,ordinary,scalar_sql,scalar_rel,scalar_plans=work(lambda:[view.actor(a) for a in view.members])
                actual,optimized,batch_sql,batch_rel,batch_plans=work(view.actors)
                self.assertEqual(actual,expected)
                if indexed:
                    # A known roster input is not a persisted ledger visit.
                    # Retain the complete executor metric separately: batching
                    # adds one unnest row per member even as persisted visits fall.
                    def nodes(plan):
                        yield plan
                        for child in plan.get("Plans",()):
                            yield from nodes(child)
                    def per_loop(node):
                        return sum(node.get(k,0) for k in ("Actual Rows","Rows Removed by Filter",
                            "Rows Removed by Join Filter","Rows Removed by Index Recheck"))
                    def visits(node):
                        return node.get("Actual Loops",0)*per_loop(node)
                    def scans(plans):
                        return [n for p in plans for n in nodes(p) if "Scan" in n["Node Type"]]
                    scalar, batch = scans(scalar_plans), scans(batch_plans)
                    def persisted(relations, scans):
                        return sum(relations.values())+sum(visits(n) for n in scans
                            if n.get("Index Name") and not n.get("Relation Name"))
                    n=len(view.members)
                    self.assertEqual(len(scalar_sql),2*n)
                    self.assertEqual(len(batch_sql),2)
                    # A Subquery Scan is a derived projection wrapper, not
                    # another stored relation or another roster input.
                    def input_scans(scans):
                        return [p for p in scans if not p.get("Relation Name") and not p.get("Index Name")
                                and p["Node Type"]!="Subquery Scan"]
                    [roster]=input_scans(batch)
                    self.assertEqual((roster["Node Type"],roster.get("Function Name"),roster["Actual Loops"],
                                      roster["Actual Rows"],per_loop(roster)),("Function Scan","unnest",1,n,n))
                    self.assertFalse(input_scans(scalar))
                    self.assertLess(persisted(batch_rel,batch),persisted(scalar_rel,scalar),
                                    (ordinary,optimized,scalar_rel,batch_rel))
                    [ledger]=[p for p in batch if p.get("Relation Name")=="org_peer_cpu_grants"]
                    self.assertIn(ledger["Node Type"],("Index Scan","Index Only Scan"))
                    self.assertEqual((ledger.get("Index Name"),ledger["Actual Loops"]),("org_peer_cpu_actor",n))
                    self.assertLessEqual(per_loop(ledger),1)
                    self.assertLessEqual(batch_rel["org_peer_cpu_grants"],scalar_rel["org_peer_cpu_grants"])
                    self.assertLessEqual(batch_rel["org_peer_cpu_grants"],n)
                else:
                    # An indexless restored ledger still has exact output and
                    # the original bounded aggregate executor comparison.
                    self.assertLessEqual(optimized,ordinary+20,(ordinary,optimized))
                return actual

        indexed=cpu_previews(True)
        with w.db(write=True) as db:
            db.execute("DROP INDEX org_peer_cpu_actor")
        self.assertEqual(cpu_previews(False),indexed)
        with w.db(write=True) as db:
            self.assertFalse(index_exists(db,"org_peer_cpu_actor"))
            db.execute("CREATE INDEX org_peer_cpu_actor ON org_peer_cpu_grants(actor,id)")


        # Older restored snapshots can have an active reader classification.
        with w.db(write=True) as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)",(w.members[0],))
        self.assertEqual(counts(overview()[0]),(95,98,1,1))
        with w.db(write=True) as db:
            db.execute("DELETE FROM org_reading WHERE member_id=%s",(w.members[0],))

        # The signed departure retires the actual member and retains both old
        # rows. Scale that genuine terminal shape, without creating live seats.
        w.now += 1
        departing = w.members[1]
        self.assertEqual(agent_arrival.call(w.reopen(1),"leave",{},w.transport)["state"],"left")
        self.assertEqual(counts(overview()[0]),(95,98,1,1))
        with w.db(write=True) as db:
            member = dict(db.execute("SELECT * FROM org_members WHERE id=%s",(departing,)).fetchone())
            arrival = dict(db.execute("SELECT * FROM org_arrivals WHERE member=%s",(departing,)).fetchone())
            self.assertEqual((member["active"],arrival["state"]),(0,"left"))
            fields = [key for key in member if key!="ordinal"]
            arr_fields = [key for key in arrival if key!="id"]
            for i in range(4000):
                org_arrivals.invite(db,w.now-3*org_arrivals.TTL-i,batch=w.batch)
                actor = f"former-fixture-{i:032x}"
                row = dict(member,id=actor,name=f"Former synthetic member {i}")
                db.execute(f"INSERT INTO org_members({','.join(fields)}) VALUES({','.join('%s' for _ in fields)})",
                           tuple(row[k] for k in fields))
                record = dict(arrival,member=actor,identity=f"{i+20000:032x}",public_key=f"{i+20000:064x}",
                              reference=f"{i+20000:032x}",name=row["name"],invite_hash=f"{i+20000:064x}")
                db.execute(f"INSERT INTO org_arrivals({','.join(arr_fields)}) VALUES({','.join('%s' for _ in arr_fields)})",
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
            schema = native_schema(db)
        legacy, older_work = overview()
        self.assertEqual(indexed,legacy)
        self.assertEqual(list(indexed),list(legacy))
        with w.db() as db:
            self.assertEqual(native_schema(db),schema)
            self.assertFalse(index_exists(db,"org_active_role"))
        # The current composite children index can also seek active members.
        # Compare the original margin against a genuinely unindexed roster.
        with w.db(write=True) as db:
            db.execute("DROP INDEX org_member_children")
            schema = native_schema(db)
        unindexed, unindexed_work = overview()
        self.assertEqual(indexed,unindexed)
        self.assertEqual(list(indexed),list(unindexed))
        with w.db() as db:
            self.assertEqual(native_schema(db),schema)
            self.assertFalse(index_exists(db,"org_active_role"))
            self.assertFalse(index_exists(db,"org_member_children"))
        self.assertLessEqual(work,unindexed_work-60,(work,older_work,unindexed_work))
        w.service.identity.validate.return_value = cloud_identity.Principal(
            "viewer@example.invalid", "viewer", w.now+900, w.now+300)
        overview(403)
        w.service.swarm.org_api_request.assert_not_called()
