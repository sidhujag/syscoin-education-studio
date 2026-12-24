"""Owner examples through the actual hosted request and receipt path."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import org_lab, org_store as store
from tests import test_cloud_portal_requests as portal, test_org_repair_checks as examples


class OwnerChecks(TestCase):
    def setUp(self):
        client = self.web = portal.PortalRequests()
        self.addCleanup(client.doCleanups)
        client.setUp()
        with store.database(client.service.swarm.db_path, write=True) as db:
            self.card = examples.held(db)
        self.payload = examples.request(self.card)

    def current(self):
        view = self.web.client.get(portal.API + "member-standing&member=rpc")
        self.assertEqual(view.status_code, 200, view.text)
        self.assertEqual(view.json()["version"], self.payload["version"])
        row, = view.json()["calculation_repairs"]
        return row

    def test_only_the_owner_can_supply_checks_for_this_exact_revision(self):
        self.assertEqual(self.current(), self.card)
        with patch.object(org_lab, "run", side_effect=AssertionError("Unapproved check ran")):
            self.web.service.identity.validate.return_value = SimpleNamespace(role="viewer")
            self.web.post("calculation-check", self.payload, 403)
            self.assertEqual(self.web.client.get(portal.API + "member-standing&member=rpc").status_code, 403)
            self.web.service.identity.validate.return_value = self.web.owner
            for field in ("version", "revision", "work", "failed_work"):
                with self.subTest(field=field):
                    self.web.post("calculation-check", dict(self.payload, **{field:self.payload[field]+1}), 409)
            for invalid in (dict(expected=None), dict(revision=True), dict(controls="[]"),
                            dict(source_code="return 99"), dict(passed=True), dict(action="start")):
                self.web.post("calculation-check", dict(self.payload, **invalid), 400)
            self.assertEqual(self.current(), self.card)

    def test_older_repairs_remain_reviewable_in_owner_only_pages(self):
        from tests import test_org_repairs as repairs
        with store.database(self.web.service.swarm.db_path, write=True) as db:
            for n in range(6):
                failed = repairs.save(db, ok=False, now=repairs.NOW+n+1)
                repairs.save(db, failed, repairs.FIXED, repairs.ONE, now=repairs.NOW+n+1, reviewed=True)
        self.web.client = self.web.open()
        path = portal.API + "member-standing&member=rpc"
        page = self.web.client.get(path).json()
        rows = page["calculation_repairs"]
        self.assertEqual(len(rows), 6)
        self.assertEqual(page["repair_before"], rows[-1]["work"])
        older = path + "&before=" + str(page["repair_before"])
        with patch.object(org_lab, "run", side_effect=AssertionError("Opening a page ran a check")):
            last = self.web.client.get(older).json()
            self.assertNotIn("repair_before", last)
            self.assertEqual(last["calculation_repairs"], [self.card])
            for bad in ("0","-1","1&before=2","bogus"):
                self.assertEqual(self.web.client.get(path+"&before="+bad).status_code, 400)
            self.web.service.identity.validate.return_value = SimpleNamespace(role="viewer")
            self.assertEqual(self.web.client.get(older).status_code, 403)
        self.web.service.identity.validate.return_value = self.web.owner
        self.assertTrue(self.web.post("calculation-check", self.payload)["passed"])
        checked, = self.web.client.get(older).json()["calculation_repairs"]
        self.assertEqual(checked["status"], "checked")
        self.assertTrue(checked["can_recheck"])

    def test_matching_results_persist_and_retry_once_after_an_intermediate_mismatch(self):
        starting = self.web.state()
        result = self.web.post("calculation-check", dict(self.payload, expected="0"))
        self.assertFalse(result["passed"])
        mismatch = self.current()
        self.assertEqual(mismatch["status"], "mismatch")
        original = mismatch["cases"][0]
        self.assertEqual((original["input"], original["actual"], original["expected"]), ([], None, 0))
        self.web.post("calculation-check", dict(self.payload, request_id="stale"), 409)
        fresh = dict(examples.request(mismatch), request_id="revised")
        approved = self.web.post("calculation-check", fresh)
        self.assertTrue(approved["passed"])
        self.web.client = self.web.open()
        with patch.object(org_lab, "run", side_effect=AssertionError("Lost receipt ran twice")):
            self.assertEqual(self.web.post("calculation-check", fresh), approved)
            self.web.post("calculation-check", dict(fresh, expected="2"), 409)
        final = self.current()
        self.assertEqual(final["status"], "checked")
        self.assertFalse(final["can_check"])
        self.assertEqual(final["method"], "owner")
        self.assertTrue(all(c["passed"] for c in final["cases"]))
        self.assertEqual(self.web.state(), starting)
