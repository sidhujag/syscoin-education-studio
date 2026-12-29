"""Calculation history remains owner-only through the actual hosted request path."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import org_store as store
from tests import test_cloud_portal_requests as portal, test_org_repair_checks as examples


class OwnerChecks(TestCase):
    def setUp(self):
        client = self.web = portal.PortalRequests()
        self.addCleanup(client.doCleanups)
        client.setUp()
        with store.database(client.service.swarm.db_path, write=True) as db:
            self.card = examples.held(db)
        self.payload = dict(request_id="verify", version=1, revision=self.card["revision"],
                            work=self.card["work"],failed_work=self.card["failed_work"],
                            expected="null",controls='[{"input":[1,3,5],"expected":3},{"input":[2,4,6],"expected":4}]')

    def current(self):
        view = self.web.client.get(portal.API + "member-standing&member=rpc")
        self.assertEqual(view.status_code, 200, view.text)
        self.assertEqual(view.json()["version"], self.payload["version"])
        row, = view.json()["calculation_repairs"]
        return row

    def test_the_calculation_write_is_absent_for_every_role(self):
        self.assertEqual(self.current(),self.card)
        self.assertNotIn("can_check",self.card)
        self.assertNotIn("can_recheck",self.card)
        starting=self.web.state()
        for user in (self.web.owner, SimpleNamespace(role="viewer")):
            with self.subTest(user=user.role):
                self.web.service.identity.validate.return_value=user
                self.web.post("calculation-check",self.payload,404)
                self.web.post("calculation-check",dict(self.payload,passed=True),404)
        self.assertEqual(self.web.client.get(portal.API+"member-standing&member=rpc").status_code,403)
        self.web.service.identity.validate.return_value=self.web.owner
        self.assertEqual(self.current(),self.card)
        self.assertEqual(self.web.state(),starting)

    def test_older_repairs_remain_reviewable_in_owner_only_pages(self):
        from tests import test_org_repairs as repairs
        with store.database(self.web.service.swarm.db_path, write=True) as db:
            for n in range(6):
                failed = repairs.save(db, ok=False, now=repairs.NOW+n+1)
                repairs.save(db, failed, repairs.FIXED, repairs.ONE, now=repairs.NOW+n+1, reviewed=True,output=90)
        self.web.client = self.web.open()
        path = portal.API + "member-standing&member=rpc"
        page = self.web.client.get(path).json()
        rows = page["calculation_repairs"]
        self.assertEqual(len(rows), 6)
        self.assertEqual(page["repair_before"], rows[-1]["work"])
        older = path + "&before=" + str(page["repair_before"])
        with patch("subprocess.Popen", side_effect=AssertionError("Opening a page started a process")):
            last = self.web.client.get(older).json()
            self.assertNotIn("repair_before", last)
            self.assertEqual(last["calculation_repairs"], [self.card])
            for bad in ("0","-1","1&before=2","bogus"):
                self.assertEqual(self.web.client.get(path+"&before="+bad).status_code, 400)
            self.web.service.identity.validate.return_value = SimpleNamespace(role="viewer")
            self.assertEqual(self.web.client.get(older).status_code, 403)
        self.web.service.identity.validate.return_value = self.web.owner
        self.assertEqual(self.web.client.get(older).json()["calculation_repairs"],[self.card])

    def test_older_mismatched_and_checked_results_survive_reopening(self):
        starting=self.web.state()
        path=self.web.service.swarm.db_path
        with store.database(path,write=True) as db:
            examples.mean_receipt(db,self.card,valid=False)
        mismatch=self.current()
        self.assertEqual(mismatch["status"],"mismatch")
        original=mismatch["cases"][0]
        self.assertEqual((original["input"],original["actual"],original["expected"]),([],None,0))
        with store.database(path,write=True) as db:
            examples.mean_receipt(db,self.card)
            receipts=[tuple(row) for row in db.execute("SELECT * FROM org_calculation_checks ORDER BY id")]
        self.web.client=self.web.open()
        final=self.current()
        self.assertEqual(final["status"],"checked")
        self.assertEqual(final["method"],"owner")
        self.assertTrue(all(c["passed"] for c in final["cases"]))
        with store.database(path) as db:
            self.assertEqual([tuple(row) for row in db.execute("SELECT * FROM org_calculation_checks ORDER BY id")],receipts)
        self.assertEqual(self.web.state(),starting)
