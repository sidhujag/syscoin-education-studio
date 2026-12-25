"""A never-started Studio, two independent signers and the real owner routes."""
from copy import deepcopy
import os
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, agent_resources, cloud, org_knowledge, org_peer_resources, org_store
from studio.agent import Agent
from studio.agent_peer_compute import Client as Compute
from studio.agent_resources import Client
from tests import test_independent_founder as independent, test_peer_compute as cpu
from tests.test_agent_arrival import PROFILE
from tests.test_peer_placement import chart
from tests.test_peer_records import need, recipe


class Resources(TestCase):
    def setUp(self):
        self.f = f = independent.Independent()
        self.addCleanup(f.doCleanups)
        f.setUp()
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

    def test_older_use_pages_seek_before_newer_receipts(self):
        from studio.app_resources import owner_uses

        for _ in range(18):
            self.read()
        old = 17

        def read():
            with self.f.db() as db:
                db.execute("PRAGMA query_only=ON")
                ticks = []
                db.set_progress_handler(lambda: ticks.append(1), 100)
                try:
                    rows = (owner_uses(db, self.f.now, before=old),
                            org_peer_resources.overview(db, "coordinator", self.f.now, before=old),
                            owner_uses(db, self.f.now, before=1),
                            org_peer_resources.overview(db, "coordinator", self.f.now, before=1))
                finally:
                    db.set_progress_handler(None, 0)
                return rows, len(ticks)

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
                    FROM copies CROSS JOIN org_peer_use u ON u.id=18 ORDER BY n""")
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
    def _held_reason_archive(self, postgres):
        from tests.test_peer_records import SignedRecords
        from tests.test_event_replay_scale import instruction_count
        fixture=SignedRecords()
        self.addCleanup(fixture.doCleanups)
        fixture.start(postgres=postgres)
        w=fixture.w
        reader=Client(w.reopen(1),w.transport)
        manager=w.leads["engineering"].work
        other=w.leads["marketing"].work
        grant=reader.catalog()["resources"]["knowledge"]
        event=reader.knowledge(grant=grant,purpose="Check public reference",query="Orchard")["use"]
        rule=dict(operation="hold-sample",reason="Recheck public reference")
        manager.restrict(event,**rule)
        with w.db() as db:
            manager_id=db.execute("SELECT parent_id FROM org_members WHERE id=?",(w.members[1],)).fetchone()[0]
        index="org_peer_ruling_event"

        def installed(db):
            return bool(db.execute("""SELECT 1 FROM sqlite_master WHERE type='index'
                AND name=? AND tbl_name='org_peer_rulings'""",(index,)).fetchone())

        def inspect():
            with w.db() as db:
                db.execute("PRAGMA query_only=ON")
                return instruction_count(db,lambda:org_peer_resources.inspect(db,w.now,None,event))

        original,ticks=inspect()
        self.assertTrue(original["blocked"])
        self.assertEqual(original["reason"],rule["reason"])
        self.assertEqual(manager.inspect(event),original)
        fixture.reject(other.inspect,event)
        count=12000 if postgres else 24000
        # Synthetic retained terminal use/ruling pairs, distinct historical
        # bindings and operations. No new authority or actual service work.
        with w.db(write=True) as db:
            self.assertTrue(installed(db))
            db.execute("""WITH RECURSIVE seq(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM seq WHERE i<?)
                INSERT INTO org_peer_use(at,actor,name,resource,purpose,summary,reference,binding,
                    supervisors,request,result_digest,operation)
                SELECT at,actor,name,resource,purpose,summary,reference,'historic-'||i,
                    supervisors,request,result_digest,'archive-'||i
                FROM org_peer_use CROSS JOIN seq WHERE id=?""",(count,event))
            db.execute("""INSERT INTO org_peer_rulings(at,actor,operation,event,reason,action)
                SELECT at,'owner','archive-'||id,id,'Synthetic historical ruling','restrict'
                FROM org_peer_use WHERE id>?""",(event,))
        exact,work=inspect()
        self.assertEqual(exact,original)
        self.assertLessEqual(work,ticks+20,(ticks,work))

        # Legacy reads still work without creating the index. A real exact
        # replay through the current resource writer can upgrade the store;
        # both the migration and the replay are covered by that transaction.
        with w.db(write=True) as db:
            db.execute("DROP INDEX org_peer_ruling_event")
        legacy,legacy_work=inspect()
        self.assertEqual(legacy,original)
        self.assertGreater(legacy_work,work*2)
        with w.db() as db:
            self.assertFalse(installed(db))
        with self.assertRaisesRegex(RuntimeError,"rollback"):
            with w.db(write=True) as db:
                _,cold_work=instruction_count(db,lambda:
                    org_peer_resources.restrict(db,manager_id,w.now,event,**rule))
                self.assertTrue(installed(db))
                raise RuntimeError("rollback")
        with w.db() as db:
            self.assertFalse(installed(db))
        self.assertEqual(inspect()[0],original)
        manager.restrict(event,**rule)
        with w.db(write=True) as db:
            self.assertTrue(installed(db))
            statements=[]
            db.set_trace_callback(statements.append)
            try:
                _,steady_work=instruction_count(db,lambda:
                    org_peer_resources.restrict(db,manager_id,w.now,event,**rule))
            finally:
                db.set_trace_callback(None)
            self.assertFalse(any("CREATE INDEX" in sql and index in sql for sql in statements))
        final,final_work=inspect()
        self.assertEqual(final,original)
        self.assertLessEqual(final_work,ticks+20,(ticks,final_work))
        print(f"held reason exact work: {ticks} -> {legacy_work} legacy -> {final_work} indexed; "
              f"writer migration {cold_work}, repeated replay {steady_work}")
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
        self._held_reason_archive(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
    def test_held_resource_reason_seeks_exact_ruling_postgres(self):
        self._held_reason_archive(True)

    def _review_history(self, *, postgres):
        from tests.independent_fixtures import current
        from tests.test_peer_records import SignedRecords
        fixture = SignedRecords()
        self.addCleanup(fixture.doCleanups)
        fixture.start(postgres=postgres)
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
        self._review_history(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
    def test_signed_read_reuses_validated_resource_scope_postgres(self):
        self._review_history(postgres=True)
