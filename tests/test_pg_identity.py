"""Disposable PostgreSQL only. Simulate signed claims at the shared Google verifier."""

from concurrent.futures import ThreadPoolExecutor
import os
from threading import Barrier, Event
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import cloud_identity as google, pg_identity as auth
from tests.test_cloud_identity import CLIENT, OWNER, VIEWER, CREDENTIAL, SUB, claims


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Set STUDIO_TEST_PG_URL to a disposable Postgres database")
class SharedIdentity(TestCase):
    def setUp(self):
        from tests.pg_fixture import pg_pool
        self.pool = self.enterContext(pg_pool())
        self.now = 1800000000
        self.verify = self.enterContext(patch.object(google, "_verify"))

    def service(self, client=CLIENT, owner=OWNER, viewers=(VIEWER,)):
        return auth.Identity(client, owner, viewers, pool=self.pool, clock=lambda: self.now)

    def login(self, service, *, current=None, viewer=False, **extra):
        nonce = service.nonce()
        if viewer:
            extra.update(email=VIEWER.upper(), hd="example.org", sub="viewer-subject")
        self.verify.return_value = claims(self.now, nonce, **extra)
        return service.login(CREDENTIAL, nonce, current=current)

    def test_concurrent_cold_start_nonce_login_read_and_logout(self):
        with ThreadPoolExecutor(max_workers=4) as workers:
            first, second, third, fourth = workers.map(lambda _: self.service(), range(4))
        nonce = first.nonce()
        self.verify.return_value = claims(self.now, nonce, role="viewer")
        token, user = second.login(CREDENTIAL, nonce)
        self.verify.assert_called_once_with(CREDENTIAL, CLIENT)
        self.assertEqual((user.email, user.role), (OWNER, "owner"))
        self.assertEqual(third.validate(token, fresh=True), user)
        self.assertEqual(self.service(owner=OWNER.upper()).validate(token), user)
        with self.assertRaises(google.Denied):
            first.login(CREDENTIAL, nonce)
        fourth.logout(token)
        self.assertIsNone(first.validate(token))
        self.assertIsNone(self.service().validate(token))

    def test_one_sign_in_wins_across_two_independent_connection_pools(self):
        from studio.pg_store import Pool
        with self.pool.connection() as db:
            schema = db.execute("SELECT current_schema()").fetchone()[0]
        other = Pool(os.environ["STUDIO_TEST_PG_URL"], schema=schema)
        self.addCleanup(other.close)
        first = self.service()
        second = auth.Identity(CLIENT, OWNER, [VIEWER], pool=other, clock=lambda: self.now)
        nonce = first.nonce()
        self.verify.return_value = claims(self.now, nonce)
        ready = Barrier(2)

        def sign_in(service):
            ready.wait(5)
            try:
                return service.login(CREDENTIAL, nonce)[0]
            except auth.Denied:
                return None

        with ThreadPoolExecutor(max_workers=2) as workers:
            tokens = list(workers.map(sign_in, (first, second)))
        self.assertEqual(tokens.count(None), 1)
        self.verify.assert_called_once_with(CREDENTIAL, CLIENT)
        token = next(t for t in tokens if t)
        self.assertEqual(first.validate(token).email, OWNER)
        second.logout(token)
        self.assertIsNone(first.validate(token))

    def test_failed_session_write_rolls_back_rotation_but_consumes_challenge(self):
        first, second = self.service(), self.service()
        current, user = self.login(first)
        sibling, _ = self.login(second)
        nonce = second.nonce()
        self.verify.return_value = claims(self.now, nonce)
        # Simulate a rejected insert after the old session has been removed.
        with patch.object(auth.secrets, "token_urlsafe", return_value=sibling):
            with self.assertRaises(auth.Unavailable):
                first.login(CREDENTIAL, nonce, current=current)
        self.assertEqual(second.validate(current), user)
        self.assertEqual(first.validate(sibling), user)
        with self.assertRaises(auth.Denied):
            second.login(CREDENTIAL, nonce, current=current)

    def test_configuration_change_cannot_promote_a_saved_grant(self):
        first = self.service()
        token, user = self.login(first, viewer=True, role="owner")
        self.assertEqual(user.role, "viewer")
        for other in (self.service("second.apps.googleusercontent.com"), self.service(viewers=()),
                      self.service(owner=VIEWER, viewers=[OWNER])):
            self.assertIsNone(other.validate(token))
            with self.assertRaises(auth.Denied):
                other.login(CREDENTIAL, first.nonce())
        self.assertEqual(first.validate(token), user)

    def test_bindings_and_sessions_only_persist_digests(self):
        first = self.service()
        token, _ = self.login(first)
        nonce = first.nonce()
        with self.pool.connection() as db:
            for table in ("studio_auth_accounts", "studio_auth_challenges", "studio_auth_sessions"):
                rows = db.execute(f"SELECT * FROM {table}").fetchall()
                self.assertTrue(rows)
                for secret in (OWNER, SUB, CREDENTIAL, token, nonce):
                    self.assertNotIn(secret, repr(rows))
                    self.assertNotIn(secret.encode().hex(), repr(rows))
        first.logout(token)
        with self.assertRaises(auth.Denied):
            self.login(self.service(), sub="replacement-subject")
        with self.assertRaises(auth.Denied):
            self.login(self.service(), email=VIEWER, hd="example.org")
        new, _ = self.login(self.service())
        self.assertTrue(first.validate(new))

    def test_no_grant_and_nonce_stays_consumed_on_failure(self):
        first, second = self.service(), self.service()
        for change in ({"iss": "https://example.org"}, {"aud": ["other"]}, {"azp": "other"},
                       {"email_verified": 1}, {"email_verified": "true"}, {"email": "guest@gmail.com"},
                       {"email": VIEWER}, {"hd": "", "email": VIEWER}, {"sub": ""},
                       {"iat": self.now+1}, {"exp": self.now}, {"iat": self.now - auth.FRESH_SECONDS},
                       {"exp": True}, {"nonce": "wrong"}):
            with self.subTest(fields=change):
                nonce = first.nonce()
                self.verify.return_value = {**claims(self.now, nonce), **change}
                with self.assertRaises(auth.Denied):
                    second.login(CREDENTIAL, nonce)
                self.verify.return_value = claims(self.now, nonce)
                with self.assertRaises(auth.Denied):
                    first.login(CREDENTIAL, nonce)
        nonce = first.nonce()
        self.verify.side_effect = google.Unavailable()
        with self.assertRaises(auth.Unavailable):
            second.login(CREDENTIAL, nonce)
        with self.assertRaises(auth.Denied):
            first.login(CREDENTIAL, nonce)
        with self.pool.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM studio_auth_sessions").fetchone(), (0,))
            self.assertEqual(db.execute("SELECT count(*) FROM studio_auth_challenges").fetchone(), (0,))

    def test_expired_before_or_during_google_verification(self):
        first, second = self.service(), self.service()
        nonce = first.nonce()
        self.now += auth.NONCE_SECONDS
        with self.assertRaises(auth.Denied):
            second.login(CREDENTIAL, nonce)
        self.verify.assert_not_called()
        nonce = first.nonce()

        def delayed(*_):
            self.now += auth.NONCE_SECONDS
            return claims(self.now, nonce)

        self.verify.side_effect = delayed
        with self.assertRaises(auth.Denied):
            second.login(CREDENTIAL, nonce)

    def test_expiry_and_reauthentication_with_independent_instances(self):
        first, second = self.service(), self.service()
        token, user = self.login(first, iat=self.now-60)
        other, _ = self.login(first)
        self.now += auth.FRESH_SECONDS - 60
        self.assertIsNone(second.validate(token, fresh=True))
        self.assertEqual(second.validate(token), user)
        with self.assertRaises(auth.Denied):
            self.login(second, current=token, viewer=True)
        self.assertEqual(first.validate(token), user)
        renewed, fresh = self.login(second, current=token)
        self.assertNotEqual(renewed, token)
        self.assertIsNone(first.validate(token))
        self.assertEqual(first.validate(renewed, fresh=True), fresh)
        self.assertTrue(second.validate(other))
        self.now += auth.SESSION_SECONDS
        self.assertIsNone(self.service().validate(renewed))

    def test_one_nonce_one_verification_and_logout_during_reauth(self):
        first, second = self.service(), self.service()
        current, _ = self.login(first)
        nonce = second.nonce()
        entered, release = Event(), Event()

        def delayed(*_):
            entered.set()
            self.assertTrue(release.wait(5))
            return claims(self.now, nonce)

        self.verify.side_effect = delayed
        with ThreadPoolExecutor(max_workers=1) as worker:
            result = worker.submit(first.login, CREDENTIAL, nonce, current=current)
            try:
                self.assertTrue(entered.wait(3))
                with self.assertRaises(auth.Denied):
                    second.login(CREDENTIAL, nonce)
                second.logout(current)
            finally:
                release.set()
            with self.assertRaises(auth.Denied):
                result.result()
        self.assertEqual(self.verify.call_count, 2)
        self.assertIsNone(first.validate(current))

    def test_parallel_reauthentication_cannot_rotate_same_session_twice(self):
        first, second = self.service(), self.service()
        current, _ = self.login(first)
        barrier = Barrier(2)
        attempts = [first.nonce(), second.nonce()]

        def wait(nonce, client):
            barrier.wait(5)
            return claims(self.now, nonce)

        def rotate(service, nonce):
            try:
                return service.login(nonce, nonce, current=current)[0]
            except auth.Denied:
                return None

        self.verify.side_effect = wait
        with ThreadPoolExecutor(max_workers=2) as workers:
            tokens = list(workers.map(rotate, (first, second), attempts))
        self.assertEqual(tokens.count(None), 1)
        self.assertIsNone(first.validate(current))
        self.assertTrue(second.validate(next(t for t in tokens if t)))

    def test_logout_all_blocks_same_second_inflight_and_pending_only_for_one_user(self):
        first, second = self.service(), self.service()
        token, _ = self.login(first)
        sibling, _ = self.login(second)
        viewer, other = self.login(first, viewer=True)
        delayed, pending, pending_viewer = first.nonce(), second.nonce(), first.nonce()

        def revoke(*_):
            second.logout(token, all_sessions=True)
            return claims(self.now, delayed)

        self.verify.side_effect = revoke
        with self.assertRaises(auth.Denied):
            first.login(CREDENTIAL, delayed)
        self.verify.side_effect = None
        self.verify.return_value = claims(self.now, pending)
        with self.assertRaises(auth.Denied):
            second.login(CREDENTIAL, pending)
        self.assertIsNone(first.validate(sibling))
        self.assertEqual(first.validate(viewer), other)
        self.verify.return_value = claims(self.now, pending_viewer, email=VIEWER, hd="example.org",
                                          sub="viewer-subject")
        self.assertEqual(first.login(CREDENTIAL, pending_viewer)[1], other)
        new, _ = self.login(second)
        self.assertTrue(first.validate(new))

    def test_nonce_limit_and_same_second_session_eviction_are_shared(self):
        first, second = self.service(), self.service()
        with patch.object(google, "_MAX_CHALLENGES", 2):
            first.nonce()
            second.nonce()
            with self.assertRaises(auth.Unavailable):
                first.nonce()
            self.now += auth.NONCE_SECONDS
            second.nonce()
        owner, _ = self.login(first)
        viewer, _ = self.login(first, viewer=True)
        for _ in range(google._MAX_SESSIONS_PER_ACCOUNT):
            last, _ = self.login(second)
        self.assertIsNone(first.validate(owner))
        self.assertTrue(first.validate(last))
        self.assertTrue(second.validate(viewer))
