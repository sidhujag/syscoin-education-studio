"""Owner diagnostics for a shared pause before hosted dispatch. No live sends."""
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_provider, org_runtime as runtime, org_store as store
from tests import test_cloud_runtime


class UnspentStatus(TestCase):
    def setUp(self):
        self.f = f = test_cloud_runtime.HostedRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.swarm.org_parallelism = 8
        f.act("start", budget=5000, concurrency=8)
        f.act("message", member_id="coordinator", body="Can we review the checklist?")

    def status(self, after=0):
        with store.database(self.f.path) as db:
            db.execute("PRAGMA query_only=ON")
            return runtime.unspent_status(db, self.f.now + after)

    def reject(self, message, *, after=0, wait=60):
        def fail():
            raise runtime.StepError(message, unspent=True, wait=wait)
        self.f.before = fail
        self.assertTrue(self.f.tick(after))

    def test_preparation_error_persists_until_retry_and_preserves_backoff(self):
        f = self.f
        provider = cloud_provider.Provider(lambda: "fixture")
        with patch.object(f.swarm, "org_api_request", provider), patch.object(cloud_provider, "MAX_REQUEST_BYTES", 32):
            self.assertTrue(f.tick())
        self.assertEqual(self.status(), dict(retry_at=f.now+60, reason=cloud_provider._SIZE,
                                             recent=1, member_id="coordinator"))
        f.restart()
        f.swarm.org_parallelism = 8
        f.act("message", member_id="engineering", body="Any progress?")
        self.assertFalse(f.tick(59))
        self.assertEqual(self.status()["reason"], cloud_provider._SIZE)
        self.assertIsNone(self.status(1))
        self.reject(cloud_provider._NETWORK, after=1)
        status = self.status()
        self.assertEqual((status["recent"],status["reason"],status["retry_at"]),
                         (2,cloud_provider._NETWORK,f.now+120))
        self.assertEqual(f.row("SELECT count(*),sum(charged) FROM org_turns WHERE result='Waiting for hosted API capacity.'"),
                         (2,0))
        self.assertEqual(f.row("SELECT count(*) FROM org_unspent_wait"), (1,))
        self.assertEqual(f.row("SELECT enabled,failures FROM org_control"), (1,0))
        self.assertFalse(f.sent)
        f.before = None
        self.assertTrue(f.tick(120))
        self.assertIsNone(self.status())

    def test_legacy_receipt_is_read_only_and_epoch_scoped(self):
        f = self.f
        self.reject(cloud_provider._CONFIG)
        with store.database(f.path, write=True) as db:
            db.execute("DROP TABLE org_unspent_wait")
        self.assertEqual(self.status(), dict(retry_at=f.now+60, reason=runtime._API_WAIT,
                                             recent=1, member_id="coordinator"))
        f.act("stop")
        self.assertIsNone(self.status())
        f.act("start", budget=5000, concurrency=8)
        self.assertIsNone(self.status())
        self.reject(cloud_provider._KEY)
        self.assertEqual(self.status()["recent"],1)
        self.assertEqual(self.status()["reason"],cloud_provider._KEY)

    def test_untrusted_error_and_unknown_codes_stay_generic(self):
        f = self.f
        self.reject(cloud_provider._KEY+" with private detail")
        self.assertEqual(self.status()["reason"], runtime._API_WAIT)
        self.assertEqual(f.row("SELECT reason FROM org_unspent_wait"), ("",))
        with store.database(f.path, write=True) as db:
            db.execute("UPDATE org_unspent_wait SET reason='untrusted text'")
        self.assertEqual(self.status()["reason"], runtime._API_WAIT)

    def test_long_provider_pause_preserves_its_cause_without_inflating_count(self):
        self.reject(cloud_provider._NETWORK, wait=1200)
        self.assertEqual(self.status(899)["recent"],1)
        self.assertEqual(self.status(900), dict(retry_at=self.f.now+1200, reason=cloud_provider._NETWORK,
                                                recent=0, member_id="coordinator"))
        self.assertIsNone(self.status(1200))

    def test_simultaneous_refusals_identify_the_last_receipt_without_shortening_a_hold(self):
        f = self.f
        with store.database(f.path, write=True) as db:
            ctl = store.settings(db)
            first = runtime._reserve(db,ctl,"coordinator",f.now,slot="Org worker 1")[0]
            second = runtime._reserve(db,ctl,"engineering",f.now,slot="Org worker 2")[0]
        runtime._fail(f.path,second,f.now,runtime._API_WAIT,unspent=True,wait=600,wait_cause=cloud_provider._KEY)
        runtime._fail(f.path,first,f.now,runtime._API_WAIT,unspent=True,wait=10,wait_cause=cloud_provider._CONFIG)
        self.assertEqual(self.status(), dict(retry_at=f.now+600, reason=cloud_provider._CONFIG,
                                             recent=2, member_id="coordinator"))

    def test_missing_receipt_does_not_borrow_another_epoch(self):
        f = self.f
        self.reject(cloud_provider._SIZE)
        with store.database(f.path, write=True) as db:
            db.execute("UPDATE org_control SET epoch=epoch+1")
        self.assertEqual(self.status(), dict(retry_at=f.now+60, reason=runtime._API_WAIT, recent=0, member_id=None))

    def test_charged_error_and_normal_spacing_are_not_unspent(self):
        self.assertTrue(self.f.tick())
        self.assertIsNone(self.status())
        def fail():
            raise runtime.StepError(cloud_provider._TIMEOUT, uncertain=True)
        self.f.during = fail
        self.assertTrue(self.f.tick(5))
        self.assertEqual(self.f.row("SELECT sum(charged) FROM org_turns"), (2,))
        self.assertIsNone(self.status())
