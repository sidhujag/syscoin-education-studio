"""Restart, bounded read attempts and grant checks through the real public worker."""
from concurrent.futures import ThreadPoolExecutor
from email.utils import formatdate
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_public, org_grants, org_public, org_social, org_store
from tests import test_org_public as fixture
from tests.test_org_social import Reply, X_ME, mentions


def limited(delay="120", status=429):
    return Reply({}, status, **{"Retry-After": delay})


class Delayed(Reply):
    def __init__(self, body, arrive, status=200, **headers):
        super().__init__(body, status, **headers)
        self.arrive = arrive

    def __enter__(self):
        self.arrive()
        return super().__enter__()


class Observations(TestCase):
    def setUp(self):
        self.p = p = fixture.Public()
        self.addCleanup(p.doCleanups)
        p.setUp()
        p.budgets()
        post = p.draft()
        p.approve(post)
        p.tick(X_ME, Reply({"data":{"id":"111"}}, 201))
        self.metrics = {"data":dict(id="111", author_id="42", text=post["text"],
                                    public_metrics={"impression_count":82, "reply_count":0})}
        self.assertEqual(self.post()["measurement"]["state"], "scheduled")

    def tearDown(self):
        self.assertEqual(len(self.p.calls()), 1)
        self.assertEqual((self.post()["state"], self.post()["remote"]), ("sent", "111"))

    def post(self):
        return self.p.view()["posts"][0]

    def restart(self):
        self.p.f.restart()
        self.p.s.swarm = self.p.f.swarm

    def member_status(self):
        context = {}
        with org_store.database(self.p.f.path) as db:
            org_public.offer(db, org_store.member(db,"coordinator"), context,
                             dict(properties={},required=[]), self.p.f.now)
        return context["public_results"][0]["measurement"]

    def test_retry_first_read_once_then_follow_up_from_success(self):
        p = self.p
        self.assertTrue(p.tick(X_ME, limited(), after=21601))
        now = p.f.now
        status = self.post()["measurement"]
        self.assertEqual(status, self.member_status())
        self.assertEqual((status["state"],status["next_at"],status["missing"]), ("retry", now+120, 2))
        self.assertIn("read-only retry",status["note"])
        self.restart()
        self.assertFalse(p.tick(after=119))
        self.assertTrue(p.tick(X_ME, self.metrics, after=1))
        first, = self.post()["samples"]
        self.assertEqual(first,dict(at=now+120,counters={"impression_count":82,"reply_count":0}))
        self.assertEqual(self.post()["measurement"]["next_at"], now+120+86400)
        self.restart()
        self.assertTrue(p.tick(X_ME, self.metrics, after=86400))
        self.assertEqual(len(self.post()["samples"]),2)
        self.assertEqual(self.member_status()["state"], "complete")
        self.assertIsNone(self.post()["measurement"]["next_at"])
        rows = p.f.rows("SELECT operation,status FROM org_public_attempts ORDER BY id")
        self.assertEqual([tuple(r) for r in rows], [("verify","succeeded"),("write","succeeded"),
            ("sample","failed"),("sample","succeeded"),("sample","succeeded")])
        calls = [c.args[1] for c in p.http.request.call_args_list if c.args[1].startswith("/2/tweets/")]
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(url.startswith("/2/tweets/111?") for url in calls))

    def test_expired_permission_blocks_retry_even_on_reopen(self):
        p = self.p
        expires = p.f.now+21601+120
        p.f.update("UPDATE org_grants SET expires_at=? WHERE action='social_read'", expires)
        p.tick(X_ME, limited(), after=21601)
        self.restart()
        before = p.http.request.call_count
        self.assertFalse(p.tick(after=120))
        self.assertEqual(p.http.request.call_count, before)
        self.assertEqual(self.member_status()["state"], "blocked")
        self.assertIn("permission", self.post()["measurement"]["note"])
        self.assertFalse(self.post()["samples"])

    def test_expiry_between_identity_and_metrics_prevents_lookup(self):
        p = self.p
        p.tick(X_ME, limited(), after=21601)
        self.restart()
        end = p.f.now+121
        p.f.update("UPDATE org_grants SET expires_at=? WHERE action='social_read'", end)
        def expire(*args):
            p.f.now=end
            return dict(account_id="42",handle="StudioMember")
        with patch.object(org_social,"identity",side_effect=expire), patch.object(org_social,"observe") as observe:
            self.assertTrue(p.tick(after=120))
            observe.assert_not_called()
        self.assertFalse(self.post()["samples"])

    def test_identity_rate_limit_uses_later_reset_and_checks_identity_again(self):
        p=self.p
        reset=p.f.now+21601+361
        failure=Reply({},429,**{"Retry-After":"90","X-Rate-Limit-Reset":str(reset)})
        self.assertTrue(p.tick(failure,after=21601))
        self.restart()
        self.assertEqual(self.post()["measurement"]["next_at"],reset)
        self.assertFalse(p.tick(after=360))
        self.assertTrue(p.tick(X_ME,self.metrics,after=1))
        self.assertEqual(self.post()["measurement"]["recorded"],1)
        self.assertEqual([call.args[1].split("?")[0] for call in p.http.request.call_args_list[-3:]],
                         ["/2/users/me","/2/users/me","/2/tweets/111"])

    def test_old_receipt_without_a_schedule_is_missing_and_cannot_start_new_work(self):
        p=self.p
        p.f.update("UPDATE org_public_posts SET next_at=NULL,issue='Provider refused the operation.'")
        self.restart()
        self.assertEqual(self.member_status()["state"],"missing")
        self.assertTrue(p.tick(X_ME,mentions(),after=86400))
        self.assertEqual(p.f.one("SELECT count(*) FROM org_public_attempts WHERE operation='sample'")[0],0)
        self.assertIn("No more reads",self.post()["measurement"]["note"])

    def test_same_account_reconnect_does_not_clear_the_provider_cooldown(self):
        p=self.p
        p.tick(X_ME, limited(), after=21601)
        self.restart()
        p.connect(rev=2)
        before = p.http.request.call_count
        self.assertFalse(p.tick(after=119))
        self.assertEqual(p.http.request.call_count,before)
        self.assertTrue(p.tick(X_ME,after=1))
        self.assertTrue(p.tick(X_ME,self.metrics))
        self.assertEqual(self.post()["measurement"]["recorded"],1)

    def test_cost_hold_survives_reopen_and_prevents_an_unfunded_read(self):
        p=self.p
        p.f.update("UPDATE org_grants SET limit_micros=800000 WHERE action='social_read'")
        p.tick(X_ME, limited(), after=21601)
        self.restart()
        before = p.http.request.call_count
        self.assertFalse(p.tick(after=86400))
        self.assertEqual(p.http.request.call_count,before)
        self.assertEqual(self.member_status()["state"],"blocked")

    def test_more_than_one_day_http_date_and_stopped_retry(self):
        p = self.p
        end = p.f.now+21601+90000
        p.tick(X_ME, limited(formatdate(end,usegmt=True), 503), after=21601)
        self.assertEqual(self.post()["measurement"]["next_at"], end)
        self.restart()
        self.assertFalse(p.tick(after=89999))
        p.f.stop()
        before = p.http.request.call_count
        self.assertFalse(p.tick(after=1))
        self.assertEqual(p.http.request.call_count,before)
        self.assertFalse(self.post()["samples"])

    def test_three_attempt_bound_survives_restart_and_does_not_replace_missing_with_zero(self):
        p = self.p
        for delay in (21601,120,300):
            self.assertTrue(p.tick(X_ME, limited(), after=delay))
            self.restart()
        self.assertIn("retry limit",self.post()["issue"])
        self.assertEqual(self.member_status()["state"], "missing")
        self.assertIsNone(self.post()["measurement"]["next_at"])
        self.assertTrue(p.tick(X_ME,mentions(),after=86400))
        self.assertEqual(p.f.one("SELECT count(*) FROM org_public_attempts WHERE operation='sample'")[0],3)
        self.assertFalse(self.post()["samples"])

    def test_followup_has_an_independent_retry_budget(self):
        p = self.p
        # Ceiling includes verification plus five sample attempts.
        p.f.update("UPDATE org_grants SET limit_micros=2400000 WHERE action='social_read'")
        p.tick(X_ME, TimeoutError(), after=21601)
        p.tick(X_ME, limited(), after=60)
        p.tick(X_ME, self.metrics, after=300)
        self.restart()
        p.tick(X_ME, limited(), after=86400)
        self.assertEqual(self.member_status()["state"],"retry")
        p.tick(X_ME, self.metrics, after=120)
        self.assertEqual(len(self.post()["samples"]),2)

    def test_expired_read_lease_retries_without_republishing(self):
        p = self.p
        with patch.object(org_social,"observe",side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                p.tick(X_ME, after=21601)
        self.assertEqual(self.member_status()["state"],"reading")
        self.restart()
        p.tick(X_ME,mentions(),after=cloud_public.TIMEOUT)
        self.assertEqual(self.member_status()["state"],"retry")
        p.tick(X_ME,self.metrics,after=60)
        self.assertEqual(len(self.post()["samples"]),1)

    def overlap(self, status, *, delay=1200, while_waiting=None):
        """Pause one real worker inside the GET while another recovers its expired lease."""
        p=self.p
        ready,release=Event(),Event()
        def wait():
            ready.set()
            if not release.wait(10):
                raise TimeoutError()
        response=Delayed(self.metrics,wait,status,**{"Retry-After":str(delay)})
        with ThreadPoolExecutor(max_workers=1) as pool:
            first=pool.submit(p.tick,X_ME,response,after=21601)
            try:
                self.assertTrue(ready.wait(10))
                self.restart()
                self.assertTrue(p.tick(X_ME,mentions(),after=cloud_public.TIMEOUT))
                self.assertEqual(self.member_status()["state"],"retry")
                if while_waiting:
                    while_waiting()
            finally:
                release.set()
            self.assertTrue(first.result(timeout=10))
        self.restart()

    def late_wait(self,status):
        self.overlap(status)
        p=self.p
        self.assertFalse(self.post()["samples"])
        self.assertEqual(self.member_status()["next_at"],p.f.now+1200)
        before=p.http.request.call_count
        self.assertFalse(p.tick(after=1199))
        self.assertEqual(p.http.request.call_count,before)
        self.assertTrue(p.tick(X_ME,self.metrics,after=1))
        self.assertEqual(self.member_status()["next_at"],p.f.now+org_store.DAY)
        self.assertEqual([r[0] for r in p.f.rows("""SELECT status FROM org_public_attempts
            WHERE operation='sample' ORDER BY id""")],["unknown","succeeded"])

    def test_late_429_after_sibling_recovery(self):
        self.late_wait(429)

    def test_late_503_after_sibling_recovery(self):
        self.late_wait(503)

    def test_late_result_cannot_replace_newer_sample(self):
        p=self.p
        def first_retry():
            metrics={"data":dict(self.metrics["data"],public_metrics={"impression_count":90})}
            self.assertTrue(p.tick(X_ME,metrics,after=60))
        self.overlap(200,while_waiting=first_retry)
        sample,=self.post()["samples"]
        self.assertEqual(sample["counters"]["impression_count"],90)
        self.assertEqual(self.member_status()["next_at"],sample["at"]+org_store.DAY)

    def test_late_rate_limit_cannot_shorten_newer_cooldown(self):
        p=self.p
        self.overlap(429,delay=500,while_waiting=lambda:p.tick(X_ME,limited("1700"),after=60))
        self.assertEqual(self.member_status()["next_at"],p.f.now+1700)
        self.assertFalse(p.tick(after=1699))
        self.assertTrue(p.tick(X_ME,self.metrics,after=1))

    def test_late_rate_limit_cannot_follow_replaced_grant(self):
        from tests.test_org_grants import TARGETS, payload
        p=self.p
        def replace():
            with org_store.database(p.f.path,write=True) as db:
                org_grants.manage(db,p.f.now,dict(action="revoke",id=3,revision=1),[])
                grant=payload(actor="marketing",team=False,target="x:42",operation="social_read",
                              limit_micros=2000000,max_micros=400000,expires_at=p.f.now+org_store.DAY)
                org_grants.manage(db,p.f.now,grant,TARGETS)
        self.overlap(429,while_waiting=replace)
        self.assertEqual(self.member_status()["next_at"],p.f.now+60)
        self.assertTrue(p.tick(X_ME,self.metrics,after=60))

    def test_late_rate_limit_cannot_follow_a_reconnected_account(self):
        p=self.p
        def reconnect():
            p.connect(rev=2)
            self.assertTrue(p.tick(X_ME))
        self.overlap(503,while_waiting=reconnect)
        self.assertEqual(p.f.one("SELECT retry_at FROM org_public_accounts")[0],0)
        self.assertTrue(p.tick(X_ME,self.metrics,after=60))

    def test_late_rate_limit_cannot_cross_stop(self):
        self.overlap(429,while_waiting=self.p.f.stop)
        self.assertEqual(self.p.f.one("SELECT retry_at FROM org_public_accounts")[0],0)
        self.assertFalse(self.p.tick(after=60))

    def delayed_success(self, *, identity=False, delay=cloud_public.TIMEOUT):
        p=self.p
        def advance():
            p.f.now+=delay
        reply=Delayed(X_ME if identity else self.metrics,advance)
        responses=(reply,self.metrics) if identity else (X_ME,reply)
        before=p.http.request.call_count
        self.assertTrue(p.tick(*responses,after=21601))
        self.restart()
        if delay>=cloud_public.TIMEOUT:
            self.assertEqual(p.http.request.call_count-before,1 if identity else 2)
            self.assertFalse(self.post()["samples"])
            self.assertEqual(self.member_status()["next_at"],p.f.now+60)
            self.assertTrue(p.tick(X_ME,self.metrics,after=60))
        self.assertEqual(len(self.post()["samples"]),1)

    def test_without_sibling_expired_metric_response_remains_retryable(self):
        self.delayed_success()

    def test_without_sibling_late_identity_does_not_fetch_counters(self):
        self.delayed_success(identity=True,delay=cloud_public.TIMEOUT+1)

    def test_metric_response_one_second_before_expiry_is_current(self):
        self.delayed_success(delay=cloud_public.TIMEOUT-1)

    def test_wrong_author_is_permanent_and_missing_counters_are_distinct_from_zero(self):
        p = self.p
        p.tick(X_ME, {"data":dict(self.metrics["data"],author_id="99")}, after=21601)
        self.assertFalse(self.post()["samples"])
        self.assertEqual(self.member_status()["state"],"missing")
        self.assertIsNone(self.post()["measurement"]["next_at"])

    def test_no_metrics_does_not_invent_zeroes(self):
        self.p.tick(X_ME, {"data":dict(self.metrics["data"],public_metrics={})}, after=21601)
        self.assertEqual(self.post()["samples"][0]["counters"],{})
        self.assertIn("no counters",self.member_status()["note"])
        self.p.tick(X_ME,self.metrics,after=86400)
        self.assertEqual(self.post()["measurement"]["missing"],1)
        self.assertEqual(self.member_status()["state"],"missing")
