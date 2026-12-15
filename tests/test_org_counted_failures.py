"""Check stop attribution against isolated, out-of-order worker receipts."""
import re
from unittest import TestCase

from studio import organization, org_runtime as runtime, org_store as store
from studio.swarm import StepError
from tests import test_org_runtime as scripted


class CountedFailures(TestCase):
    def setUp(self):
        self.f = scripted.OrganizationRuntime()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def reserve(self, actor, slot):
        with store.database(self.f.path, write=True) as db:
            key, *_ = runtime._reserve(db, store.settings(db), actor, self.f.now,
                                      slot=runtime.WORKER_SLOTS[slot])
            db.execute("UPDATE org_turns SET status='working',charged=1,sent_at=? WHERE id=?",
                       (self.f.now, key))
            return key

    def issue(self):
        return organization.read(self.f.swarm, now=self.f.now)["config"]["issue"]

    def test_late_same_second_receipt_cannot_change_the_stop_after_restart(self):
        first = self.reserve("engineering", 0)
        late = self.reserve("marketing", 1)
        third = self.reserve("protocol", 2)

        def reject(key):
            runtime._fail(self.f.path, key, self.f.now, "Turn rejected. No decisions were applied.",
                          usage=scripted.USAGE, member_only=True)

        reject(first)
        fourth = self.reserve("auxpow", 0)
        reject(fourth)
        reject(third)
        before = self.issue()
        reject(late)
        self.f.restart()
        self.assertEqual(before, self.issue())
        self.assertEqual(re.findall(r"#(\d+)", before), [str(first), str(fourth), str(third)])
        self.assertEqual(self.f.usage()["calls"], 4)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_turns WHERE status='failed'")[0], 4)

    def test_provider_cause_labels_include_model_and_context_errors_with_or_without_usage(self):
        def fail():
            raise StepError(cause, usage=usage)

        for cause, usage in (("The selected Codex model is unavailable.", scripted.USAGE),
                             ("The draft exceeded the Codex context window.", None),
                             ("Codex returned a draft that did not match the requested schema.", scripted.USAGE)):
            self.assertTrue(self.f.tick(after=60, during=fail))
        self.f.restart()
        self.assertEqual(self.issue().count("provider error"), 3)

    def test_success_and_unspent_refusal_do_not_appear_in_next_stop(self):
        def failed():
            raise StepError("Codex reported a service interruption.", usage=scripted.USAGE)

        def busy():
            raise StepError("Busy", unspent=True, wait=30)

        self.assertTrue(self.f.tick(during=failed))
        self.assertTrue(self.f.tick(after=60))
        self.assertTrue(self.f.tick(after=60, during=failed))
        self.assertTrue(self.f.tick(after=60, before=busy))
        self.assertTrue(self.f.tick(after=60, during=failed))
        self.assertTrue(self.f.tick(after=60, during=failed))
        self.assertEqual(re.findall(r"#(\d+)", self.issue()), ["3", "5", "6"])

    def test_upgrade_does_not_guess_legacy_ids_and_next_plan_has_its_own_receipts(self):
        def failed():
            raise StepError("The selected Codex model is unavailable.", usage=scripted.USAGE)

        for _ in range(3):
            self.assertTrue(self.f.tick(after=60, during=failed))
        self.f.update("DROP TABLE org_counted_failures")
        self.f.restart()
        legacy = self.issue()
        self.assertNotIn("#", legacy)
        self.assertIn("did not record every turn ID", legacy)
        self.assertEqual(self.f.usage()["calls"], 3)
        self.f.owner_action("start")
        for _ in range(3):
            self.assertTrue(self.f.tick(after=60, during=failed))
        self.assertEqual(re.findall(r"#(\d+)", self.issue()), ["4", "5", "6"])
