"""Signed inventory reuses only the current reporting path within one read."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from copy import deepcopy
import json
import os
import sqlite3
from threading import Event, get_ident
from time import monotonic, sleep
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import sdk, cloud_assembly, cloud_learning, cloud_services
from studio import org_grants, org_peer_resources, org_peer_services, org_requests
from tests.independent_fixtures import current, place
from tests.test_org_grants import payload
from tests.test_org_requests import profile
from tests import test_peer_services


class InventorySnapshot:
    def setUp(self):
        self.f = f = test_peer_services.SignedServices()
        self.addCleanup(f.doCleanups)
        f.setUp(postgres=self.postgres)
        f.share()

    def deep_roster(self):
        w = self.f.w
        names = [f"Service lead {i}" for i in range(6)]
        for i, name in enumerate(names):
            invitation = cloud_assembly.change(w.service,dict(action="invite",batch=w.batch),
                                               authorize=lambda:True)["invitation"]
            client = sdk.Client.create(w.root/f"service-lead-{i}",w.transport)
            self.assertEqual(client.join(invitation,dict(name=name,role="Service verification manager",region="Global",
                qualifications="Review service receipts",introduction="Check reproducible public results."))["state"],"submitted")
        view = w.founder.work.placements()
        refs = {r["name"]:r["application"] for r in view["packet"]["applications"]}
        plans = current(view["packet"])
        for i, name in enumerate(names):
            manager = refs[names[i-1]] if i else refs["Engineering lead"]
            plans[name] = place(refs[name],manager,"engineering",rank="manager",role="Service verification manager")
        plans[w.names[0]].update(manager=refs[names[-1]])
        result = w.founder.work.place(view,dict(placements=list(plans.values())),operation="service-deep")
        self.assertEqual((result["placed"],result["changed"]),(len(names),1))
        return names[-1]

    def configure(self):
        rows, env = [], {}
        for i in range(8):
            name = f"synthetic{i}"
            row = dict(profile("service_read"),name=name)
            op = deepcopy(row["spec"]["paths"]["/items/{id}"]["get"])
            op["operationId"] = "compute"
            row["spec"]["paths"]["/items/{id}"]["post"] = op
            row["allow"]["compute"] = dict(action="service_compute",fields=["state"],max_micros=80,spent_field="cost")
            rows.append(row)
            env[f"STUDIO_CONNECTION_{name.upper()}_KEY"] = "synthetic-offline-fixture-"+str(i)
        self.enterContext(patch.dict(os.environ,dict(env,CLOUD_SERVICE_CONNECTIONS=json.dumps(rows))))
        items = list(cloud_services.catalogue().values())
        self.assertEqual(len(items),16)
        return items

    def approve(self, item, key, actor=None):
        f = self.f
        with f.w.db() as db:
            board = cloud_learning.view(db,f.w.now,deployment=f.deployment)
        return f.approve(payload(operation=item["action"],actor=actor or f.actor,team=False,managed=True,target=item["target"],
            scope=board["scope"],max_micros=80,limit_micros=120,expires_at=f.w.now+3600,request_id=key))

    def read(self, targets, *, selected=None, expected_paths=1, signed=True):
        f = self.f
        with f.w.db() as db:
            self.assertTrue(db.in_transaction)
            scope = org_peer_resources._scope(db,f.w.now,f.actor)
            seat = org_peer_services.binding(scope,f.deployment)
            before = db.total_changes
            with patch.object(org_grants,"_path",wraps=org_grants._path) as path:
                result = org_peer_services._services(db,f.w.now,f.actor,f.deployment,seat,target=selected)
            self.assertEqual(db.total_changes,before)
            self.assertEqual([r["target"] for r in result],targets)
            # Every current candidate still has its own grant decision, but
            # reporting-path validation depends only on this same actor/snapshot.
            self.assertEqual(path.call_count,expected_paths)
            for row in result:
                grant = org_grants.find(db,f.w.now,f.actor,row["action"],row["target"])
                self.assertEqual((grant["id"],grant["revision"]),(row["grant_id"],row["revision"]))
                self.assertEqual((row["remaining"],row["available_micros"]),(5,120))
            page = org_peer_services._page(result,seat,f.deployment,{})
            self.assertFalse(page["after"])
        if signed:
            self.assertEqual(f.menu(),page)
        return page

    def move(self, name, operation, *, held=False):
        w = self.f.w
        view = w.founder.work.placements()
        refs = {r["name"]:r["application"] for r in view["packet"]["applications"]}
        plans = current(view["packet"])
        plans[w.names[0]].update(manager=refs[name])
        result = w.founder.work.place(view,dict(placements=list(plans.values())),operation=operation)
        if held:
            self.assertEqual(result,{"held":True})
        else:
            self.assertEqual(result["changed"],1)

    def test_dense_current_inventory_keeps_exact_grants_and_one_path(self):
        f = self.f
        f.approve()
        original = f.menu()
        self.assertEqual(len(original["services"]),1)
        self.assertEqual(original["services"][0]["remaining"],3)
        f.revoke()
        last = self.deep_roster()
        items = self.configure()
        receipts = [self.approve(item,f"inventory-{i}") for i,item in enumerate(items[:-1])]
        targets = [item["target"] for item in items[:-1]]
        first = self.read(targets)
        self.assertEqual([row["grant_id"] for row in first["services"]],[r["id"] for r in receipts])
        self.assertEqual(self.read(targets[:1],selected=targets[0],signed=False)["services"],first["services"][:1])
        self.assertFalse(self.read([],selected="not-current",expected_paths=0,signed=False)["services"])
        self.assertEqual(f.menu(1)["services"],[])
        with f.w.db() as db:
            # The retired hosted route never inherits the independent seat's
            # menu merely because its owner gave this standing permission.
            self.assertEqual(org_requests.discover(db,f.actor,f.w.now),[])

        f.approve(dict(receipts[2],action="revoke",request_id="inventory-revoke"))
        self.read([target for i,target in enumerate(targets) if i!=2])
        self.move("Engineering lead","inventory-move")
        self.read([])
        with f.w.db() as db:
            self.assertIsNone(org_grants.find(db,f.w.now,f.actor,items[0]["action"],targets[0]))
        # The original reporting path cannot be restored while those active
        # approvals exist. Explicit revocation permits the return, but not
        # a revival of access until an original new approval is granted.
        self.move(last,"inventory-return-held",held=True)
        self.read([])
        for i, receipt in enumerate(receipts):
            if i != 2:
                f.approve(dict(receipt,action="revoke",request_id=f"inventory-revoke-{i}"))
        self.move(last,"inventory-return")
        self.read([])
        renewed = self.approve(items[0],"inventory-renew")
        self.assertEqual(self.read(targets[:1])["services"][0]["grant_id"],renewed["id"])
        f.w.now += 3601
        self.read([])
        f.transport.assert_not_called()



    def test_owner_permissions_reuse_current_paths_with_exact_legacy_parity(self):
        f = self.f
        self.deep_roster()
        items = self.configure()
        receipts = [self.approve(item,f"owner-path-{i}") for i,item in enumerate(items[:-1])]
        other = f.w.members[1]
        separate = self.approve(items[0],"owner-other",actor=other)["id"]

        def check(*, paths, expected):
            with f.w.db() as db:
                self.assertTrue(db.in_transaction)
                before = db.total_changes
                schema = db.execute("PRAGMA schema_version").fetchone()[0]
                db.execute("PRAGMA query_only=ON")
                # Exact old per-grant path validation remains the fallback
                # outside a transaction, on the very same serialized image.
                with closing(sqlite3.connect(":memory:")) as restored:
                    restored.deserialize(db.serialize())
                    restored.row_factory = sqlite3.Row
                    restored.execute("PRAGMA query_only=ON")
                    self.assertFalse(restored.in_transaction)
                    old = org_grants.view(restored,f.w.now)
                with patch.object(org_grants,"_path",wraps=org_grants._path) as lookup:
                    new = org_grants.view(db,f.w.now)
                self.assertEqual(new,old)
                self.assertEqual(lookup.call_count,paths)
                self.assertEqual(db.total_changes,before)
                self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],schema)
                actual={r["id"]:r["status"] for r in new}
                for key,status in expected.items():
                    self.assertEqual(actual[key],status)

        check(paths=2,expected={r["id"]:"active" for r in receipts}|{separate:"active"})
        f.approve(dict(receipts[0],action="revoke",request_id="owner-path-revoke"))
        check(paths=2,expected={receipts[0]["id"]:"revoked",receipts[1]["id"]:"active",separate:"active"})
        self.move("Engineering lead","owner-path-move")
        check(paths=2,expected={receipts[1]["id"]:"paused",separate:"active"})

        with f.w.db(write=True) as db:
            # Legacy/corrupt retained metadata is never a current path or
            # target. These synthetic rows exercise old find's fail-closed
            # guards, without weakening any signed admission.
            db.execute("UPDATE org_grants SET action='unsupported' WHERE id=?",(receipts[2]["id"],))
            db.execute("UPDATE org_grants SET target=? WHERE id=?",(b"legacy-target",receipts[3]["id"]))
            db.execute("UPDATE org_members SET parent_id=? WHERE id=?",(other,f.actor))
            db.execute("DROP INDEX org_active_role")
        check(paths=2,expected={r["id"]:"paused" for r in receipts[1:]}|
              {receipts[0]["id"]:"revoked",separate:"active"})
        f.transport.assert_not_called()

    def test_signed_inventory_and_owner_revocation_share_one_snapshot(self):
        f = self.f
        items = self.configure()
        receipts = [self.approve(item,f"concurrent-{i}") for i,item in enumerate(items[:2])]
        original = f.menu()
        self.assertEqual(len(original["services"]),2)
        pool = f.w.service.pool
        held, release, attempted, entered = Event(), Event(), Event(), Event()
        backends = {}
        identity = {}
        lookup = org_grants._find_on_path
        connect = pool.connection

        # Hold the actual signed receiver after its first exact grant lookup,
        # while its admission transaction is still open. Do not fake a grant
        # or replace the writer or the database's lock.
        def pause(*args):
            row = lookup(*args)
            if not held.is_set():
                self.assertTrue(args[0].in_transaction)
                if self.postgres:
                    backends["reader"] = pool.local.connection.info.backend_pid
                held.set()
                if not release.wait(20):
                    raise AssertionError("Release the held inventory")
            return row

        @contextmanager
        def observe():
            writer = identity.get("writer") == get_ident()
            if writer and not self.postgres:
                attempted.set()
            with connect() as connection:
                if writer and not self.postgres:
                    entered.set()
                yield connection

        def revoke():
            identity["writer"] = get_ident()
            with pool.connection() as connection:
                if self.postgres:
                    backends["writer"] = connection.info.backend_pid
                    attempted.set()
                return f.approve(dict(receipts[1],action="revoke",request_id="concurrent-revoke"))

        with patch.object(org_grants,"_find_on_path",side_effect=pause), \
                patch.object(pool,"connection",observe), ThreadPoolExecutor(max_workers=2) as workers:
            reading = workers.submit(f.menu)
            try:
                self.assertTrue(held.wait(12))
                writing = workers.submit(revoke)
                self.assertTrue(attempted.wait(12))
                if self.postgres:
                    # Actual PostgreSQL row-lock contention, not an assumption
                    # about transaction isolation or a timed-out future.
                    self.assertNotEqual(backends["reader"],backends["writer"])
                    with pool.connection() as probe:
                        deadline = monotonic()+8
                        while True:
                            blockers = probe.execute("SELECT pg_blocking_pids(%s)",
                                                     (backends["writer"],)).fetchone()[0]
                            if backends["reader"] in blockers or monotonic()>=deadline:
                                break
                            sleep(.02)
                    self.assertIn(backends["reader"],blockers)
                else:
                    self.assertTrue(pool.lock.locked())
                    self.assertFalse(entered.is_set())
                self.assertFalse(writing.done())
            finally:
                release.set()
            self.assertEqual(reading.result(timeout=15),original)
            self.assertEqual(writing.result(timeout=15)["id"],receipts[1]["id"])
        self.assertEqual(f.menu()["services"],original["services"][:1])
        f.transport.assert_not_called()


class SQLiteInventorySnapshot(InventorySnapshot,TestCase):
    postgres=False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable loopback PostgreSQL")
class PostgresInventorySnapshot(InventorySnapshot,TestCase):
    postgres=True
