"""Signed resource review across a real independently placed hierarchy."""
import os
import json
from hashlib import sha256
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, org_peer_compute as cpu, org_peer_resources as resources
from studio import org_peer_review as review, org_store as store, org_peer_access as seats
from studio.agent_peers import Client
from studio.agent_store import digest
from tests import test_peer_compute as fixture, test_peer_placement as placement
from tests.independent_fixtures import current, place
from tests.native_pg_metrics import measure_reads,trace_statements,index_exists


class Review(TestCase):
    def setUp(self):
        self.p = p = placement.Placement()
        self.addCleanup(p.doCleanups)
        p.setUp()
        self.founder = Client(p.agent,p.exchange)
        self.clients = {name:Client(p.submit(name),p.exchange)
                        for name in ("Lead","Worker","Other")}
        def chart(packet):
            ids = {r["name"]:r["application"] for r in packet["applications"]}
            return dict(placements=[place(ids["Lead"],sector="engineering",rank="manager",role="Lead"),
                place(ids["Worker"],ids["Lead"],"engineering",role="Build tester"),
                place(ids["Other"],sector="community",rank="manager",role="Other lead")])
        self.assertEqual(p.call(p.decision(policy=chart))["placed"],3)
        self.member,self.manager,self.other = (self.clients[k] for k in ("Worker","Lead","Other"))
        self.actor,self.lead,self.outsider = (c.sync()["actor"] for c in (self.member,self.manager,self.other))
        self.goal = self.member.sync()["grant"]

    def send(self, client, action, channel="resource", **data):
        return agent_arrival.call(client.agent,channel,dict(action=action,**data),self.p.exchange)["result"]

    def search(self,purpose="Review the checklist."):
        grant = self.send(self.member,"catalog")["resources"]["knowledge"]
        return self.send(self.member,"knowledge",grant=grant,purpose=purpose,query="Unrelated query text",ids=[])

    def grant(self, *, limit=4):
        with self.p.db() as db:
            fixture.sample(db,self.p.now)
            fixture.authorize(db,self.p.now,actor=self.actor,deployment="offline",limit=limit)
        self.job()

    def job(self,operation="trial"):
        grant = self.send(self.member,"status","compute")["grants"][0]["grant"]
        return self.send(self.member,"submit","compute",grant=grant,operation=operation,
                         program=fixture.PROGRAM,purpose=fixture.PURPOSE)

    def notice(self,client=None):
        client = client or self.manager
        return self.send(client,"notice",grant=client.sync()["grant"])

    def choice(self, target, *, client=None, operation="review"):
        client = client or self.manager
        return dict(action="supervise",operation=operation,grant=client.sync()["grant"],
                    target=target,stamp=self.notice(client)["offered"][target],
                    reason="Outside the shared objective" if target.startswith("grant:") else "Excessive use")

    def restrict(self, data, client=None):
        return agent_arrival.call((client or self.manager).agent,"resource",data,self.p.exchange)["result"]

    def one(self, sql):
        with self.p.db() as db:
            return db.execute(sql).fetchone()[0]

    def test_completed_trial_is_visible_only_up_its_chain_without_raw_material(self):
        self.grant(limit=1)
        with self.p.db() as db:
            task = cpu.claim(db,self.p.now,fixture.SLOT,1,fixture.IMAGE,deployment="offline")
            self.assertTrue(cpu.preflight(db,self.p.now,fixture.SLOT,1,task,deployment="offline"))
            self.assertTrue(cpu.finish(db,self.p.now,fixture.SLOT,1,task,"[8172624]"))
        for client in (self.manager,self.founder):
            packet = self.notice(client)
            grant, = packet["page"]["grants"]
            self.assertEqual((grant["state"],grant["completed"]),("exhausted",1))
            self.assertEqual(grant["job"]["purpose"],fixture.PURPOSE)
            self.assertEqual(grant["job"]["state"],"completed")
            for private in ("8172624",fixture.PROGRAM,"public_key","signature","proof"):
                self.assertNotIn(private,str(packet))
        self.assertRaises(store.Conflict,self.notice,self.member)
        self.assertFalse(self.notice(self.other)["page"])
        self.assertEqual(self.one("SELECT revoked FROM org_peer_cpu_grants"),0)

    def test_signed_search_can_be_restricted_without_revoking_same_numbered_cpu_grant(self):
        self.grant()
        self.assertEqual(self.search()["use"],1)
        page = self.notice()["page"]
        event, = page["events"]
        self.assertEqual((event["actor"],event["resource"],event["purpose"]),
                         (self.actor,"knowledge","Review the checklist."))
        self.assertNotIn("Unrelated query text",str(page))
        choice = self.choice("event:1")
        self.assertEqual(self.restrict(choice),{"state":"restricted"})
        self.assertEqual(self.one("SELECT revoked FROM org_peer_cpu_grants"),0)
        # A fresh SDK instance reads exact original receipt, not another ruling.
        reopened = Client(self.manager.agent,self.p.exchange)
        receipt = self.send(reopened,"receipt",operation=choice["operation"],checksum=digest(choice))
        self.assertEqual(receipt,dict(committed=True,result={"state":"restricted"}))
        self.assertEqual(self.restrict(choice,reopened),{"state":"restricted"})
        resources_now = self.send(self.member,"catalog")["resources"]
        self.assertNotIn("knowledge",resources_now)
        self.assertIn("tools",resources_now)
        self.assertNotIn("events",self.notice(self.founder)["page"])
        self.assertEqual(self.one("SELECT count(*) FROM org_peer_rulings"),1)

    def test_newer_use_does_not_inherit_older_review(self):
        self.search("Check missing sources.")
        choice = self.choice("event:1")
        self.search("Check public examples.")
        self.assertEqual(self.restrict(choice),{"state":"stale"})
        self.assertFalse(self.one("SELECT count(*) FROM org_peer_rulings"))
        self.assertEqual(self.notice()["page"]["events"][0]["purpose"],"Check public examples.")

    def test_current_categories_survive_unrelated_recent_historical_use(self):
        new = Client(self.p.submit("Second worker"),self.p.exchange)
        preview = self.founder.placements()
        plan = current(preview["packet"])
        row = next(r for r in preview["packet"]["applications"] if r["name"]=="Second worker")
        plan["Second worker"] = place(row["application"],plan["Lead"]["application"],"engineering",role="Build support")
        self.assertEqual(self.founder.place(preview,dict(placements=list(plan.values())),operation="second-worker")["placed"],1)
        other = new.sync()["actor"]
        event = self.search("Independent current work for review.")["use"]
        old = self.choice(f"event:{event}",operation="old-current")
        grant = self.send(new,"catalog")["resources"]["knowledge"]
        for i in range(16):
            self.p.now += 1
            self.send(new,"knowledge",grant=grant,purpose=f"Current support check {i}",query="Synthetic local references",ids=[])
        notice = self.notice()
        self.assertIn(f"event:{event}",notice["offered"])
        self.assertEqual(notice["offered"][f"event:{event}"],old["stamp"])
        self.assertEqual(len(notice["page"]["events"]),2)
        self.p.now += 1
        preview = self.founder.placements()
        plan = current(preview["packet"])
        plan["Second worker"]["role"] = "Packaging review"
        self.assertEqual(self.founder.place(preview,dict(placements=list(plan.values())),operation="update-second-role")["changed"],1)
        self.assertEqual(self.notice()["offered"],{f"event:{event}":old["stamp"]})
        with self.p.db() as db:
            first = resources.overview(db,self.lead,self.p.now)
            second = resources.overview(db,self.lead,self.p.now,before=first["before"])
            self.assertEqual(len(first["events"]),16)
            self.assertTrue(all(r["actor"]==other and not r["allowed"] for r in first["events"]))
            self.assertTrue(next(r for r in second["events"] if r["id"]==event)["allowed"])
            def measured():
                with measure_reads() as work:
                    result=review._view(db,self.lead,self.p.now,standing=True,deployment="offline")
                return result,work.blocks
            before,small = measured()
            columns = "at,actor,name,resource,purpose,summary,reference,binding,supervisors,request,result_digest"
            record = tuple(db.execute(f"SELECT {columns} FROM org_peer_use WHERE actor=%s ORDER BY id DESC LIMIT 1",(other,)).fetchone())
            db.executemany(f"INSERT INTO org_peer_use({columns},operation) VALUES({','.join('%s' for _ in range(12))})",
                           ((*record,f"archive-{i}") for i in range(12000)))
            after,large = measured()
            self.assertEqual(after,before)
            self.assertLessEqual(large,small+20)
            db.execute("DROP INDEX org_peer_use_current")
            self.assertEqual(measured()[0],before)
            self.assertFalse(index_exists(db,"org_peer_use_current"))
        self.assertEqual(self.restrict(old),{"state":"restricted"})
        self.assertEqual(self.restrict(old),{"state":"restricted"})
        self.assertEqual(self.one("SELECT count(*) FROM org_peer_rulings"),1)
        # Ordinary signed record installation restores the optional index.
        grant = self.send(new,"catalog")["resources"]["knowledge"]
        self.send(new,"knowledge",grant=grant,purpose="Current task after role review",query="Synthetic local references",ids=[])
        with self.p.db() as db:
            self.assertFalse(index_exists(db,"org_peer_use_current"))
            db.execute("CREATE INDEX org_peer_use_current ON org_peer_use(actor,resource,binding,at,id)")

    def test_historical_overview_filters_former_reports_before_receipt_review(self):
        former = Client(self.p.submit("Former worker"), self.p.exchange)
        preview = self.founder.placements()
        plan = current(preview["packet"])
        applicant = next(r for r in preview["packet"]["applications"] if r["name"] == "Former worker")
        plan["Former worker"] = place(applicant["application"], plan["Lead"]["application"],
                                      "engineering", role="Build support")
        self.assertEqual(self.founder.place(preview, dict(placements=list(plan.values())),
                                          operation="former-worker")["placed"], 1)
        former_id = former.sync()["actor"]
        active = self.search("Current worker evidence.")["use"]
        grant = self.send(former, "catalog")["resources"]["knowledge"]
        self.p.now += 1
        old = self.send(former, "knowledge", grant=grant, purpose="Previous branch evidence.",
                        query="Synthetic local references", ids=[])["use"]
        self.assertEqual([r["id"] for r in self.send(self.manager, "overview")["events"]], [old, active])
        self.p.now += 1
        preview = self.founder.placements()
        plan = current(preview["packet"])
        plan["Former worker"].update(sector="community", manager=plan["Other"]["application"])
        self.assertEqual(self.founder.place(preview, dict(placements=list(plan.values())),
                                          operation="transfer-worker")["changed"], 1)
        self.assertFalse(self.send(self.other, "overview")["events"])
        for manager in (self.manager, self.other):
            with self.assertRaises((ValueError, store.Conflict)):
                self.send(manager, "inspect", id=old)

        def measure(before=0):
            with self.p.db() as db:
                with measure_reads() as work:
                    page=resources.overview(db,self.lead,self.p.now,before=before)
            signed = self.send(self.manager, "overview", **({"before": before} if before else {}))
            self.assertEqual(signed, page)
            self.assertTrue(all(r["actor"] != former_id for r in page["events"]))
            return page, work.blocks

        def copies(event, count, prefix):
            with self.p.db() as db:
                row = db.execute("""SELECT at,actor,name,resource,purpose,summary,reference,binding,
                    supervisors,request,result_digest FROM org_peer_use WHERE id=%s""", (event,)).fetchone()
                db.executemany("""INSERT INTO org_peer_use(at,actor,name,resource,purpose,summary,
                    reference,binding,supervisors,request,result_digest,operation) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    ((*tuple(row), f"{prefix}-{i}") for i in range(count)))

        small, small_work = measure()
        self.assertEqual([r["id"] for r in small["events"]], [active])
        copies(old, 24000, "former-history")
        large, large_work = measure()
        self.assertEqual(large, small)
        # Former reporting lines must not trigger thousands of exact lineage
        # rechecks. Keep a generous bounded-per-row SQL prefilter budget.
        self.assertLess(large_work, small_work + 2400)
        copies(active, 24000, "current-history")
        dense, dense_work = measure()
        self.assertEqual(len(dense["events"]), 16)
        self.assertTrue(dense["before"])
        self.assertLessEqual(dense_work, small_work + 40)
        second, second_work = measure(dense["before"])
        self.assertEqual(len(second["events"]), 16)
        self.assertLess(second["events"][0]["id"], dense["events"][-1]["id"])
        self.assertLessEqual(second_work, small_work + 40)
        with self.p.db() as db:
            # The owner still has historical authority; old and new managers
            # must neither gain that receipt nor lose current page order.
            receipt = resources.inspect(db, self.p.now, None, old)
            self.assertEqual((receipt["id"], receipt["actor"]), (old, former_id))
            self.assertEqual(resources.overview(db, None, self.p.now, before=old + 1)["events"][0]["id"], old)
            db.execute("DROP INDEX IF EXISTS org_peer_use_current")
            db.execute("DROP INDEX IF EXISTS org_peer_use_latest")
            db.execute("DROP INDEX IF EXISTS org_active_role")
            db.execute("DROP INDEX IF EXISTS studio_peer_use_supervisor_order")
        self.assertEqual(measure()[0], dense)
        self.assertEqual(measure(dense["before"])[0], second)
        with self.p.db() as db:
            self.assertFalse(any(index_exists(db,n) for n in ("org_peer_use_current","org_peer_use_latest","org_active_role","studio_peer_use_supervisor_order")))

        # The last remaining report can transfer too. No historical rows
        # need to be read when the manager has no current descendants.
        self.p.now += 1
        preview = self.founder.placements()
        plan = current(preview["packet"])
        plan["Worker"].update(sector="community", manager=plan["Other"]["application"])
        self.assertEqual(self.founder.place(preview, dict(placements=list(plan.values())),
                                          operation="transfer-last-worker")["changed"], 1)
        empty, small_empty_work = measure(old + 1)
        self.assertEqual(empty, dict(events=[],before=0))
        complete, empty_work = measure()
        self.assertEqual(complete, empty)
        self.assertLessEqual(empty_work, small_empty_work + 20)
        self.assertEqual(self.send(self.other, "overview"), empty)

    def test_passive_deep_review_reuses_the_current_strict_lineage(self):
        from studio import org_peer_access, org_roster

        self.search("Original current worker evidence.")
        strict=org_roster._lineage
        def previous(db,actor,*,members=None):
            return strict(db,actor)

        def measure(db):
            with trace_statements() as statements:
                result=(review._view(db,self.lead,self.p.now,standing=True,deployment="offline"),
                        resources.overview(db,self.lead,self.p.now))
            self.assertFalse(any(q.lstrip().upper().startswith(("INSERT ","UPDATE ","DELETE ","CREATE ")) for q in statements))
            return result,sum(sql.startswith("SELECT * FROM org_members WHERE id=") for sql in statements)

        def compare(db):
            with patch.object(org_roster,"_lineage",previous):
                expected,old=measure(db)
            actual,new=measure(db)
            self.assertEqual(actual,expected)
            self.assertLessEqual(new,old)
            return actual,old,new

        with self.p.db() as db:
            small,old,new=compare(db)
            self.assertEqual(len(small[0][0]["events"]),1)
            self.assertEqual(new,0)
            # Preserve valid depth and fanout with the same placement/receipt
            # shapes as the signed fixture, but no additional inference.
            sample=dict(db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",(self.actor,)).fetchone())
            fields=[k for k in sample if k!="id"]
            parent=self.lead
            leaves=[]
            lineage=[]
            for level in range(14):
                parent=org_roster.add(db,parent,"manager",f"Deep manager {level}","Manager","Global",self.p.now)
                lineage.append(parent)
                for j in range(5):
                    leaves.append(org_roster.add(db,parent,"staff",f"Deep worker {level}-{j}","Researcher","Global",self.p.now))
            for member in lineage+leaves:
                row=dict(sample,member=member,identity=member,public_key=member,reference="fixture-"+member)
                db.execute(f"INSERT INTO org_arrivals({','.join(fields)}) VALUES({','.join('%s' for _ in fields)})",
                           tuple(row[k] for k in fields))
                scope=org_peer_access.Scope(db,self.p.now,member)
                resources._record(db,scope,"knowledge",dict(action="fixture"),"Check references",
                                  "Review summary",[],operation="fixture")
            dense,old,new=compare(db)
            self.assertGreater(old,1000)
            self.assertEqual(new,0)
            self.assertEqual(len(dense[0][0]["events"]),3)
            self.assertEqual(len(dense[1]["events"]),16)
            # The exact current scope reads every relevant stored category
            # limit once, rather than one schema probe and query per member.
            scalar_limit=resources._limit
            def scalar(db,actor,resource,*,current=None):
                return scalar_limit(db,actor,resource)
            def limits_read():
                with trace_statements() as statements:
                    value=review._view(db,self.lead,self.p.now,standing=True,deployment="offline")
                return (value,sum("SELECT * FROM org_peer_limits" in sql for sql in statements),
                        sum("FROM org_peer_use" in sql and "WHERE binding=p.binding ORDER BY id DESC LIMIT" in sql and
                            "CROSS JOIN LATERAL" in sql for sql in statements))
            with patch.object(resources,"_limit",scalar):
                prior,queries,_=limits_read()
            current,batched,heads=limits_read()
            self.assertEqual(current,prior)
            self.assertGreater(queries,200)
            self.assertEqual(batched,1)
            self.assertEqual(heads,1)
            # Current service receipts may require additional status reads.
            # Only the exact three newest eligible cards enter a decision.
            # Compare with the complete current projection before dropping
            # this synthetic scale fixture; retain the original lineage checks.
            with db.transaction(force_rollback=True):
                for member in leaves:
                    scope=org_peer_access.Scope(db,self.p.now,member)
                    resources._record(db,scope,"services",dict(action="fixture"),"Check service status",
                                      "Service summary",[],operation="service-fixture")
                overview=resources.overview
                def unbounded(*args,**kw):
                    kw.pop("current_limit",None)
                    return overview(*args,**kw)
                with patch.object(resources,"overview",side_effect=unbounded), \
                     patch.object(resources,"_service",wraps=resources._service) as full:
                    expected=review._view(db,self.lead,self.p.now,standing=True,deployment="offline")
                with patch.object(resources,"_service",wraps=resources._service) as bounded:
                    actual=review._view(db,self.lead,self.p.now,standing=True,deployment="offline")
                self.assertEqual(actual,expected)
                self.assertEqual(full.call_count,len(leaves))
                self.assertEqual(bounded.call_count,3)
                self.assertEqual(len(actual[0]["events"]),3)
            leaf=leaves[-1]
            def path():
                scope=org_peer_access.Scope(db,self.p.now,self.lead)
                return scope._members
            self.assertEqual([r["id"] for r in strict(db,leaf)],
                             [r["id"] for r in strict(db,leaf,members=path())])
            # A fresh snapshot after a new role has the new seat pin, so
            # existing receipts are never presented as current authority.
            db.execute("UPDATE org_members SET role='Different current role' WHERE id=%s",(lineage[-1],))
            changed,_,_=compare(db)
            self.assertNotEqual(dense[0],changed[0])
            # Keep the strict invalid-parent/sector checks, not merely
            # Scope.seat's digest or a generic ancestor-membership test.
            for column,value in (("parent_id",leaf),("sector","different")):
                db.execute("SAVEPOINT invalid_lineage")
                try:
                    db.execute(f"UPDATE org_members SET {column}=%s WHERE id=%s",(value,lineage[-1]))
                    members=path()
                    for supplied in (None,members):
                        with self.assertRaisesRegex(ValueError,"reporting chain"):
                            strict(db,leaf,members=supplied)
                finally:
                    db.execute("ROLLBACK TO invalid_lineage")
                    db.execute("RELEASE invalid_lineage")
            # Reader eligibility and retirement/rejoin continue to be bound
            # to the actual current seat and the original receipt author.
            reader=leaves[-6]
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)",(reader,))
            after_reader,_,_=compare(db)
            self.assertNotIn(reader,[r["actor"] for r in after_reader[0][0]["events"]])
            former=leaves[-7]
            old_use=db.execute("SELECT id FROM org_peer_use WHERE actor=%s",(former,)).fetchone()[0]
            old_row=dict(db.execute("SELECT * FROM org_arrivals WHERE member=%s",(former,)).fetchone())
            org_roster.retire(db,former,"Left",self.p.now)
            db.execute("UPDATE org_arrivals SET state='left' WHERE member=%s",(former,))
            replacement=org_roster.add(db,lineage[-2],"staff","Rejoined worker",
                                       "Researcher","Global",self.p.now)
            row=dict(old_row,member=replacement,reference="rejoined-"+replacement)
            db.execute(f"INSERT INTO org_arrivals({','.join(fields)}) VALUES({','.join('%s' for _ in fields)})",
                       tuple(row[k] for k in fields))
            final,_,_=compare(db)
            self.assertNotIn(old_use,[r["id"] for r in final[1]["events"]])
            with self.assertRaises(store.Conflict):
                resources.inspect(db,self.p.now,self.lead,old_use)
        signed=self.notice()["page"]
        self.assertEqual(signed,final[0][0])

    def test_current_resource_cards_reuse_only_the_verified_reporting_paths(self):
        from studio import org_peer_access, org_roster

        ids = {self.search("Check current references.")["use"]}
        with self.p.db() as db:
            member_scope = org_peer_access.Scope(db,self.p.now,self.actor)
            for resource in ("tools","services"):
                # Same typed receipt producer and current seat binding as the
                # adjacent native category fixture; no external service call.
                ids.add(resources._record(db,member_scope,resource,dict(action="fixture"),
                    "Check current references.","Review summary",[],operation="lineage-"+resource))
        other_grant = self.send(self.other,"catalog")["resources"]["knowledge"]
        outsider = self.send(self.other,"knowledge",grant=other_grant,
            purpose="Check the other department",query="Synthetic local references",ids=[])["use"]
        self.assertEqual({r["id"] for r in self.notice()["page"]["events"]},ids)

        with store.database(self.p.path) as db:
            scope = org_peer_access.Scope(db,self.p.now,self.lead)
            current_scope = (scope,[self.actor,self.outsider,self.lead])
            strict = org_roster._lineage
            review_row = resources._can_review

            # Independently evaluate every canonical row with the original
            # strict rule, not the optimization's verified path set.
            def independent(db,view,row,*,members=None,**kwargs):
                return (view.seat(view.actor).key == json.loads(row["supervisors"]).get(view.actor)
                        and view.seat(row["actor"]) and view.actor in
                        {m["id"] for m in strict(db,row["actor"],members=members)[1:]})

            with patch.object(resources,"_can_review",side_effect=independent):
                expected = resources.overview(db,self.lead,self.p.now,current=current_scope)
            with patch.object(org_roster,"_lineage",wraps=strict) as paths:
                actual = resources.overview(db,self.lead,self.p.now,current=current_scope)
            self.assertEqual(actual,expected)
            self.assertEqual([r["id"] for r in actual["events"]],sorted(ids,reverse=True))
            self.assertNotIn(outsider,{r["id"] for r in actual["events"]})
            self.assertEqual(sum(c.args[1]==self.actor for c in paths.call_args_list),1)
            self.assertTrue(all(c.kwargs["members"] is scope._members for c in paths.call_args_list))

            # A historical receipt still evaluates its current reporting chain
            # and exact recorded supervisor, not any previous current page.
            selected = db.execute("SELECT * FROM org_peer_use WHERE id=%s",(min(ids),)).fetchone()
            with patch.object(org_roster,"_lineage",wraps=strict) as paths:
                self.assertTrue(review_row(db,scope,selected,members=scope._members))
            paths.assert_called_once_with(db,self.actor,members=scope._members)
            wrong_key = dict(selected,supervisors=json.dumps({self.lead:"wrong-seat"}))
            self.assertFalse(review_row(db,scope,wrong_key,members=scope._members))

        preview = self.founder.placements()
        plan = current(preview["packet"])
        plan["Worker"].update(sector="community",manager=plan["Other"]["application"])
        self.p.now += 1
        self.assertEqual(self.founder.place(preview,dict(placements=list(plan.values())),
            operation="lineage-transfer")["changed"],1)
        self.assertFalse(self.notice()["page"].get("events"))
        for event in ids:
            with self.assertRaises(ValueError):
                self.send(self.other,"inspect",id=event)

    def test_current_limit_snapshot_preserves_categories_and_native_read(self):
        from studio import org_peer_access

        def record(resource, operation):
            if resource=="knowledge":
                return self.search()["use"]
            # Preserve the actual receipt binding without invoking a service
            # or tool. The manager sees only typed use metadata.
            with self.p.db() as db:
                scope=org_peer_access.Scope(db,self.p.now,self.actor)
                return resources._record(db,scope,resource,dict(action="fixture"),
                    "Check current references.","Review summary",[],operation=operation)

        def snapshot():
            with store.database(self.p.path) as db:
                return review._view(db,self.lead,self.p.now,standing=True,deployment="offline")

        ids={resource:record(resource,"initial-"+resource) for resource in resources._RESOURCES}
        first=snapshot()
        self.assertEqual(set(first[1]),{f"event:{i}" for i in ids.values()})
        from tests.native_pg_fixture import reopen_workspace
        cold=reopen_workspace(self,self.p.path)
        with store.database(cold) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            with trace_statements() as statements:
                self.assertEqual(review._view(db,self.lead,self.p.now,standing=True,deployment="offline"),first)
            self.assertEqual(sum("WITH pairs(actor,resource,binding)" in q for q in statements),1)
            self.assertTrue(index_exists(db,"org_peer_use_current"))
        # Exact native query semantics remain the same if either physical index
        # is deliberately dropped in this synthetic fixture, with no read DDL.
        for present in ((),("latest",),("current",)):
            with self.p.db() as db:
                for index in ("latest","current"):
                    if index not in present:
                        db.execute("DROP INDEX org_peer_use_"+index)
            with store.database(self.p.path) as db, trace_statements() as statements:
                self.assertEqual(review._view(db,self.lead,self.p.now,standing=True,deployment="offline"),first)
                self.assertEqual(sum("WITH pairs(actor,resource,binding)" in q for q in statements),1)
                self.assertFalse(any(q.lstrip().upper().startswith("CREATE ") for q in statements))
                self.assertEqual(tuple(i for i in ("latest","current") if index_exists(db,"org_peer_use_"+i)),present)
            with self.p.db() as db:
                if "latest" not in present:
                    db.execute("CREATE INDEX org_peer_use_latest ON org_peer_use(binding,id DESC)")
                if "current" not in present:
                    db.execute("CREATE INDEX org_peer_use_current ON org_peer_use(actor,resource,binding,at,id)")

        for resource in resources._RESOURCES:
            event=ids[resource]
            decision=self.choice(f"event:{event}",operation="hold-"+resource)
            self.assertEqual(self.restrict(decision),{"state":"restricted"})
            self.assertEqual(set(snapshot()[1]),{f"event:{i}" for r,i in ids.items() if r!=resource})
            with self.p.db() as db:
                resources.restrict(db,None,self.p.now,event,"restore-"+resource,"Ready for another check.",restore=True)
            # Restore rotates the resource binding, not the historic receipt.
            self.assertNotIn(f"event:{event}",snapshot()[1])
            ids[resource]=record(resource,"fresh-"+resource)
            current=snapshot()
            self.assertEqual(set(current[1]),{f"event:{i}" for i in ids.values()})
            self.assertEqual(self.notice()["page"],current[0])
        with self.p.db() as db:
            db.execute("UPDATE org_members SET role='Changed reviewer role' WHERE id=%s",(self.actor,))
        self.assertFalse(snapshot()[1])

    def test_current_category_latest_id_seek_and_time_fallback(self):
        first = self.search("Current category use.")["use"]
        now = self.p.now

        def read():
            with self.p.db() as db:
                with measure_reads() as work:
                    result=review._view(db,self.lead,self.p.now,standing=True,deployment="offline")
                return result,work.blocks

        def copies(db,event,count,prefix):
            row = db.execute("SELECT * FROM org_peer_use WHERE id=%s",(event,)).fetchone()
            fields = ("at","actor","name","resource","purpose","summary","reference","binding",
                      "supervisors","request","result_digest")
            db.executemany("""INSERT INTO org_peer_use(at,actor,name,resource,purpose,summary,reference,
                binding,supervisors,request,result_digest,operation) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                ((*tuple(row[k] for k in fields),f"{prefix}-{i}") for i in range(count)))

        small = read()
        with self.p.db() as db:
            copies(db,first,12000,"active")
            latest = db.execute("SELECT max(id) FROM org_peer_use").fetchone()[0]
        large = read()
        self.assertEqual(list(large[0][1]),[f"event:{latest}"])
        self.assertLessEqual(large[1],small[1]+30)
        # A real signed use made while the manager is a reader lacks that
        # exact historic supervisor, even though the worker token is unchanged.
        with self.p.db() as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)",(self.lead,))
        hidden = self.search("A use while manager is a reader.")["use"]
        with self.p.db() as db:
            row = db.execute("SELECT binding,supervisors FROM org_peer_use WHERE id=%s",(hidden,)).fetchone()
            self.assertEqual(row["binding"],db.execute("SELECT binding FROM org_peer_use WHERE id=%s",(first,)).fetchone()[0])
            self.assertNotIn(self.lead,json.loads(row["supervisors"]))
            db.execute("DELETE FROM org_reading WHERE member_id=%s",(self.lead,))
        result,ticks = read()
        self.assertEqual(result,large[0])
        self.assertLessEqual(ticks,small[1]+30)
        grant = self.send(self.other,"catalog")["resources"]["knowledge"]
        other = self.send(self.other,"knowledge",grant=grant,purpose="Independent other branch use.",query="Local reference",ids=[])["use"]
        with self.p.db() as db:
            copies(db,other,64,"outsider")
        result,ticks = read()
        self.assertEqual(result,large[0])
        self.assertLessEqual(ticks,small[1]+30)
        self.p.now = now+86401
        expired = read()
        self.assertFalse(expired[0][1])
        self.assertLessEqual(expired[1],small[1]+30)
        self.p.now = now
        with self.p.db() as db:
            db.execute("UPDATE org_peer_use SET at=%s WHERE operation LIKE %s",(now+86401,"active-%"))
        future = read()
        self.assertEqual(list(future[0][1]),[f"event:{first}"])
        # A bulk rewrite of immutable receipt timestamps is a separate
        # MVCC diagnostic, not the append-only healthy read-work contract.
        print(f"Synthetic timestamp rewrite: {future[1]} blocks (healthy bound {small[1]+30})",flush=True)
        with self.p.db() as db:
            db.execute("DROP INDEX org_peer_use_latest")
            db.execute("DROP INDEX org_peer_use_current")
        self.assertEqual(read()[0],future[0])
        with self.p.db() as db:
            self.assertFalse(any(index_exists(db,n) for n in ("org_peer_use_latest","org_peer_use_current")))
        self.search("Fresh current authorized use.")
        with self.p.db() as db:
            self.assertFalse(any(index_exists(db,n) for n in ("org_peer_use_latest","org_peer_use_current")))

    def test_current_category_append_only_future_time_fallback(self):
        first=self.search("Current category use.")["use"]
        now=self.p.now
        def read():
            with self.p.db() as db, measure_reads() as work:
                result=review._view(db,self.lead,self.p.now,standing=True,deployment="offline")
            return result,work.blocks
        small=read()
        self.assertEqual(list(small[0][1]),[f"event:{first}"])
        fields=("at","actor","name","resource","purpose","summary","reference","binding",
                "supervisors","request","result_digest")
        sql="""INSERT INTO org_peer_use(at,actor,name,resource,purpose,summary,reference,
                binding,supervisors,request,result_digest,operation) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"""
        with self.p.db() as db:
            row=dict(db.execute("SELECT * FROM org_peer_use WHERE id=%s",(first,)).fetchone())
            future=dict(row,at=now+86401)
            db.executemany(sql,((*tuple(future[k] for k in fields),f"append-future-{i}") for i in range(12000)))
        large=read()
        self.assertEqual(large[0],small[0])
        self.assertLessEqual(large[1],small[1]+30)
        # Host settlement can change the result digest, but never the
        # indexed receipt timestamp. This synthetic stress changes only
        # the same non-key field, not the signed clock or audience.
        with self.p.db() as db:
            db.execute("UPDATE org_peer_use SET result_digest=%s WHERE operation LIKE %s",("f"*64,"append-future-%"))
        settled=read()
        self.assertEqual(settled[0],small[0])
        self.assertLessEqual(settled[1],small[1]+30)
        # Even if the same binding appeared on a different actor or
        # resource, the bounded head is only a shortlist, never authority.
        other=self.other.sync()["actor"]
        with self.p.db() as db:
            foreign=dict(row,actor=other)
            wrong_resource=dict(row,resource="tools")
            db.executemany(sql,((*tuple(foreign[k] for k in fields),f"foreign-binding-{i}") for i in range(20)))
            db.executemany(sql,((*tuple(wrong_resource[k] for k in fields),f"wrong-resource-binding-{i}") for i in range(20)))
        wrong=read()
        self.assertEqual(wrong[0],small[0])
        self.assertLessEqual(wrong[1],small[1]+30)

    def test_signed_manager_sees_its_branch_without_a_hosted_turn(self):
        with self.p.db() as db, patch.object(cpu, "_View", side_effect=AssertionError("No grants to project")):
            self.assertEqual(cpu.overview(db,self.lead,self.p.now,deployment="offline"),dict(grants=[],jobs=[]))
        self.grant()
        self.search("Check the public glossary.")
        result = self.notice()["page"]
        self.assertEqual(result["events"][0]["actor"],self.actor)
        self.assertEqual(result["grants"][0]["job"]["purpose"],fixture.PURPOSE)
        self.assertFalse(self.notice(self.other)["page"])
        self.assertTrue(self.one("SELECT to_regclass('org_turns') IS NULL"))

    def test_host_incident_window_and_one_voluntary_restriction_without_repeat(self):
        self.grant()
        now = self.p.now
        with self.p.db() as db:
            fixture.sample(db,now,ram_available_mib=300)
            def summary(after):
                return review.notice(db,self.lead,now+after,deployment="offline")["grants"][0]
            self.assertNotIn("alert",summary(24))
            self.assertNotIn("pressure",summary(24))
            self.assertEqual(summary(25)["alert"]["issue"],"Low available memory")
            self.assertNotIn("alert",summary(90))
        self.p.now += 25
        choice = self.choice("grant:1")
        self.assertEqual(self.restrict(choice),{"state":"revoked"})
        self.assertEqual(self.restrict(choice),{"state":"revoked"})
        self.assertEqual(self.one("SELECT state FROM org_peer_cpu_jobs"),"cancelled")
        self.assertNotIn("grants",self.notice()["page"])
        self.assertEqual(self.one("SELECT revoker FROM org_peer_cpu_grants"),self.lead)
        self.assertEqual(self.one("SELECT count(*) FROM org_arrival_receipts WHERE action='resource:supervise'"),1)

    def test_new_job_or_role_change_holds_the_exact_restriction(self):
        self.grant()
        choice = self.choice("grant:1")
        self.job("second")
        self.assertEqual(self.restrict(choice),{"state":"stale"})
        second = self.choice("grant:1",operation="role-review")
        for operation,manager,sector in (("move","Other","community"),("return","Lead","engineering")):
            view = self.founder.placements()
            plan = current(view["packet"])
            plan["Worker"].update(manager=plan[manager]["application"],sector=sector)
            self.founder.place(view,dict(placements=list(plan.values())),operation=operation)
        self.assertEqual(self.restrict(second),{"state":"stale"})
        self.assertFalse(self.one("SELECT revoked FROM org_peer_cpu_grants"))

    def test_rejected_restriction_rolls_back_without_replaying_work(self):
        self.grant()
        choice = self.choice("grant:1")
        def reject(db,*args):
            db.execute("UPDATE org_peer_cpu_grants SET revoked=1")
            raise store.Conflict("Private service details.")
        with patch.object(cpu,"revoke",side_effect=reject):
            self.assertRaises(ValueError,self.restrict,choice)
        self.assertFalse(self.one("SELECT revoked FROM org_peer_cpu_grants"))
        self.assertFalse(self.one("SELECT count(*) FROM org_events WHERE body LIKE '%Private service%'"))

    def test_summary_is_bounded_and_does_not_authorize_unseen_resources(self):
        now = self.p.now
        event = dict(id=1,actor=self.actor,name="Worker",resource="knowledge",at=now,allowed=True,
                     purpose="Compare the glossary.",state="completed",summary="Checked three sources.",
                     request="Sensitive input",body="Raw response")
        rows = [dict(event,id=8,actor=self.outsider),dict(event,id=7,actor="coordinator"),
                dict(event,id=6,at=now-86400),dict(event,id=5,allowed=False),event]
        with patch.object(resources,"overview",return_value=dict(events=rows)):
            offered, = self.notice()["page"]["events"]
            self.assertEqual(offered["id"],1)
            self.assertNotIn("Sensitive input",str(offered))
            self.assertNotIn("Raw response",str(offered))
            rows.extend(dict(event,id=i) for i in range(9,60))
            self.assertEqual(len(self.notice()["page"]["events"]),1)

    def test_same_resource_id_with_changed_purpose_cannot_be_restricted(self):
        event = dict(id=1,actor=self.actor,name="Worker",resource="tools",at=self.p.now,allowed=True,
                     purpose="Check release diagrams.",state="completed",summary="Checked two tools.")
        with (patch.object(resources,"overview",return_value=dict(events=[event])),
              patch.object(resources,"restrict") as restrict):
            choice = self.choice("event:1")
            event.update(purpose="Compare two source documents.")
            self.assertEqual(self.restrict(choice),{"state":"stale"})
            restrict.assert_not_called()

    def test_current_signed_receipt_inspection_restriction_and_replay(self):
        f=self
        p=f.p
        previous=0
        def seed(scale):
            nonlocal previous
            # A legal fixed-depth, bounded-fanout unrelated independent team.
            # No new jobs, tools, permissions or actor activity are invented.
            with p.db() as db:
                for i in range(previous,scale):
                    ident=f"resource-receipt-unrelated-{i}"
                    parent=f.outsider if i<8 else f"resource-receipt-unrelated-{(i-8)//8}"
                    rank="manager" if i<63 else "staff"
                    db.execute("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                        personality,interests,active,created_at) VALUES(%s,%s,'community',%s,%s,'Reviewer','Global','','',1,1)""",
                        (ident,parent,rank,f"Unrelated receipt reviewer {i}"))
                    key=sha256(ident.encode()).hexdigest()
                    db.execute("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires,identity,public_key)
                        VALUES(%s,'placed',%s,%s,'old',1,%s,%s)""",(p.batch,ident,ident,key[:32],key))
                self.assertFalse(db.execute("""SELECT parent_id FROM org_members WHERE active=1 AND parent_id IS NOT NULL
                    GROUP BY parent_id HAVING count(*)>16""").fetchall())
                self.assertFalse(db.execute("""SELECT m.id FROM org_members m JOIN org_members p ON p.id=m.parent_id
                    WHERE m.active=1 AND m.id LIKE 'resource-receipt-unrelated-%%' AND
                    (p.active<>1 OR p.rank NOT IN ('coordinator','manager') OR (p.rank<>'coordinator' AND p.sector<>m.sector))""").fetchall())
                db.execute("ANALYZE org_members,org_arrivals,org_reading,org_peer_positions")
            previous=scale

        first={}
        def observed(label,scale,fn):
            projections=[]
            original=seats._roster_projection
            def projected(db,actors=None):
                result=original(db,actors)
                projections.append((None if actors is None else len(set(actors)),len(result[0])))
                return result
            with measure_reads() as work,patch.object(seats,"_roster_projection",side_effect=projected):
                result=fn()
            print("RESOURCE_RECEIPT_SCOPE",scale,label,projections,work.blocks,flush=True)
            self.assertTrue(projections)
            self.assertTrue(all(count==3 and rows==3 for count,rows in projections),(scale,label,projections))
            self.assertEqual(len(projections),2 if label=="signed-supervisor-restrict" else 1,(scale,label,projections))
            if scale==0:first[label]=work.blocks
            else:self.assertLessEqual(work.blocks,first[label]+100,(scale,label,first[label],work.blocks))
            return result,projections,work.blocks

        def owner_inspect(event):
            with p.db() as db:return resources.inspect(db,p.now,None,event)
        def owner_restore(event,op):
            with p.db() as db:
                return resources.restrict(db,None,p.now,event,op,"Reviewed original exact receipt",restore=True)

        for scale in (0,64,256,512):
            if scale:seed(scale)
            use=f.search("Check one exact reference for review")
            event=use["use"]
            old,_,_=observed("owner-inspect",scale,lambda:owner_inspect(event))
            root,_,_=observed("signed-root-inspect",scale,lambda:f.send(f.founder,"inspect",id=event))
            manager,_,_=observed("signed-supervisor-inspect",scale,lambda:f.send(f.manager,"inspect",id=event))
            self.assertEqual((root,manager),(old,old))
            self.assertEqual(manager["actor"],f.actor)
            self.assertEqual(manager["resource"],"knowledge")
            self.assertTrue(manager["allowed"])
            self.assertFalse(manager["blocked"])
            self.assertNotIn("Unrelated query text",manager["summary"])
            for c in (f.member,f.other):
                with self.assertRaises(ValueError):f.send(c,"inspect",id=event)
                with self.assertRaises(ValueError):f.send(c,"restrict",id=event,operation=f"unauthorized-{scale}",reason="Not authorized")
            op=f"restrict-receipt-scope-{scale}"
            def restrict():return f.send(f.manager,"restrict",id=event,operation=op,reason="Recheck exact current use")
            decision,_,_=observed("signed-supervisor-restrict",scale,restrict)
            self.assertEqual(decision["event"],event)
            self.assertEqual(decision["action"],"restrict")
            replay,_,_=observed("signed-supervisor-replay",scale,restrict)
            self.assertEqual(replay,decision)
            blocked=f.send(f.manager,"inspect",id=event)
            self.assertTrue(blocked["blocked"])
            self.assertFalse(blocked["allowed"])
            self.assertEqual(blocked["reason"],"Recheck exact current use")
            self.assertEqual(blocked,owner_inspect(event))
            self.assertNotIn("knowledge",f.send(f.member,"catalog")["resources"])
            with p.db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM org_peer_rulings WHERE event=%s AND action='restrict'",(event,)).fetchone()[0],1)
            restored,_,_=observed("owner-restore",scale,lambda:owner_restore(event,f"restore-receipt-scope-{scale}"))
            self.assertEqual(restored["event"],event)
            self.assertEqual(restored["action"],"restore")
            past=owner_inspect(event)
            self.assertFalse(past["blocked"])
            self.assertFalse(past["allowed"])
            self.assertEqual(past["result_digest"],old["result_digest"])
            self.assertIn("knowledge",f.send(f.member,"catalog")["resources"])
