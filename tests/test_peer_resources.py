"""A never-started Studio, two independent signers and the real owner routes."""
from copy import deepcopy
import os
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch
from tests.native_pg_metrics import measure_reads,trace_statements,index_exists

from studio import agent_arrival, agent_resources, cloud, org_arrivals, org_knowledge, org_peer_resources, org_store, org_team_plan
from studio.agent import Agent
from studio.agent_peer_compute import Client as Compute
from studio.agent_resources import Client
from tests.borrowed_fixture import setup_fixture
from tests import test_independent_founder as independent, test_peer_compute as cpu
from tests.test_agent_arrival import PROFILE
from tests.test_peer_placement import chart
from tests.test_peer_records import need, recipe


class Resources(TestCase):
    def setUp(self):
        self.f = f = independent.Independent()
        setup_fixture(self,f)
        self.enterContext(patch.object(cloud, "time", SimpleNamespace(time=lambda: f.now)))
        f.join(f.invite())
        f.api(dict(action="access",enabled=True,goal="Read a build log",preview=f.api()["access"]["preview"]))
        self.batch=f.api()["batch"]
        token=f.api(dict(action="invite",batch=self.batch))["invitation"]
        self.agent=Agent.create(f.root/"lin","Lin")
        agent_arrival.join(self.agent,token,dict(PROFILE,name="Lin"),f.send)
        def place(action,**payload):
            return agent_arrival.call(f.agent,"placement",dict(action=action,**payload),f.send)["result"]
        preview=place("preview")
        place("apply",stamp=preview["stamp"],grant=preview["grant"],operation="place",
              plan=chart(preview["packet"]))
        self.member=agent_arrival.call(self.agent,"status",{},f.send)["member"]
        # Some synthetic notes belong to a deliberately different, vacant department.
        with f.db(True) as db:
            org_team_plan.replace(db,[dict(name="engineering",purpose="Synthetic separate shelf.")],initial=True)
        self.reader=Client(self.agent,f.send)
        self.manager=Client(f.agent,f.send)

    def tearDown(self):
        self.f.service.swarm.org_api_request.assert_not_called()
        with self.f.db() as db:
            self.assertFalse(org_store.settings(db)["enabled"])
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def board(self, before=0):
        headers={"X-Studio-Request":"1","Origin":self.f.service.config.origin}
        query="/api/studio?op=peers&resource=uses"+(f"&before={before}" if before else "")
        result=self.f.http.get(query,headers=headers)
        self.assertEqual(result.status_code,200)
        self.assertIn("no-store",result.headers["cache-control"])
        return result.json()

    def read(self,grant=None):
        return self.reader.knowledge(grant=grant or self.reader.catalog()["resources"]["knowledge"],
                         purpose="Check compiler versions",query="Compiler")

    def test_signed_scope_result_and_verifiable_history(self):
        with self.f.db(True) as db:
            def note(value,**kw):
                return org_knowledge.remember(db,sector="engineering",title="Compiler",
                    body=value,source="Build log",kind="note",now=self.f.now,**kw)
            shared=note("Version 22",shared=True)
            note("Personal",member_id="coordinator")
            note("Other branch")
        result=self.read()
        self.assertEqual([r["body"] for r in result["notes"]],["Version 22"])
        with self.f.db(True) as db:
            org_knowledge.withdraw(db,shared,now=self.f.now)
        self.assertEqual(self.read()["notes"],[])
        receipt=self.manager.inspect(result["use"])
        self.assertEqual(receipt["actor"],self.member)
        self.assertEqual(receipt["request"]["data"]["purpose"],"Check compiler versions")
        self.assertNotIn("Version 22",str(receipt))
        self.assertEqual(receipt["result_digest"],agent_resources.digest(result["notes"]))
        changed=deepcopy(receipt)
        changed["purpose"]="Different purpose"
        with self.assertRaises(ValueError):
            agent_resources.verify(changed,workspace=self.reader.workspace,event=result["use"])
        with self.assertRaises(ValueError):
            self.reader.inspect(result["use"])

    def test_restriction_after_restart_is_specific_and_owner_can_restore(self):
        f=self.f
        token=self.reader.catalog()["resources"]["knowledge"]
        id=self.read(token)["use"]
        action=dict(operation="restrict",reason="Repeated stale requests")
        receipt=self.manager.restrict(id,**action)
        manager=Client(Agent(f.root/"personal"),f.send)
        self.assertEqual(receipt,manager.restrict(id,**action))
        with self.assertRaises(ValueError):
            self.read(token)
        event,=self.board()["events"]
        self.assertTrue(event["blocked"])
        self.assertFalse(event["allowed"])
        self.assertEqual(event["reason"],action["reason"])
        self.assertNotIn("knowledge", self.reader.catalog()["resources"])
        self.assertIn("tools", self.reader.catalog()["resources"])
        request=dict(action="resource_restore",batch=self.batch,id=id,operation="restore",
                     reason="Corrected the method")
        f.api(dict(request,batch="older"),expected=409)
        f.api(request)
        f.api(request)
        with self.assertRaises(ValueError):
            self.read(token)
        self.assertFalse(self.board()["events"][0]["blocked"])
        fresh=self.read()["use"]
        self.assertGreater(fresh,id)
        f.api(dict(request,action="resource_restrict",operation="hold",id=fresh))
        self.assertNotIn("knowledge", self.reader.catalog()["resources"])

    def test_private_review_and_method_are_separate(self):
        self.manager.conversations()
        with self.assertRaises(ValueError):
            self.reader.conversations()
        peer=self.reader.sync()["grant"]
        mine=self.manager.sync()["grant"]
        task=self.reader.publish(need(),grant=peer,operation="need")
        item=self.manager.publish(recipe(task["id"]),grant=mine,operation="recipe")
        received=self.reader.fetch(item["id"],grant=peer,purpose="Compare parsing methods")
        self.assertEqual(received["record"]["id"],item["id"])
        use,=self.manager.overview()["events"]
        self.assertEqual(use["resource"],"tools")
        self.assertEqual(self.manager.inspect(use["id"])["request"]["action"],"board")
        self.manager.restrict(use["id"],operation="hold",reason="Retest method")
        with self.assertRaises(ValueError):
            self.reader.fetch(item["id"],grant=peer)
        self.read()

    def test_owner_pages_and_pause(self):
        for _ in range(17):
            self.read()
        first=self.board()
        self.assertEqual(len(first["events"]),16)
        last=self.board(first["before"])
        self.assertEqual([e["id"] for e in last["events"]],[1])
        self.assertEqual(last["before"],0)
        f=self.f
        f.api(dict(action="access",enabled=False,goal="Read a build log",preview=f.api()["access"]["preview"]))
        self.assertTrue(all(not r["allowed"] for r in self.board()["events"]))
        with self.assertRaises(ValueError):
            self.manager.overview()

    def test_owner_receipt_page_reuses_current_actor_category_facts(self):
        from studio.app_resources import owner_uses
        from tests.independent_fixtures import current
        f=self.f
        # A full page of actual signed users, not synthetic authority rows.
        agents=[]
        for i in range(15):
            name=f"Resource reviewer {i}"
            with f.db(True) as db:
                token=org_arrivals.invite(db,f.now,batch=self.batch)
            agent=Agent.create(f.root/name,name)
            self.assertEqual(agent_arrival.join(agent,token,dict(PROFILE,name=name),f.send)["state"],"submitted")
            agents.append(agent)
        preview=agent_arrival.call(f.agent,"placement",dict(action="preview"),f.send)["result"]
        receipt=agent_arrival.call(f.agent,"placement",dict(action="apply",operation="owner-page-users",
            grant=preview["grant"],stamp=preview["stamp"],plan=chart(preview["packet"])),f.send)["result"]
        self.assertEqual(receipt["placed"],15)
        uses={}
        for agent in agents:
            client=Client(agent,f.send)
            actor=agent_arrival.call(agent,"status",{},f.send)["member"]
            uses[actor]=client.knowledge(grant=client.catalog()["resources"]["knowledge"],
                purpose="Check public reference",query="Compiler")["use"]
        knowledge=self.read()["use"]
        peer=self.reader.sync()["grant"]
        task=self.reader.publish(need(),grant=peer,operation="owner-page-need")
        item=self.manager.publish(recipe(task["id"]),grant=self.manager.sync()["grant"],operation="owner-page-recipe")
        self.reader.fetch(item["id"],grant=peer,purpose="Compare parsing methods")
        with f.db() as db,patch.object(org_peer_resources,"_limits",wraps=org_peer_resources._limits) as batch:
            with trace_statements() as sql:
                page=owner_uses(db,f.now)
            self.assertEqual(len(page["events"]),16)
            self.assertEqual(len({(r["actor"],r["resource"]) for r in page["events"]}),16)
            self.assertTrue(all(r["allowed"] for r in page["events"]))
            self.assertEqual(batch.call_count,1)
            self.assertEqual(set(batch.call_args.args[1]),{r["actor"] for r in page["events"]})
            self.assertFalse(any("SELECT * FROM org_peer_limits WHERE actor=%s AND resource=%s" in q for q in sql))
            self.assertLess(len(sql),20)
        self.assertEqual(self.board(),page)
        with f.db() as db,patch.object(org_peer_resources,"_limits",wraps=org_peer_resources._limits) as batch:
            earlier=owner_uses(db,f.now,before=page["before"])
            self.assertEqual([r["id"] for r in earlier["events"]],[next(iter(uses.values()))])
            self.assertNotIn(earlier["events"][0]["actor"],{r["actor"] for r in page["events"]})
            batch.assert_not_called()  # One current pair keeps its original seek.
        with org_store.database(f.path,write=True,scoped=True) as db:
            self.assertFalse(db.repeatable_snapshot)
            with trace_statements() as sql:
                self.assertEqual(owner_uses(db,f.now),page)
            self.assertEqual(sum("SELECT * FROM org_peer_limits WHERE actor=%s AND resource=%s" in q for q in sql),16)
        request=dict(action="resource_restrict",batch=self.batch,id=knowledge,operation="owner-page-hold",reason="Recheck exact source")
        f.api(request)
        event=next(r for r in self.board()["events"] if r["id"]==knowledge)
        self.assertTrue(event["blocked"])
        self.assertFalse(event["allowed"])
        self.assertEqual(event["reason"],request["reason"])
        self.assertTrue(next(r for r in self.board()["events"] if r["resource"]=="tools")["allowed"])
        f.api(dict(request,action="resource_restore",operation="owner-page-restore",reason="Corrected"))
        fresh=self.read()["use"]
        self.assertEqual(self.board()["events"][0]["id"],fresh)
        self.assertFalse(next(r for r in self.board()["events"] if r["id"]==knowledge)["allowed"])
        # A later signed role change does not transfer or revive history.
        moved=agents[-1]
        actor=agent_arrival.call(moved,"status",{},f.send)["member"]
        preview=agent_arrival.call(f.agent,"placement",dict(action="preview"),f.send)["result"]
        plan=current(preview["packet"])
        plan[moved.name]["role"]="Revised reviewer"
        agent_arrival.call(f.agent,"placement",dict(action="apply",operation="owner-page-new-role",
            grant=preview["grant"],stamp=preview["stamp"],plan=dict(placements=list(plan.values()))),f.send)
        self.assertFalse(next(r for r in self.board()["events"] if r["id"]==uses[actor])["allowed"])
        f.api(dict(action="access",enabled=False,goal="Read a build log",preview=f.api()["access"]["preview"]))
        self.assertFalse(any(r["allowed"] for r in self.board()["events"]))
        f.smtp.assert_not_called()

    def test_older_use_pages_seek_before_newer_receipts(self):
        from studio.app_resources import owner_uses

        for _ in range(18):
            self.read()
        old = 17

        def read():
            with self.f.db() as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                with measure_reads() as work:
                    rows = (owner_uses(db,self.f.now,before=old),
                            org_peer_resources.overview(db,"coordinator",self.f.now,before=old),
                            owner_uses(db,self.f.now,before=1),
                            org_peer_resources.overview(db,"coordinator",self.f.now,before=1))
                return rows,work.blocks

        initial, small = read()
        self.assertEqual([r["id"] for r in initial[0]["events"]], list(range(16, 0, -1)))
        self.assertEqual(initial[0]["events"], initial[1]["events"])
        self.assertEqual(initial[2]["events"], [])
        self.assertEqual(initial[3], {"events": [], "before": 0})
        with self.f.db(True) as db:
            # Keep the exact signed old page. Model a much newer settled
            # ledger without making thousands of network or model requests.
            db.execute("""WITH RECURSIVE copies(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM copies WHERE n<12000)
                INSERT INTO org_peer_use(at,actor,name,resource,purpose,summary,reference,binding,supervisors,
                    request,result_digest,operation)
                SELECT u.at,u.actor,u.name,u.resource,u.purpose,u.summary,u.reference,u.binding,
                    CASE WHEN n%2=0 THEN '{}' ELSE u.supervisors END, u.request,u.result_digest,'fixture-later-'||n
                    FROM copies JOIN org_peer_use u ON u.id=18 ORDER BY n""")
            db.execute("ANALYZE org_peer_use")
        after, large = read()
        self.assertEqual(after, initial)
        self.assertLess(large, small+100)
        self.assertEqual(self.board(old), initial[0])
        self.assertEqual(self.manager.overview(before=old), initial[1])
        self.assertEqual([r["id"] for r in self.board()["events"]], list(range(12018, 12002, -1)))
        latest = self.manager.overview(before=0)
        self.assertEqual([r["id"] for r in latest["events"]], list(range(12017, 11985, -2)))
        with self.f.db() as db:
            for cursor in (-1, True, "17", None, 2**53):
                with self.assertRaises(ValueError):
                    org_peer_resources.overview(db, None, self.f.now, before=cursor)
        with self.assertRaises(ValueError):
            self.reader.overview(before=old)

    def test_owner_approves_and_checks_one_cpu_request(self):
        f=self.f
        with f.db(True) as db:
            cpu.sample(db,f.now)
        actor=next(r for r in f.api()["compute"]["actors"] if r["actor"]==self.member)
        grant=f.api(dict(action="compute_grant",batch=self.batch,actor=self.member,scope=actor["scope"],
                         slot=cpu.SLOT,revision=1,limit=2,minutes=20,operation="grant"))["compute"]["grants"][0]
        client=Compute(self.agent,f.send)
        token=client.status()["grants"][0]["grant"]
        job=client.submit(grant=token,purpose=cpu.PURPOSE,program=cpu.PROGRAM,operation="sample")
        snapshot=f.api(dict(action="compute_inspect",batch=self.batch,id=job["id"]))
        self.assertEqual(snapshot["inspection"]["purpose"],cpu.PURPOSE)
        self.assertEqual(snapshot["inspection"]["request"]["data"]["program"],cpu.PROGRAM)
        f.api(dict(action="compute_revoke",batch=self.batch,id=grant["id"],operation="cancel"))
        with self.assertRaises(ValueError):
            client.submit(grant=token,purpose=cpu.PURPOSE,program=cpu.PROGRAM,operation="other")


class SignedReviewScope(TestCase):
    def _held_reason_archive(self):
        from tests.test_peer_records import SignedRecords
        fixture=SignedRecords()
        self.addCleanup(fixture.doCleanups)
        fixture.start()
        w=fixture.w
        reader=Client(w.reopen(1),w.transport)
        manager=w.leads["engineering"].work
        other=w.leads["marketing"].work
        grant=reader.catalog()["resources"]["knowledge"]
        event=reader.knowledge(grant=grant,purpose="Check public reference",query="Orchard")["use"]
        rule=dict(operation="hold-sample",reason="Recheck public reference")
        manager.restrict(event,**rule)
        with w.db() as db:
            manager_id=db.execute("SELECT parent_id FROM org_members WHERE id=%s",(w.members[1],)).fetchone()[0]
        index="org_peer_ruling_event"

        def installed(db):
            return index_exists(db,index)

        def inspect():
            with w.db() as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                with measure_reads() as work:
                    result=org_peer_resources.inspect(db,w.now,None,event)
                return result,work.blocks

        original,ticks=inspect()
        self.assertTrue(original["blocked"])
        self.assertEqual(original["reason"],rule["reason"])
        self.assertEqual(manager.inspect(event),original)
        fixture.reject(other.inspect,event)
        count=24000
        # Synthetic retained terminal use/ruling pairs, distinct historical
        # bindings and operations. No new authority or actual service work.
        with w.db(write=True) as db:
            self.assertTrue(installed(db))
            db.execute("""WITH RECURSIVE seq(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM seq WHERE i<%s)
                INSERT INTO org_peer_use(at,actor,name,resource,purpose,summary,reference,binding,
                    supervisors,request,result_digest,operation)
                SELECT at,actor,name,resource,purpose,summary,reference,'historic-'||i,
                    supervisors,request,result_digest,'archive-'||i
                FROM org_peer_use CROSS JOIN seq WHERE id=%s""",(count,event))
            db.execute("""INSERT INTO org_peer_rulings(at,actor,operation,event,reason,action)
                SELECT at,'owner','archive-'||id,id,'Synthetic historical ruling','restrict'
                FROM org_peer_use WHERE id>%s""",(event,))
            db.execute("ANALYZE org_peer_use,org_peer_rulings")
        exact,work=inspect()
        self.assertEqual(exact,original)
        self.assertLessEqual(work,ticks+20,(ticks,work))

        # A read never changes schema even if the test removes an index.
        # The actual native workspace installs it once; restoring an index
        # is test setup, no signed request recreates compatibility structures.
        with w.db(write=True) as db:
            db.execute("DROP INDEX org_peer_ruling_event")
        without,scan_work=inspect()
        self.assertEqual(without,original)
        self.assertGreater(scan_work,work*2)
        with w.db() as db:
            self.assertFalse(installed(db))
        with w.db(write=True) as db:
            db.execute("CREATE INDEX org_peer_ruling_event ON org_peer_rulings(event,id DESC)")
        with self.assertRaisesRegex(RuntimeError,"rollback"):
            with w.db(write=True) as db:
                with measure_reads():
                    org_peer_resources.restrict(db,manager_id,w.now,event,**rule)
                self.assertTrue(installed(db))
                raise RuntimeError("rollback")
        with w.db() as db:
            self.assertTrue(installed(db))
        self.assertEqual(inspect()[0],original)
        manager.restrict(event,**rule)
        with w.db(write=True) as db:
            with trace_statements() as statements:
                org_peer_resources.restrict(db,manager_id,w.now,event,**rule)
            self.assertFalse(any("CREATE INDEX" in sql and index in sql for sql in statements))
        final,final_work=inspect()
        self.assertEqual(final,original)
        self.assertLessEqual(final_work,ticks+20,(ticks,final_work))
        fixture.reject(other.inspect,event)
        with w.db(write=True) as db:
            with self.assertRaises(org_store.Conflict):
                org_peer_resources.restrict(db,manager_id,w.now,event,
                    operation="invalid-release",reason="Reviewed",restore=True)
            org_peer_resources.restrict(db,None,w.now,event,
                operation="clear-hold",reason="Reviewed",restore=True)
        restored=manager.inspect(event)
        self.assertFalse(restored["blocked"])
        self.assertFalse(restored["allowed"])
        self.assertEqual(restored["reason"],"")
        self.assertIn("knowledge",reader.catalog()["resources"])

    def test_held_resource_reason_seeks_exact_ruling(self):
        self._held_reason_archive()


    def _review_history(self):
        from tests.independent_fixtures import current
        from tests.test_peer_records import SignedRecords
        fixture = SignedRecords()
        self.addCleanup(fixture.doCleanups)
        fixture.start()
        w = fixture.w
        reader = Client(w.reopen(1), w.transport)
        manager = w.leads["engineering"].work
        other = w.leads["marketing"].work
        root = w.founder.work
        with w.db(write=True) as db:
            shared = org_knowledge.remember(db, sector="engineering", title="Compiler", body="Version 22",
                                            source="Build log", kind="note", now=w.now, shared=True)
        visible, payloads = True, {}

        def use(grant):
            result = reader.knowledge(grant=grant, purpose="Check compiler versions", query="Compiler")
            self.assertEqual([row["body"] for row in result["notes"]], ["Version 22"] if visible else [])
            payloads[result["use"]] = result["notes"]
            return result["use"]

        def review(fn, *args, **kwargs):
            # The genuine signed ingress already resolves the current full
            # roster, current placement and shared permission in this read.
            with patch.object(org_peer_resources, "_scope", wraps=org_peer_resources._scope) as scope:
                result = fn(*args, **kwargs)
            self.assertEqual(scope.call_count, 1)
            return result

        grant = reader.catalog()["resources"]["knowledge"]
        ids = [use(grant) for _ in range(18)]
        page = review(manager.overview)
        self.assertEqual([r["id"] for r in page["events"]], ids[:1:-1])
        earlier = review(manager.overview, before=page["before"])
        self.assertEqual([r["id"] for r in earlier["events"]], ids[1::-1])
        self.assertEqual(earlier["before"], 0)
        receipt = review(manager.inspect, ids[0])
        self.assertEqual(receipt["actor"], w.members[1])
        self.assertEqual(receipt["result_digest"], agent_resources.digest(payloads[ids[0]]))
        self.assertNotIn("Version 22", str(receipt))
        self.assertTrue(receipt["allowed"])
        with w.db() as db:
            self.assertEqual(page, org_peer_resources.overview(db, None, w.now))
            self.assertEqual(receipt, org_peer_resources.inspect(db, w.now, None, ids[0]))
        self.assertEqual(review(other.overview), {"events": [], "before": 0})
        fixture.reject(other.inspect, ids[0])
        fixture.reject(reader.overview)
        fixture.reject(reader.inspect, ids[0])

        # A later signed reporting-line move must not reuse a prior request's
        # view, transfer historical receipts or retain their executable permits.
        fixture.move_reader("marketing")
        with w.db(write=True) as db:
            org_knowledge.withdraw(db, shared, now=w.now)
        visible = False
        self.assertEqual(review(manager.overview), {"events": [], "before": 0})
        self.assertEqual(review(other.overview), {"events": [], "before": 0})
        fixture.reject(manager.inspect, ids[0])
        fixture.reject(other.inspect, ids[0])
        historic = review(root.inspect, ids[0])
        self.assertFalse(historic["allowed"])
        self.assertEqual(historic["result_digest"], receipt["result_digest"])
        fresh = use(reader.catalog()["resources"]["knowledge"])
        self.assertEqual([r["id"] for r in review(other.overview)["events"]], [fresh])
        self.assertTrue(review(other.inspect, fresh)["allowed"])

        # The supervisor remains the same person but receives a different
        # reporting role; old receipt keys remain historical, not permission.
        w.now += 1
        view = root.placements()
        plan = current(view["packet"])
        plan["Marketing lead"]["role"] = "Quality manager"
        root.place(view, dict(placements=list(plan.values())), operation="new-review-role")
        self.assertEqual(review(other.overview), {"events": [], "before": 0})
        fixture.reject(other.inspect, fresh)
        self.assertFalse(review(root.inspect, fresh)["allowed"])
        renewed = use(reader.catalog()["resources"]["knowledge"])
        self.assertEqual([r["id"] for r in review(other.overview)["events"]], [renewed])
        self.assertTrue(review(other.inspect, renewed)["allowed"])

        w.share(False)
        fixture.reject(other.overview)
        fixture.reject(root.inspect, renewed)
        with w.db() as db:
            self.assertFalse(org_peer_resources.inspect(db, w.now, None, renewed)["allowed"])
        w.share(True)
        latest = use(reader.catalog()["resources"]["knowledge"])
        events = review(other.overview)["events"]
        self.assertEqual([r["id"] for r in events], [latest, renewed])
        self.assertEqual([r["allowed"] for r in events], [True, False])
        self.assertFalse(review(other.inspect, renewed)["allowed"])
        self.assertTrue(review(other.inspect, latest)["allowed"])
        w.service.swarm.org_api_request.assert_not_called()

    def test_signed_read_reuses_validated_resource_scope(self):
        self._review_history()


class ActorResourceScope(TestCase):
    def fixture(self):
        from tests.test_peer_review import Review
        f=Review()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.f=f
        self.p=f.p
        self.reader=Client(f.member.agent,self.p.exchange)
        self.manager=Client(f.manager.agent,self.p.exchange)
        self.root=Client(f.founder.agent,self.p.exchange)
        self.other=Client(f.other.agent,self.p.exchange)

    def test_standalone_token_and_receipt_supervisors_reuse_current_lineage(self):
        self.fixture()
        with self.p.db() as db:
            wide=org_peer_resources._scope(db,self.p.now,self.f.actor)
            fresh={r["id"]:s.key for r in org_peer_resources.org_roster._lineage(db,self.f.actor)[1:]
                   if (s:=wide.eligible_seat(r["id"]))}
            for actor in (self.f.actor,wide._members[self.f.actor]["parent_id"],"no-such-current-seat"):
                scope=org_peer_resources._scope(db,self.p.now,actor)
                for resource in ("knowledge","tools","services"):
                    expected=org_peer_resources._token(db,scope,resource)
                    with patch.object(org_peer_resources,"_scope",wraps=org_peer_resources._scope) as select:
                        self.assertEqual(org_peer_resources.token(db,self.p.now,actor,resource),expected)
                    select.assert_called_once_with(db,self.p.now,actor,actor_only=True)
            with patch.object(org_peer_resources.org_roster,"_lineage",
                              wraps=org_peer_resources.org_roster._lineage) as lineage:
                self.assertEqual(org_peer_resources._managers(db,wide),fresh)
            lineage.assert_called_once_with(db,wide.actor,members=wide._members)

    def test_catalog_knowledge_use_exact_current_actor_lineage_not_other_teams(self):
        from tests.independent_fixtures import current, place
        from tests.native_signed_checks import measured
        self.fixture()
        p,f=self.p,self.f
        extra=[f"Unrelated scope {i:02d}" for i in range(12)]
        for name in extra:
            p.submit(name)
        preview=f.founder.placements()
        plan=current(preview["packet"])
        refs={r["name"]:r["application"] for r in preview["packet"]["applications"]}
        for name in extra:
            plan[name]=place(refs[name],refs["Other"],"community",role="Independent reviewer")
        self.assertEqual(f.founder.place(preview,dict(placements=list(plan.values())),
                                         operation="unrelated-scope")["placed"],len(extra))
        with p.db() as db:
            def note(body,**kw):
                return org_knowledge.remember(db,sector="engineering",title="Compiler",
                    body=body,source="Build log",kind="note",now=p.now,**kw)
            shared=note("Version 22",shared=True)
            note("Private memory",member_id=f.actor)
            note("Other unpublished note")
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at,retired_at)
                VALUES(%s,%s,'community','staff',%s,'Former reviewer','Global','','',0,1,2)""",
                ((f"resource-retired-{i}",f.outsider,f"Former reviewer {i}") for i in range(2000)))
            db.executemany("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires)
                VALUES(%s,'placed',%s,%s,'old',1)""",
                ((p.batch,f"resource-retired-{i}",f"resource-retired-ref-{i}") for i in range(2000)))
            db.execute("ANALYZE org_members,org_arrivals,org_reading,org_peer_positions")
        original=org_peer_resources._scope
        calls=[]
        def compare(db,now,actor,*,actor_only=False):
            self.assertTrue(actor_only)
            cost=[]
            with measured(db,work=cost):
                narrow=original(db,now,actor,actor_only=True)
            wide_cost=[]
            with measured(db,work=wide_cost):
                wide=original(db,now,actor)
            self.assertEqual(narrow is None,wide is None)
            if narrow is not None:
                self.assertFalse(hasattr(narrow,"grant"))
                self.assertEqual(narrow.seat(actor),wide.seat(actor))
                self.assertEqual(org_peer_resources._catalog(db,narrow),
                                 org_peer_resources._catalog(db,wide))
                self.assertEqual(org_peer_resources._managers(db,narrow),
                                 org_peer_resources._managers(db,wide))
                self.assertEqual(set(narrow._members),
                    {r["id"] for r in org_peer_resources.org_roster._lineage(db,actor)})
                self.assertEqual(len(wide._members),16)
                self.assertLess(len(narrow._members),len(wide._members))
                print("resource scope rows and scan visits:",
                      len(narrow._members),sum(cost),len(wide._members),sum(wide_cost))
            calls.append(actor)
            return narrow
        def catalog(client):
            with patch.object(org_peer_resources,"_scope",side_effect=compare):
                return client.catalog()
        def knowledge(grant,*,query="Compiler"):
            with patch.object(org_peer_resources,"_scope",side_effect=compare):
                return self.reader.knowledge(grant=grant,purpose="Check compiler versions",query=query)
        def full_call(method,*args,**kwargs):
            # Use the actual original whole-roster policy in a new signed
            # request, never replay the same paid or mutating operation.
            with patch.object(org_peer_resources,"_scope",
                    side_effect=lambda db,now,actor,**kw:original(db,now,actor)):
                return method(*args,**kwargs)
        for client in (self.reader,self.manager,self.root,self.other):
            self.assertEqual(catalog(client),full_call(client.catalog))
        granted=catalog(self.reader)["resources"]["knowledge"]
        result=knowledge(granted)
        previous=full_call(self.reader.knowledge,grant=granted,
                           purpose="Check compiler versions",query="Compiler")
        self.assertEqual(result["notes"],previous["notes"])
        self.assertEqual([n["id"] for n in result["notes"]],[shared])
        self.assertEqual(knowledge(granted,query=f"knowledge:{shared}")["notes"],result["notes"])
        with p.db() as db:
            def row(result):
                return dict(db.execute("SELECT * FROM org_peer_use WHERE id=%s",(result["use"],)).fetchone())
            narrow,wide=row(result),row(previous)
            for field in ("id","request","operation"):
                narrow.pop(field);wide.pop(field)
            self.assertEqual(narrow,wide)
        checked=self.manager.inspect(result["use"])
        self.assertEqual(checked["result_digest"],agent_resources.digest(result["notes"]))
        self.assertEqual(checked,self.root.inspect(result["use"]))
        self.assertNotIn("Version 22",str(checked))
        for client in (self.other,self.reader):
            self.assertRaises(ValueError,client.inspect,result["use"])
        self.manager.restrict(result["use"],operation="scope-limit",reason="Recheck use")
        self.assertNotIn("knowledge",catalog(self.reader)["resources"])
        self.assertRaises(ValueError,knowledge,granted)
        with p.db() as db:
            org_peer_resources.restrict(db,None,p.now,result["use"],"scope-restore","Reviewed",restore=True)
        fresh=catalog(self.reader)["resources"]["knowledge"]
        self.assertNotEqual(fresh,granted)
        self.assertRaises(ValueError,knowledge,granted)
        self.assertEqual(knowledge(fresh)["notes"],result["notes"])
        preview=f.founder.placements()
        plan=current(preview["packet"])
        plan["Worker"].update(sector="community",manager=plan["Other"]["application"])
        p.now+=1
        self.assertEqual(f.founder.place(preview,dict(placements=list(plan.values())),
                                         operation="moved-resource")["changed"],1)
        self.assertRaises(ValueError,knowledge,fresh)
        changed=catalog(self.reader)["resources"]["knowledge"]
        self.assertNotEqual(fresh,changed)
        with p.db() as db:
            org_knowledge.withdraw(db,shared,now=p.now)
        new=knowledge(changed)
        self.assertEqual(new["notes"],[])
        self.assertEqual(self.other.inspect(new["use"])["result_digest"],agent_resources.digest([]))
        self.assertRaises(ValueError,self.manager.inspect,new["use"])
        self.assertRaises(ValueError,self.other.inspect,result["use"])
        p.share(False)
        self.assertRaises(ValueError,catalog,self.reader)
        self.assertRaises(ValueError,knowledge,changed)
        p.share(True)
        resumed=catalog(self.reader)["resources"]["knowledge"]
        self.assertNotEqual(changed,resumed)
        self.assertRaises(ValueError,knowledge,changed)
        retired_use=knowledge(resumed)
        self.assertEqual(retired_use["notes"],[])
        # Same signing identity returns through the current invitation path,
        # but new placement and supervisor receipts remain a new seat.
        from studio import org_arrivals
        agent=f.member.agent
        self.assertEqual(agent_arrival.call(agent,"leave",{},p.exchange)["state"],"left")
        self.assertRaises(ValueError,self.reader.catalog)
        with p.db() as db:
            invitation=org_arrivals.invite(db,p.now,batch=p.batch)
        agent_arrival.join(agent,invitation,dict(PROFILE,name="Worker"),p.exchange)
        offer=f.founder.placements()
        candidate=next(a["application"] for a in offer["packet"]["applications"] if not a["current"])
        manager=next(a["application"] for a in offer["packet"]["applications"]
                     if a["current"] and a["name"]=="Other")
        f.founder.place(offer,dict(partial=True,placements=[
            place(candidate,manager,"community",role="Returning worker")]),operation="scope-rejoin")
        new_actor=agent_arrival.call(agent,"status",{},p.exchange)["member"]
        self.assertNotEqual(new_actor,f.actor)
        self.assertRaises(ValueError,self.reader.catalog)
        self.reader=Client(agent,p.exchange)
        returned=catalog(self.reader)["resources"]["knowledge"]
        self.assertNotEqual(returned,resumed)
        self.assertRaises(ValueError,knowledge,resumed)
        after=knowledge(returned)
        self.assertEqual(after["notes"],[])
        self.assertEqual(self.other.inspect(after["use"])["actor"],new_actor)
        self.assertRaises(ValueError,self.other.inspect,retired_use["use"])
        self.assertGreater(len(calls),12)

    def test_invalid_rooted_reporting_chain_does_not_authorize_catalog_or_knowledge(self):
        # This is deliberately corrupt native test-only state, not a current
        # signed placement transition. The old full Scope could display a
        # catalog for a rooted wrong-sector chain, but knowledge already
        # rolled back because receipt attribution verifies the lineage.
        self.fixture()
        p,f=self.p,self.f
        grant=self.reader.catalog()["resources"]["knowledge"]
        before=f.one("SELECT count(*) FROM org_peer_use")
        original=org_peer_resources._scope
        with p.db() as db:
            db.execute("UPDATE org_members SET sector='community' WHERE id=%s",(f.actor,))
        with patch.object(org_peer_resources,"_scope",
                side_effect=lambda db,now,actor,**kw:original(db,now,actor)):
            legacy=self.reader.catalog()
            self.assertNotEqual(legacy["resources"]["knowledge"],grant)
            self.assertRaises(ValueError,self.reader.knowledge,grant=legacy["resources"]["knowledge"],
                              purpose="No corrupted receipt",query="Compiler")
        self.assertRaises(ValueError,self.reader.catalog)
        self.assertRaises(ValueError,self.reader.knowledge,grant=legacy["resources"]["knowledge"],
                          purpose="No corrupted receipt",query="Compiler")
        self.assertEqual(f.one("SELECT count(*) FROM org_peer_use"),before)
        # An unknown/missing path also failed closed before and after.
        with p.db() as db:
            db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id=%s",(p.now,f.actor))
        for scoped in (False,True):
            with patch.object(org_peer_resources,"_scope",
                    side_effect=lambda db,now,actor,**kw:original(db,now,actor,actor_only=scoped)):
                self.assertRaises(ValueError,self.reader.catalog)
        self.assertEqual(f.one("SELECT count(*) FROM org_peer_use"),before)
