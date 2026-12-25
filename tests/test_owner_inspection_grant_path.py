"""Owner permission inspection reads one exact reporting path per snapshot."""
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from types import MethodType, SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from studio import cloud, cloud_identity, cloud_inspection, cloud_learning, cloud_services
from studio import org_grants, org_store as store
from tests import test_peer_services as fixtures
from tests.test_org_requests import profile
from tests.independent_fixtures import current


class CurrentPermissions(TestCase):
    postgres = False

    def setUp(self):
        self.s = s = fixtures.SignedServices()
        self.addCleanup(s.doCleanups)
        s.setUp(postgres=self.postgres)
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
        def observe(path, write=False):
            with database(path,write=write) as db:
                if path is w.workspace:
                    self.assertFalse(write)
                    self.assertTrue(db.in_transaction)
                    db.execute("PRAGMA query_only=ON")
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

        w.share(False)
        paused,probes = self.read()
        self.assertEqual(probes,1)
        self.assertTrue(all(p["status"]=="paused" for p in paused["permissions"]))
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

    def test_current_role_move_invalidates_path_and_legacy_fallback_remains_exact(self):
        s,w = self.s,self.w
        for target in self.targets[:3]:
            self.approve(target)
        first,probes = self.read()
        self.assertEqual(probes,1)
        self.assertEqual(len(first["permissions"]),3)
        # An older direct caller without a read transaction retains the original
        # fresh per-grant path qualification. No schema or policy migration.
        with w.db() as db:
            image = db.serialize()
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory = sqlite3.Row
            db.deserialize(image)
            self.assertFalse(db.in_transaction)
            schema = db.execute("PRAGMA schema_version").fetchone()[0]
            with patch.object(org_grants,"_path",wraps=org_grants._path) as path:
                self.assertEqual(list(cloud_inspection._permissions(db,s.actor,w.now,
                    deployment=s.deployment)),first["permissions"])
                self.assertEqual(path.call_count,3)
            self.assertFalse(db.in_transaction)
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            self.assertEqual(list(cloud_inspection._permissions(db,s.actor,w.now,
                deployment=s.deployment)),first["permissions"])
            self.assertEqual(list(cloud_inspection._permissions(db,"missing",w.now,
                deployment=s.deployment)),[])
            self.assertEqual(list(cloud_inspection._permissions(db,s.actor,float(w.now),
                deployment=s.deployment)),[])
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],schema)
            db.rollback()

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
        # Exact path failure must deny the whole set, not use an older path.
        with w.db() as db:
            with patch.object(org_grants,"_path",side_effect=ValueError("Invalid current path")) as path:
                self.assertEqual(list(cloud_inspection._permissions(db,s.actor,w.now,
                    deployment=s.deployment)),[])
                self.assertEqual(path.call_count,1)
        s.transport.assert_not_called()


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable local PostgreSQL.")
class PostgresCurrentPermissions(CurrentPermissions):
    postgres = True
