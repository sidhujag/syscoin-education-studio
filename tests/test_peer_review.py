"""Signed resource review across a real independently placed hierarchy."""
import os
import json
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, org_peer_compute as cpu, org_peer_resources as resources
from studio import org_peer_review as review, org_store as store
from studio.agent_peers import Client
from studio.agent_store import digest
from tests import test_peer_compute as fixture, test_peer_placement as placement
from tests.independent_fixtures import current, place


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
                work = []
                db.set_progress_handler(lambda:work.append(1) or 0,100)
                try:
                    result = review._view(db,self.lead,self.p.now,standing=True,deployment="offline")
                finally:
                    db.set_progress_handler(None,0)
                return result,len(work)
            before,small = measured()
            columns = "at,actor,name,resource,purpose,summary,reference,binding,supervisors,request,result_digest"
            record = tuple(db.execute(f"SELECT {columns} FROM org_peer_use WHERE actor=? ORDER BY id DESC LIMIT 1",(other,)).fetchone())
            db.executemany(f"INSERT INTO org_peer_use({columns},operation) VALUES({','.join('?' for _ in range(12))})",
                           ((*record,f"archive-{i}") for i in range(12000)))
            after,large = measured()
            self.assertEqual(after,before)
            self.assertLessEqual(large,small+20)
            db.execute("DROP INDEX org_peer_use_current")
            schema = db.execute("PRAGMA schema_version").fetchone()[0]
            self.assertEqual(measured()[0],before)
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],schema)
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_peer_use_current'").fetchone())
        self.assertEqual(self.restrict(old),{"state":"restricted"})
        self.assertEqual(self.restrict(old),{"state":"restricted"})
        self.assertEqual(self.one("SELECT count(*) FROM org_peer_rulings"),1)
        # Ordinary signed record installation restores the optional index.
        grant = self.send(new,"catalog")["resources"]["knowledge"]
        self.send(new,"knowledge",grant=grant,purpose="Current task after role review",query="Synthetic local references",ids=[])
        self.assertEqual(self.one("SELECT count(*) FROM sqlite_master WHERE name='org_peer_use_current'"),1)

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
                work = []
                db.execute("PRAGMA query_only=ON")
                db.set_progress_handler(lambda: work.append(1) or 0, 100)
                try:
                    page = resources.overview(db, self.lead, self.p.now, before=before)
                finally:
                    db.set_progress_handler(None, 0)
                    db.execute("PRAGMA query_only=OFF")
            signed = self.send(self.manager, "overview", **({"before": before} if before else {}))
            self.assertEqual(signed, page)
            self.assertTrue(all(r["actor"] != former_id for r in page["events"]))
            return page, len(work)

        def copies(event, count, prefix):
            with self.p.db() as db:
                row = db.execute("""SELECT at,actor,name,resource,purpose,summary,reference,binding,
                    supervisors,request,result_digest FROM org_peer_use WHERE id=?""", (event,)).fetchone()
                db.executemany("""INSERT INTO org_peer_use(at,actor,name,resource,purpose,summary,
                    reference,binding,supervisors,request,result_digest,operation) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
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
            schema = db.execute("PRAGMA schema_version").fetchone()[0]
        self.assertEqual(measure()[0], dense)
        self.assertEqual(measure(dense["before"])[0], second)
        with self.p.db() as db:
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0], schema)
            self.assertFalse(db.execute("""SELECT 1 FROM sqlite_master WHERE name IN
                ('org_peer_use_current','org_peer_use_latest','org_active_role')""").fetchone())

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
            statements=[]
            prior=db.total_changes
            db.set_trace_callback(statements.append)
            try:
                result=(review._view(db,self.lead,self.p.now,standing=True,deployment="offline"),
                        resources.overview(db,self.lead,self.p.now))
            finally:
                db.set_trace_callback(None)
            self.assertEqual(db.total_changes,prior)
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
            sample=dict(db.execute("SELECT * FROM org_arrivals WHERE member=? AND state='placed'",(self.actor,)).fetchone())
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
                db.execute(f"INSERT INTO org_arrivals({','.join(fields)}) VALUES({','.join('?' for _ in fields)})",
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
                statements=[]
                db.set_trace_callback(statements.append)
                try:
                    value=review._view(db,self.lead,self.p.now,standing=True,deployment="offline")
                finally:
                    db.set_trace_callback(None)
                return (value,sum("SELECT * FROM org_peer_limits" in sql for sql in statements),
                        sum("org_peer_use_latest" in sql and "LIMIT 16" in sql for sql in statements))
            with patch.object(resources,"_limit",scalar):
                prior,queries,_=limits_read()
            current,batched,heads=limits_read()
            self.assertEqual(current,prior)
            self.assertGreater(queries,200)
            self.assertEqual(batched,1)
            self.assertEqual(heads,1)
            leaf=leaves[-1]
            def path():
                scope=org_peer_access.Scope(db,self.p.now,self.lead)
                return scope._members
            self.assertEqual([r["id"] for r in strict(db,leaf)],
                             [r["id"] for r in strict(db,leaf,members=path())])
            # A fresh snapshot after a new role has the new seat pin, so
            # existing receipts are never presented as current authority.
            db.execute("UPDATE org_members SET role='Different current role' WHERE id=?",(lineage[-1],))
            changed,_,_=compare(db)
            self.assertNotEqual(dense[0],changed[0])
            # Keep the strict invalid-parent/sector checks, not merely
            # Scope.seat's digest or a generic ancestor-membership test.
            for column,value in (("parent_id",leaf),("sector","different")):
                db.execute("SAVEPOINT invalid_lineage")
                try:
                    db.execute(f"UPDATE org_members SET {column}=? WHERE id=?",(value,lineage[-1]))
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
            db.execute("INSERT INTO org_reading(member_id) VALUES(?)",(reader,))
            after_reader,_,_=compare(db)
            self.assertNotIn(reader,[r["actor"] for r in after_reader[0][0]["events"]])
            former=leaves[-7]
            old_use=db.execute("SELECT id FROM org_peer_use WHERE actor=?",(former,)).fetchone()[0]
            old_row=dict(db.execute("SELECT * FROM org_arrivals WHERE member=?",(former,)).fetchone())
            org_roster.retire(db,former,"Left",self.p.now)
            db.execute("UPDATE org_arrivals SET state='left' WHERE member=?",(former,))
            replacement=org_roster.add(db,lineage[-2],"staff","Rejoined worker",
                                       "Researcher","Global",self.p.now)
            row=dict(old_row,member=replacement,reference="rejoined-"+replacement)
            db.execute(f"INSERT INTO org_arrivals({','.join(fields)}) VALUES({','.join('?' for _ in fields)})",
                       tuple(row[k] for k in fields))
            final,_,_=compare(db)
            self.assertNotIn(old_use,[r["id"] for r in final[1]["events"]])
            with self.assertRaises(store.Conflict):
                resources.inspect(db,self.p.now,self.lead,old_use)
        signed=self.notice()["page"]
        self.assertEqual(signed,final[0][0])

    def test_current_limit_snapshot_preserves_categories_and_legacy_scalar_read(self):
        from contextlib import closing
        import sqlite3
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
        with store.database(self.p.path) as db:
            image=db.serialize()
        # A restored pre-limit snapshot and a direct autocommit reader
        # both preserve the original revision-zero receipt scope.
        for legacy in (False,True):
            with closing(sqlite3.connect(":memory:")) as db:
                db.row_factory=sqlite3.Row
                db.deserialize(image)
                if legacy:
                    db.execute("DROP TABLE org_peer_limits")
                schema=db.execute("PRAGMA schema_version").fetchone()[0]
                db.execute("PRAGMA query_only=ON")
                self.assertFalse(db.in_transaction)
                statements=[]
                db.set_trace_callback(statements.append)
                self.assertEqual(review._view(db,self.lead,self.p.now,standing=True,deployment="offline"),first)
                self.assertEqual(sum("org_peer_use_latest" in sql and "LIMIT 16" in sql for sql in statements),3)
                db.execute("BEGIN")
                statements.clear()
                self.assertEqual(review._view(db,self.lead,self.p.now,standing=True,deployment="offline"),first)
                self.assertEqual(sum("org_peer_use_latest" in sql and "LIMIT 16" in sql for sql in statements),1)
                db.set_trace_callback(None)
                self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],schema)
                self.assertEqual(resources.seats.installed(db,"org_peer_limits"),not legacy)

        # A retained ledger can lack either optional index. Without the
        # time-range index, keep original scalar seeks and exact scope.
        for present in ((),("latest",),("current",)):
            with self.p.db() as db:
                for index in ("latest","current"):
                    if index not in present:
                        db.execute("DROP INDEX org_peer_use_"+index)
                schema=db.execute("PRAGMA schema_version").fetchone()[0]
                statements=[]
                db.set_trace_callback(statements.append)
                try:
                    self.assertEqual(review._view(db,self.lead,self.p.now,standing=True,deployment="offline"),first)
                finally:
                    db.set_trace_callback(None)
                batch=sum("WITH pairs(actor,resource,binding)" in sql for sql in statements)
                scalar=sum("FROM org_peer_use WHERE id=coalesce(" in sql for sql in statements)
                self.assertEqual((batch,scalar),(1,0) if "current" in present else (0,3))
                heads=sum("org_peer_use_latest" in sql and "LIMIT 16" in sql for sql in statements)
                self.assertEqual(heads,3 if "latest" in present else 0)
                self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],schema)
                resources._install(db)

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
            db.execute("UPDATE org_members SET role='Changed reviewer role' WHERE id=?",(self.actor,))
        self.assertFalse(snapshot()[1])

    def test_current_category_latest_id_seek_and_time_fallback(self):
        first = self.search("Current category use.")["use"]
        now = self.p.now

        def read():
            with self.p.db() as db:
                ticks = []
                db.execute("PRAGMA query_only=ON")
                db.set_progress_handler(lambda:ticks.append(1) or 0,100)
                try:
                    result = review._view(db,self.lead,self.p.now,standing=True,deployment="offline")
                finally:
                    db.set_progress_handler(None,0)
                    db.execute("PRAGMA query_only=OFF")
                return result,len(ticks)

        def copies(db,event,count,prefix):
            row = db.execute("SELECT * FROM org_peer_use WHERE id=?",(event,)).fetchone()
            fields = ("at","actor","name","resource","purpose","summary","reference","binding",
                      "supervisors","request","result_digest")
            db.executemany("""INSERT INTO org_peer_use(at,actor,name,resource,purpose,summary,reference,
                binding,supervisors,request,result_digest,operation) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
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
            db.execute("INSERT INTO org_reading(member_id) VALUES(?)",(self.lead,))
        hidden = self.search("A use while manager is a reader.")["use"]
        with self.p.db() as db:
            row = db.execute("SELECT binding,supervisors FROM org_peer_use WHERE id=?",(hidden,)).fetchone()
            self.assertEqual(row["binding"],db.execute("SELECT binding FROM org_peer_use WHERE id=?",(first,)).fetchone()[0])
            self.assertNotIn(self.lead,json.loads(row["supervisors"]))
            db.execute("DELETE FROM org_reading WHERE member_id=?",(self.lead,))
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
            db.execute("UPDATE org_peer_use SET at=? WHERE operation LIKE 'active-%'",(now+86401,))
        future = read()
        self.assertEqual(list(future[0][1]),[f"event:{first}"])
        self.assertLessEqual(future[1],small[1]+30)
        with self.p.db() as db:
            db.execute("DROP INDEX org_peer_use_latest")
            db.execute("DROP INDEX org_peer_use_current")
        self.assertEqual(read()[0],future[0])
        with self.p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name IN ('org_peer_use_latest','org_peer_use_current')").fetchone())
        self.search("Fresh current authorized use.")
        with self.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM sqlite_master WHERE name IN ('org_peer_use_latest','org_peer_use_current')").fetchone()[0],2)

    def test_signed_manager_sees_its_branch_without_a_hosted_turn(self):
        self.grant()
        self.search("Check the public glossary.")
        result = self.notice()["page"]
        self.assertEqual(result["events"][0]["actor"],self.actor)
        self.assertEqual(result["grants"][0]["job"]["purpose"],fixture.PURPOSE)
        self.assertFalse(self.notice(self.other)["page"])
        self.assertEqual(self.one("SELECT count(*) FROM org_turns"),0)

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


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use an isolated PostgreSQL workspace.")
class PostgresReview(Review):
    def setUp(self):
        super().setUp()
        from studio import pg_workspace
        from tests.pg_fixture import pg_pool
        pool = self.enterContext(pg_pool())
        with patch.object(pg_workspace,"_initial_image",return_value=self.p.path.read_bytes()):
            self.p.path = self.p.service.swarm.db_path = pg_workspace.Workspace(pool,None)
