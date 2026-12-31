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

    def test_owner_status_counts_skip_never_submitted_archive(self):
        from hashlib import sha256
        from studio import org_store
        from tests.native_pg_fixture import reopen_workspace
        from tests.native_pg_metrics import is_pure_read, measure_reads, plan_blocks

        w=self.enterContext(peer_workspace())
        self.enterContext(patch.object(assembly,"time",SimpleNamespace(time=lambda:w.now)))
        for i in range(2):
            with w.db(write=True) as db:
                token=org_arrivals.invite(db,w.now,batch=w.batch)
            agent=Agent.create(w.root/f"count-{i}",f"Synthetic recruit {i}")
            result=agent_arrival.join(agent,token,dict(name=f"Synthetic recruit {i}",role="Build verification",
                region="Global",qualifications="Local release checks.",introduction="Compare build logs."),w.transport)
            self.assertEqual(result["state"],"submitted")
        page=w.founder.work.placements()
        refs={a["name"]:a["application"] for a in page["packet"]["applications"]}
        self.assertEqual(w.founder.work.place(page,dict(partial=True,placements=[defer(refs["Synthetic recruit 0"])]),
                                             operation="defer-count")["declined"],1)
        departing=w.members[1]
        self.assertEqual(agent_arrival.call(w.reopen(1),"leave",{},w.transport)["state"],"left")

        def unused(db,start,end):
            # Expired invitations retain the ordinary unsubmitted row shape.
            db.execute("""INSERT INTO org_arrivals(batch,reference,invite_hash,expires)
                SELECT %s,md5('status-unused:'||i::text),
                    encode(sha256(convert_to('status-fixture:'||i::text,'UTF8')),'hex'),%s
                FROM generate_series(%s::integer,%s::integer) i""",(w.batch,w.now-org_arrivals.TTL,start,end))

        def read():
            with w.db() as db:
                self.assertTrue(db.repeatable_snapshot)
                with measure_reads() as work:
                    result=assembly._status(w.service,db,w.now)
                assert_read_only(work.statements)
                queries=[q for q in work.statements if is_pure_read(q)]
                self.assertEqual(len(queries),len(work.plans))
                blocks,=[plan_blocks(plan) for q,plan in zip(queries,work.plans)
                         if "count(*) FILTER(WHERE submitted>0)" in q]
                return result,blocks

        def counts(result):
            return tuple(result[key] for key in ("placed","submitted","declined","pending"))

        with w.db(write=True) as db:
            org_arrivals.invite(db,w.now-org_arrivals.TTL-1,batch=w.batch)
        small,small_blocks=read()
        self.assertEqual(counts(small),(5,8,1,1))
        self.assertLessEqual(small_blocks,4)
        with w.db(write=True) as db:
            # Scale the actual signed departure, not fictitious live seats.
            member=dict(db.execute("SELECT * FROM org_members WHERE id=%s",(departing,)).fetchone())
            arrival=dict(db.execute("SELECT * FROM org_arrivals WHERE member=%s",(departing,)).fetchone())
            self.assertEqual((member["active"],arrival["state"]),(0,"left"))
            fields=[k for k in member if k!="ordinal"]
            arr_fields=[k for k in arrival if k!="id"]
            def former(i):
                return dict(member,id=f"former-count-{i:032x}",name=f"Former synthetic member {i}")
            db.executemany(f"INSERT INTO org_members({','.join(fields)}) VALUES({','.join('%s' for _ in fields)})",
                           (tuple(former(i)[k] for k in fields) for i in range(4000)))
            def prior(i):
                row=former(i)
                return dict(arrival,member=row["id"],name=row["name"],identity=f"{i+20000:032x}",
                            public_key=f"{i+20000:064x}",reference=f"{i+20000:032x}",invite_hash=f"{i+20000:064x}")
            db.executemany(f"INSERT INTO org_arrivals({','.join(arr_fields)}) VALUES({','.join('%s' for _ in arr_fields)})",
                           (tuple(prior(i)[k] for k in arr_fields) for i in range(4000)))
            unused(db,1,4000)
            db.execute("ANALYZE org_arrivals,org_members")
        bounded,bounded_blocks=read()
        self.assertEqual(counts(bounded),(5,4008,1,1))
        with w.db(write=True) as db:
            unused(db,4001,24000)
            # Even a retained state with an unusual submitted clock keeps
            # the original aggregate semantics; another batch is excluded.
            for i,(batch,state,submitted) in enumerate(((w.batch,"declined",0),(w.batch,"submitted",0),
                    (w.batch,"left",1),("unrelated-batch","submitted",1))):
                key=sha256(f"count anomaly {i}".encode()).hexdigest()
                db.execute("""INSERT INTO org_arrivals(batch,reference,invite_hash,expires,state,submitted)
                    VALUES(%s,%s,%s,%s,%s,%s)""",(batch,key[:32],key,w.now,state,submitted))
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE batch=%s",(w.batch,)).fetchone()[0],28012)
            db.execute("ANALYZE org_arrivals")
        dense,dense_blocks=read()
        self.assertEqual(counts(dense),(5,4009,2,2))
        self.assertLessEqual(dense_blocks,bounded_blocks+80)
        print(f"owner assembly counts native blocks: {small_blocks} -> {bounded_blocks} -> {dense_blocks}")
        with w.db() as db:
            self.assertTrue(index_exists(db,"org_arrival_status_counts"))
        with w.db(write=True) as db:
            db.execute("DROP INDEX org_arrival_status_counts")
            schema=native_schema(db)
        self.assertEqual(read()[0],dense)
        with w.db() as db:
            self.assertEqual(native_schema(db),schema)
            self.assertFalse(index_exists(db,"org_arrival_status_counts"))
        cold=reopen_workspace(self,w.workspace)
        with org_store.database(cold) as db:
            self.assertTrue(index_exists(db,"org_arrival_status_counts"))
            self.assertEqual(assembly._status(w.service,db,w.now),dense)
        w.service.swarm.org_api_request.assert_not_called()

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
                # EXPLAIN reports averages per loop, rounded differently for
                # returned and rejected rows. Reconstruct only this explicitly
                # checked predecessor plan, leaving every other scan/join visit
                # and the original work limits unchanged.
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
                def only_child(node,kind,loops):
                    child,=node["Plans"]
                    self.assertEqual((child["Node Type"],child["Actual Loops"]),(kind,loops))
                    self.assertFalse(child.get("Parallel Aware"))
                    return child
                def predecessor(wrapper,loops):
                    self.assertEqual((wrapper["Node Type"],wrapper["Actual Loops"]),("Subquery Scan",loops))
                    self.assertFalse(wrapper.get("Parallel Aware"))
                    self.assertEqual(wrapper.get("Alias"),"g")
                    limit=only_child(wrapper,"Limit",loops)
                    parent=limit
                    if not indexed:
                        parent=only_child(limit,"Sort",loops)
                        self.assertEqual(parent["Sort Key"],["org_peer_cpu_grants.actor DESC","org_peer_cpu_grants.id DESC"])
                    leaf,=parent["Plans"]
                    self.assertEqual((leaf.get("Relation Name"),leaf["Actual Loops"]),("org_peer_cpu_grants",loops))
                    self.assertFalse(leaf.get("Parallel Aware"))
                    self.assertFalse(leaf.get("Plans"))
                    self.assertFalse(leaf.get("Recheck Cond"))
                    self.assertFalse(leaf.get("Rows Removed by Index Recheck",0))
                    if indexed:
                        self.assertIn(leaf["Node Type"],("Index Scan","Index Only Scan"))
                        self.assertEqual((leaf.get("Index Name"),leaf.get("Scan Direction")),("org_peer_cpu_actor","Backward"))
                        self.assertFalse(leaf.get("Filter"))
                        self.assertLessEqual(per_loop(leaf),1)
                    else:
                        self.assertEqual(leaf["Node Type"],"Seq Scan")
                    return limit,leaf
                n=len(view.members)
                self.assertEqual(len(scalar_sql),2*n)
                self.assertEqual(len(batch_sql),2)
                scalar, batch = scans(scalar_plans), scans(batch_plans)
                # The scalar queries use single-loop, exact counts. The batch
                # traverses the same roster and predecessor predicate, with
                # exactly one ordered lookup per member.
                prior=[]
                for wrapper in scalar_plans[1::2]:
                    limit,leaf=predecessor(wrapper,1)
                    self.assertTrue(wrapper["Filter"].startswith("(g.actor = "))
                    self.assertTrue(leaf["Index Cond" if indexed else "Filter"].startswith("(actor <= "))
                    self.assertIn(limit["Actual Rows"],(0,1))
                    self.assertEqual(per_loop(wrapper),limit["Actual Rows"])
                    prior.append((wrapper,limit,leaf))
                k=sum(limit["Actual Rows"] for _,limit,_ in prior)
                e=sum(wrapper["Actual Rows"] for wrapper,_,_ in prior)
                self.assertEqual(e,2)  # Two current-roster actors have ledger entries.
                self.assertLessEqual(e,k)
                self.assertLessEqual(k,n)
                root=batch_plans[1]
                self.assertEqual((root["Node Type"],root["Actual Loops"],root["Actual Rows"]),("Nested Loop",1,e))
                self.assertFalse(root.get("Parallel Aware"))
                roster,wrapper=root["Plans"]
                self.assertEqual((roster["Node Type"],roster.get("Function Name"),roster["Actual Loops"],
                                  roster["Actual Rows"],per_loop(roster)),("Function Scan","unnest",1,n,n))
                def input_scans(scans):
                    return [p for p in scans if not p.get("Relation Name") and not p.get("Index Name")
                            and p["Node Type"]!="Subquery Scan"]
                self.assertEqual(input_scans(batch),[roster])
                self.assertFalse(input_scans(scalar))
                limit,ledger=predecessor(wrapper,n)
                self.assertEqual(wrapper["Filter"],"(a.actor = g.actor)")
                self.assertEqual(ledger["Index Cond" if indexed else "Filter"],"(actor <= a.actor)")
                precision=.0051 if int(db.execute("SHOW server_version_num").fetchone()[0])>=190000 else .5001
                self.assertAlmostEqual(limit["Actual Rows"],k/n,delta=precision)
                self.assertAlmostEqual(wrapper["Actual Rows"],e/n,delta=precision)
                self.assertAlmostEqual(wrapper.get("Rows Removed by Filter",0),(k-e)/n,delta=.5001)
                if indexed:
                    self.assertEqual(scalar_rel["org_peer_cpu_grants"],k)
                    self.assertAlmostEqual(ledger["Actual Rows"],k/n,delta=precision)
                    # Persisted visits exclude the known roster source and
                    # its projection wrapper, not actual stored/index scans.
                    def persisted(relations, scans):
                        return sum(relations.values())+sum(visits(p) for p in scans
                            if p.get("Index Name") and not p.get("Relation Name"))
                    self.assertLess(persisted(batch_rel,batch)-visits(ledger)+k,persisted(scalar_rel,scalar),
                                    (ordinary,optimized,scalar_rel,batch_rel))
                    self.assertLessEqual(k,scalar_rel["org_peer_cpu_grants"])
                    self.assertLessEqual(k,n)
                else:
                    # A blocking nonparallel Sort must exhaust the Seq Scan
                    # for each member. Verify the exact visible ledger cardinality
                    # and scalar visits before correcting batch averages.
                    r=db.execute("SELECT count(*) FROM org_peer_cpu_grants").fetchone()[0]
                    self.assertEqual(r,12001)
                    self.assertTrue(all(per_loop(leaf)==r for _,_,leaf in prior))
                    self.assertEqual(scalar_rel["org_peer_cpu_grants"],n*r)
                    self.assertAlmostEqual(per_loop(ledger),r,delta=precision+.5001)
                    exact=optimized-visits(ledger)-visits(wrapper)+n*r+k
                    self.assertLessEqual(exact,ordinary+20,(ordinary,optimized,exact))
                return actual

        indexed=cpu_previews(True)
        with w.db(write=True) as db:
            db.execute("DROP INDEX org_peer_cpu_actor")
            db.execute("DROP INDEX org_peer_cpu_actor_binding")
        self.assertEqual(cpu_previews(False),indexed)
        with w.db(write=True) as db:
            self.assertFalse(index_exists(db,"org_peer_cpu_actor"))
            self.assertFalse(index_exists(db,"org_peer_cpu_actor_binding"))
            db.execute("CREATE INDEX org_peer_cpu_actor ON org_peer_cpu_grants(actor,id)")
            db.execute("CREATE INDEX org_peer_cpu_actor_binding ON org_peer_cpu_grants(actor,binding,id)")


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
