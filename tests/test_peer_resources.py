"""A never-started Studio, two independent signers and the real owner routes."""
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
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
