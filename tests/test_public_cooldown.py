"""A previous metrics request can set a cooldown during a newer worker's preflight."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest import TestCase

from studio import cloud_public as worker, org_grants, org_store
from tests import test_public_measurements as measurements
from tests.test_org_social import X_ME, Reply


EMPTY={"meta":{"result_count":0}}


class Cooldown(TestCase):
    def setUp(self):
        self.obs=measurements.Observations()
        self.addCleanup(self.obs.doCleanups)
        self.obs.setUp()
        self.p=self.obs.p

    def overlap(self,op="write",*,issued=False,status=429):
        p=self.p
        ready,release=Event(),Event()

        def pause():
            ready.set()
            if not release.wait(10):
                raise TimeoutError()

        old=measurements.Delayed({},pause,status,**{"Retry-After":"1200"})
        with ThreadPoolExecutor(max_workers=1) as executor:
            first=executor.submit(p.tick,X_ME,old,after=worker.INTERVAL+1)
            try:
                self.assertTrue(ready.wait(10))
                self.obs.restart()
                delay=worker.TIMEOUT+1
                if op=="write":
                    prior=self.obs.post()["id"]
                    p.approve(p.draft(prior=prior,body="Use the corrected network for this example."))
                    response={"data":{"id":"222"}}
                elif op=="poll":
                    response=EMPTY
                else:
                    self.assertTrue(p.tick(X_ME,EMPTY,after=delay))
                    delay=60
                    response=self.obs.metrics

                def finish():
                    release.set()
                    self.assertTrue(first.result(timeout=10))

                before=p.http.request.call_count
                if issued:
                    self.assertTrue(p.tick(X_ME,measurements.Delayed(response,finish),after=delay))
                else:
                    self.assertTrue(p.tick(measurements.Delayed(X_ME,finish),response,after=delay))
                self.assertEqual(p.http.request.call_count-before,2 if issued else 1)
            finally:
                release.set()
        self.obs.restart()
        self.assertEqual(p.f.one("SELECT retry_at FROM org_public_accounts")[0],p.f.now+1200)
        attempt=p.f.one("SELECT * FROM org_public_attempts ORDER BY id DESC LIMIT 1")
        self.assertEqual(attempt["status"],"succeeded" if issued else "waiting")
        self.assertEqual(attempt["operation"],op)
        return attempt

    def resume(self,attempt,response):
        p=self.p
        before=p.http.request.call_count
        self.assertFalse(p.tick(after=1199))
        self.assertEqual(p.http.request.call_count,before)
        self.obs.restart()
        self.assertTrue(p.tick(X_ME,response,after=1))
        self.assertEqual(p.http.request.call_count,before+2)
        self.assertEqual(tuple(p.f.one("""SELECT id,claim,status FROM org_public_attempts
            ORDER BY id DESC LIMIT 1""")),(attempt["id"],attempt["claim"],"succeeded"))

    def test_correction_resumes_once_even_with_one_slot_and_no_extra_budget(self):
        p=self.p
        attempt=self.overlap()
        self.assertEqual(self.obs.post()["state"],"queued")
        self.assertEqual(len(p.calls()),1)
        self.resume(attempt,Reply({"data":{"id":"222"}},201))
        self.assertEqual(self.obs.post()["remote"],"222")
        self.assertEqual(tuple(p.f.one("""SELECT outcome,max_micros,spent_micros FROM org_grant_claims
            WHERE action='correct'""")),("succeeded",400000,None))
        self.obs.restart()
        p.tick(X_ME,self.obs.metrics)
        self.assertEqual(len(p.calls()),2)

    def test_last_funded_sample_resumes_without_losing_a_retry(self):
        p=self.p
        # Verification, expired sample, interim poll and one reserved observation.
        p.f.update("UPDATE org_grants SET day_limit=4 WHERE action='social_read'")
        attempt=self.overlap("sample",status=503)
        self.assertFalse(self.obs.post()["samples"])
        self.assertEqual(self.obs.post()["measurement"]["next_at"],p.f.now+1200)
        self.assertIn(self.obs.post()["measurement"]["state"],("retry","scheduled"))
        self.resume(attempt,self.obs.metrics)
        self.assertEqual(self.obs.post()["samples"][0]["counters"]["impression_count"],82)
        self.assertEqual([r[0] for r in p.f.rows("""SELECT status FROM org_public_attempts
            WHERE operation='sample' ORDER BY id""")],["unknown","succeeded"])

    def test_poll_only_moves_cursor_on_delivery(self):
        p=self.p
        before=p.f.one("SELECT cursor FROM org_public_accounts")[0]
        attempt=self.overlap("poll")
        self.assertEqual(p.f.one("SELECT cursor FROM org_public_accounts")[0],before)
        self.resume(attempt,EMPTY)
        self.assertEqual(p.f.one("SELECT cursor FROM org_public_accounts")[0],p.f.now)

    def test_worker_already_reading_can_record_a_valid_sample(self):
        self.overlap("sample",issued=True)
        self.assertEqual(len(self.obs.post()["samples"]),1)
        self.assertFalse(self.p.tick(after=1199))

    def test_worker_already_sending_settles_once(self):
        self.overlap(issued=True)
        self.assertEqual(self.obs.post()["remote"],"222")
        self.assertFalse(self.p.tick(after=1199))
        self.assertEqual(len(self.p.calls()),2)

    def test_stop_retires_wait_and_holds_unknown_preflight_cost(self):
        p=self.p
        self.overlap()
        p.f.stop()
        before=p.http.request.call_count
        self.assertTrue(p.tick(after=10))
        self.assertFalse(p.tick(after=1200))
        self.assertEqual(p.http.request.call_count,before)
        self.assertEqual(self.obs.post()["state"],"held")
        self.assertEqual(tuple(p.f.one("""SELECT outcome,spent_micros FROM org_grant_claims
            WHERE action='correct'""")),("failed",None))

    def test_revocation_during_wait_prevents_resumption(self):
        p=self.p
        attempt=self.overlap()
        grant,=p.f.one("SELECT grant_id FROM org_grant_claims WHERE id=?",attempt["claim"])
        with org_store.database(p.f.path,write=True) as db:
            org_grants.manage(db,p.f.now,dict(action="revoke",id=grant,revision=1),[])
        self.assertTrue(p.tick(after=1200))
        self.assertEqual(self.obs.post()["state"],"held")
        self.assertEqual(len(p.calls()),1)

    def test_owner_cancellation_during_wait_is_final(self):
        p=self.p
        self.overlap()
        post=self.obs.post()
        worker.edit(p.s,dict(action="cancel",post_id=post["id"],digest=post["digest"],approved=True,remote=""))
        self.assertTrue(p.tick(after=1200))
        self.assertEqual(self.obs.post()["state"],"declined")
        self.assertEqual(len(p.calls()),1)

    def test_identity_verified_again_after_reopening(self):
        p=self.p
        self.overlap()
        self.assertTrue(p.tick({"data":dict(X_ME["data"],id="43")},after=1200))
        self.assertEqual(p.view()["accounts"][0]["state"],"blocked")
        self.assertEqual(len(p.calls()),1)

    def test_resumed_submission_with_missing_receipt_is_never_replayed(self):
        p=self.p
        self.overlap()
        self.assertTrue(p.tick(X_ME,TimeoutError(),after=1200))
        self.obs.restart()
        self.assertEqual(self.obs.post()["state"],"unknown")
        p.tick(X_ME,self.obs.metrics)
        self.assertEqual(len(p.calls()),2)

    def test_changed_connection_does_not_inherit_waiting_write(self):
        p=self.p
        self.overlap()
        p.connect(rev=2)
        before=p.http.request.call_count
        self.assertTrue(p.tick(after=1200))
        self.assertEqual(p.http.request.call_count,before)
        self.assertEqual(self.obs.post()["state"],"held")

    def test_preflight_wait_without_any_request_can_settle_at_zero(self):
        p=self.p
        p.approve(p.draft(prior=self.obs.post()["id"],body="Use the corrected network for this example."))
        def cooldown(*args):
            p.f.update("UPDATE org_public_accounts SET retry_at=?",p.f.now+600)
            return p.key.return_value
        p.key.side_effect=cooldown
        before=p.http.request.call_count
        self.assertTrue(p.tick())
        self.assertEqual(self.obs.post()["state"],"queued")
        p.f.stop()
        self.assertTrue(p.tick())
        self.assertEqual(p.http.request.call_count,before)
        self.assertEqual(tuple(p.f.one("""SELECT outcome,spent_micros FROM org_grant_claims
            WHERE action='correct'""")),("failed",0))

    def test_reconciliation_keeps_the_selected_native_id_without_resubmitting(self):
        p=self.p
        post=p.draft(prior=self.obs.post()["id"],body="Use the corrected network for this example.")
        p.approve(post)
        self.assertTrue(p.tick(X_ME,TimeoutError()))
        worker.edit(p.s,dict(action="reconcile",post_id=post["id"],digest=post["digest"],approved=True,remote="222"))
        def cooldown():
            p.f.update("UPDATE org_public_accounts SET retry_at=?",p.f.now+1200)
        self.assertTrue(p.tick(measurements.Delayed(X_ME,cooldown)))
        self.assertEqual(p.f.one("SELECT candidate FROM org_public_posts WHERE id=?",post["id"])[0],"222")
        self.obs.restart()
        check=dict(data=dict(self.obs.metrics["data"],text=post["text"],id="222"))
        self.assertTrue(p.tick(X_ME,check,after=1200))
        self.assertEqual(self.obs.post()["remote"],"222")
        self.assertEqual(len(p.calls()),2)


class Reddit(TestCase):
    def test_cooldown_arrives_during_required_community_check(self):
        from tests.test_org_public import Public, ME, ABOUT
        p=Public()
        self.addCleanup(p.doCleanups)
        p.setUp()
        p.ready("reddit")
        p.approve(p.draft("reddit"))
        def cooldown():
            p.f.update("UPDATE org_public_accounts SET retry_at=?",p.f.now+1200)
        self.assertTrue(p.tick(ME,measurements.Delayed(ABOUT,cooldown)))
        self.assertEqual(p.view()["posts"][0]["state"],"queued")
        self.assertFalse(p.calls())
        self.assertTrue(p.tick(ME,ABOUT,{"json":{"errors":[],"data":{"name":"t3_example"}}},after=1200))
        self.assertEqual(p.view()["posts"][0]["remote"],"t3_example")
        self.assertEqual(len(p.calls()),1)
