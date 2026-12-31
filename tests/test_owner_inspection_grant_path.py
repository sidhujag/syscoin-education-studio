"""Owner permission inspection reads one exact reporting path per snapshot."""
import json
import os
from contextlib import contextmanager
from types import MethodType, SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud, cloud_identity, cloud_inspection, cloud_learning, cloud_services
from studio import org_grants, org_store as store
from tests import test_peer_services as fixtures
from tests.test_org_requests import profile
from tests.independent_fixtures import current
from tests.native_pg_metrics import trace_statements


class CurrentPermissions(TestCase):
    def setUp(self):
        self.s = s = fixtures.SignedServices()
        self.addCleanup(s.doCleanups)
        s.setUp()
        self.w = w = s.w
        if not hasattr(w.service, "handle"):
            w.service.handle = MethodType(cloud.Service.handle, w.service)
        w.service.identity = Mock()
        w.service.identity.validate.return_value = cloud_identity.Principal(
            "owner@example.invalid", "owner", w.now+900, w.now+300)
        self.enterContext(patch.object(cloud, "time", SimpleNamespace(time=lambda: w.now)))
        config = []
        for i in range(8):
            spec = profile("service_read")
            spec["name"] = f"fixture_{i}"
            operation = dict(spec["spec"]["paths"]["/items/{id}"]["get"], operationId="compute")
            spec["spec"]["paths"]["/compute/{id}"] = {"post": operation}
            spec["allow"]["compute"] = dict(spec["allow"]["check"], action="service_compute")
            config.append(spec)
            os.environ[f"STUDIO_CONNECTION_FIXTURE_{i}_KEY"] = f"synthetic-profile-key-{i:02d}"
        os.environ["CLOUD_SERVICE_CONNECTIONS"] = json.dumps(config)
        with w.db() as db:
            self.targets = cloud_services.targets(db, w.now)
        self.assertEqual(len(self.targets), 16)

    def approve(self, target):
        s, w = self.s, self.w
        s.number += 1
        with w.db(write=True) as db:
            board = cloud_learning.view(db, w.now, deployment=s.deployment)
            data = dict(action="grant", actor=s.actor, team=False, target=target["target"],
                        operation=target["action"], max_micros=80, limit_micros=120,
                        day_limit=3, expires_at=w.now+3600, evidence="Current receipt",
                        remedy="Inspect exact evidence.", confirm=True, scope=board["scope"],
                        managed=True, request_id=f"inspection-approve-{s.number}")
            return cloud_learning.decide(db, w.now, data, deployment=s.deployment)["result"]

    def read(self, *, actor=None, expected=200):
        w = self.w
        database = store.database
        @contextmanager
        def observe(path, write=False, **kwargs):
            with database(path,write=write,**kwargs) as db:
                if path is w.workspace:
                    self.assertFalse(write)
                    self.assertTrue(db.in_transaction)
                    self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                yield db
        with patch.object(store,"database",observe), patch.object(
                org_grants,"_path",wraps=org_grants._path) as path:
            response = w._http.get("/api/studio?op=member-inspection&member="+(actor or self.s.actor),
                headers={"X-Studio-Request":"1", "Origin":w.service.config.origin})
        self.assertEqual(response.status_code,expected,response.text)
        return response.json(),path.call_count

    def test_current_owner_profile_and_exact_signed_receipt(self):
        s,w = self.s,self.w
        empty, probes = self.read()
        self.assertEqual(empty["permissions"], [])
        self.assertEqual(probes,0)
        approvals = [self.approve(self.targets[0])]
        first, probes = self.read()
        self.assertEqual(probes,1)
        self.assertEqual(len(first["permissions"]),1)
        approvals.extend(self.approve(t) for t in self.targets[1:])
        profile,probes = self.read()
        self.assertEqual(probes,1)
        self.assertEqual([p["id"] for p in profile["permissions"]],[g["id"] for g in reversed(approvals)])
        self.assertTrue(all(p["status"]=="active" and p["remaining_micros"]==120
                            and p["calls_left"]==3 and p["managed"] and not p["team"]
                            for p in profile["permissions"]))

        def exact_permissions(expected, *, write=False, scalar=0):
            from tests.native_signed_checks import assert_read_only
            with w.db(write=write) as db:
                self.assertEqual(db.repeatable_snapshot,not write)
                with trace_statements() as statements:
                    self.assertEqual(cloud_inspection._permissions(db,s.actor,w.now,
                        deployment=s.deployment),expected)
                assert_read_only(statements)
            direct=sum("SELECT g.* FROM org_grant_members m JOIN org_grants g" in q for q in statements)
            batch=sum("FROM unnest" in q and "g.action=p.action AND g.target=p.target" in q for q in statements)
            usage=sum("FROM org_grant_claims WHERE grant_id=%s" in q for q in statements)
            amounts=sum("FROM org_grant_claims WHERE grant_id=g.id" in q for q in statements)
            self.assertEqual((direct,batch,usage,amounts),(16,0,16,0) if write else (scalar,1,0,1))

        exact_permissions(profile["permissions"])
        exact_permissions(profile["permissions"],write=True)

        menu = s.menu()
        service = menu["services"][0]
        args = dict(action="preview", grant=menu["grant"], grant_id=service["grant_id"],
                    revision=service["revision"], target=service["target"],
                    method=service["operations"][0]["operation"], arguments=dict(id="synthetic-input"),
                    purpose="Verify current build.")
        preview = s.call(args)
        request = dict(args,action="request",digest=preview["digest"],operation="inspection-proof")
        receipt = s.call(request)
        self.assertEqual(receipt["state"],"queued")
        pending,probes = self.read()
        self.assertEqual(probes,1)
        p = next(p for p in pending["permissions"] if p["id"]==service["grant_id"])
        self.assertEqual((p["status"],p["remaining_micros"],p["calls_left"]),("budget_limit",40,2))
        exact_permissions(pending["permissions"])
        self.assertTrue(s.tick())
        self.assertFalse(s.tick())
        done = s.call(dict(action="result",operation="inspection-proof",grant=menu["grant"]))
        self.assertEqual((done["state"],done["spent_micros"]),("succeeded",25))
        s.transport.assert_called_once()
        profile,probes = self.read()
        self.assertEqual(probes,1)
        p = next(p for p in profile["permissions"] if p["id"]==service["grant_id"])
        self.assertEqual((p["status"],p["remaining_micros"],p["calls_left"]),("active",95,2))
        self.assertNotIn("worker-only",str(profile))
        self.assertNotIn("synthetic-input",str(profile))
        exact_permissions(profile["permissions"])
        # Private prices remain exact for unknown partial spend, missing
        # failed cost, explicit zero and a known billed failure.
        chosen=[(g,t) for g,t in zip(approvals,self.targets) if g["id"]!=service["grant_id"]][:4]
        with w.db(write=True) as db:
            for i,((grant,target),(state,price)) in enumerate(zip(chosen,
                    (("unknown",25),("failed",None),("succeeded",0),("failed",40)))):
                claim=org_grants.claim(db,w.now,s.actor,target["action"],target["target"],f"inspection-amount-{i}",
                    max_micros=80,evidence=f"Recorded amount {i}",grant_id=grant["id"])
                self.assertIsNotNone(claim)
                self.assertTrue(org_grants.finish(db,w.now,claim,state,spent_micros=price,receipt="Exact fixture receipt"))
        profile,probes=self.read()
        self.assertEqual(probes,1)
        values={p["id"]:(p["remaining_micros"],p["calls_left"]) for p in profile["permissions"]}
        self.assertEqual([values[g["id"]] for g,_ in chosen],[(40,2),(40,2),(120,2),(80,2)])
        exact_permissions(profile["permissions"])

        # A malformed historical duplicate at the very same current path
        # must keep the original scalar grant selector, never stack budgets.
        key,target=chosen[0][0]["id"],chosen[0][1]
        with w.db(write=True) as db:
            duplicate=db.execute("""INSERT INTO org_grants(actor,team,action,target,created_at,expires_at,day_limit,
                limit_micros,max_micros,evidence,remedy,status)
                SELECT actor,team,action,target,created_at,expires_at,day_limit,91,max_micros,evidence,remedy,status
                FROM org_grants WHERE id=%s RETURNING id""",(key,)).fetchone()[0]
            db.execute("INSERT INTO org_grant_members SELECT %s,member,path FROM org_grant_members WHERE grant_id=%s",(duplicate,key))
        conflicting,probes=self.read()
        self.assertEqual(probes,1)
        with w.db() as db:
            grant=org_grants.find(db,w.now,s.actor,target["action"],target["target"])
            self.assertIsNotNone(grant)
            row,=[p for p in conflicting["permissions"] if p["id"] in (key,duplicate)]
            spent,held,used=org_grants._usage(db,w.now,grant["id"])
            self.assertEqual(row["id"],grant["id"])
            self.assertEqual((row["remaining_micros"],row["calls_left"]),
                (max(0,grant["limit_micros"]-spent-held),max(0,grant["day_limit"]-used)))
        exact_permissions(conflicting["permissions"],scalar=2)
        with w.db(write=True) as db:
            db.execute("UPDATE org_grants SET status='revoked' WHERE id=%s",(duplicate,))
        restored,probes=self.read()
        self.assertEqual(probes,1)
        self.assertEqual(restored["permissions"],profile["permissions"])
        self.assertEqual(s.transport.call_count,1)

        w.share(False)
        paused,probes = self.read()
        self.assertEqual(probes,1)
        self.assertTrue(all(p["status"]=="paused" for p in paused["permissions"]))
        exact_permissions(paused["permissions"])
        w.share(True)
        reopened,probes = self.read()
        self.assertEqual(probes,1)
        self.assertTrue(all(p["status"]=="paused" for p in reopened["permissions"]))
        self.assertEqual(s.menu()["services"],[])
        other,probes = self.read(actor=w.members[1])
        self.assertEqual(other["permissions"],[])
        self.assertEqual(probes,0)
        w.service.identity.validate.return_value = cloud_identity.Principal(
            "viewer@example.invalid","viewer",w.now+900,w.now+300)
        self.assertEqual(self.read(expected=403)[1],0)

    def test_current_role_move_invalidates_path_and_direct_read_remains_exact(self):
        s,w = self.s,self.w
        for target in self.targets[:3]:
            self.approve(target)
        first,probes = self.read()
        self.assertEqual(probes,1)
        self.assertEqual(len(first["permissions"]),3)
        # Every native shared scope is transactional. A direct current caller
        # reads the very same exact path as the owner endpoint, without DDL
        # or a private/legacy nontransactional database image.
        with w.db() as db:
            self.assertTrue(db.in_transaction)
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            with trace_statements() as statements, patch.object(org_grants,"_path",wraps=org_grants._path) as path:
                self.assertEqual(list(cloud_inspection._permissions(db,s.actor,w.now,
                    deployment=s.deployment)),first["permissions"])
                self.assertEqual(path.call_count,1)
                self.assertEqual(list(cloud_inspection._permissions(db,"missing",w.now,
                    deployment=s.deployment)),[])
                self.assertEqual(list(cloud_inspection._permissions(db,s.actor,float(w.now),
                    deployment=s.deployment)),[])
            self.assertFalse(any(q.lstrip().lower().startswith(("create ","alter ","drop ","insert ","update ","delete "))
                                 for q in statements))

        # A same actor with a real current placement change loses his old paths.
        w.now+=1
        chart = w.founder.work.placements()
        plan = current(chart["packet"])
        plan[w.names[0]].update(manager=plan["Community lead"]["application"], sector="community")
        self.assertEqual(w.founder.work.place(chart,dict(placements=list(plan.values())),
                                              operation="inspection-current-move")["changed"],1)
        moved,probes = self.read()
        self.assertEqual(probes,1)
        self.assertEqual(moved["permissions"],[])
        self.assertEqual(s.menu()["services"],[])
        with w.db() as db, trace_statements() as statements:
            self.assertEqual(cloud_inspection._permissions(db,s.actor,w.now,deployment=s.deployment),[])
        self.assertFalse(any("FROM org_grant_claims WHERE grant_id" in q for q in statements))
        # Exact path failure must deny the whole set, not use an older path.
        with w.db() as db:
            with patch.object(org_grants,"_path",side_effect=ValueError("Invalid current path")) as path:
                self.assertEqual(list(cloud_inspection._permissions(db,s.actor,w.now,
                    deployment=s.deployment)),[])
                self.assertEqual(path.call_count,1)
        s.transport.assert_not_called()
