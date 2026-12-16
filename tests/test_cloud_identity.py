"""Offline identity tests with disposable sessions and local signing keys."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
import traceback
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import cloud_identity as auth

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from google.auth import crypt, jwt
    import requests
except ImportError:
    requests = None


CLIENT = "123-test.apps.googleusercontent.com"
OWNER = "owner@gmail.com"
VIEWER = "reader@example.org"
SUB = "100000000000000000001"
CREDENTIAL = "fixture-private-google-assertion"


def claims(now, nonce, **extra):
    return dict({"aud": CLIENT, "azp": CLIENT, "iss": "https://accounts.google.com",
                 "sub": SUB, "email": OWNER, "email_verified": True,
                 "iat": now, "exp": now + 3600, "nonce": nonce}, **extra)


class IdentityTests(TestCase):
    def setUp(self):
        self.now = 1800000000
        self.auth = auth.Identity(CLIENT, OWNER.upper(), [VIEWER], clock=lambda: self.now)
        self.verify = self.enterContext(patch.object(auth, "_verify"))

    def login(self, *, service=None, current=None, viewer=False, **extra):
        service = service or self.auth
        nonce = service.nonce()
        if viewer:
            extra.update(email=VIEWER.upper(), hd="example.org", sub="viewer-identity")
        self.verify.return_value = claims(self.now, nonce, **extra)
        return service.login(CREDENTIAL, nonce, current=current)

    def test_single_audience_and_exact_address_roles_required(self):
        for client, owner, viewers in [
            ("", OWNER, []), (CLIENT + "," + CLIENT, OWNER, []), (CLIENT, "*@gmail.com", []),
            (CLIENT, OWNER, VIEWER), (CLIENT, OWNER, [OWNER.upper()]), (CLIENT, OWNER, [None]),
            (CLIENT, OWNER + "\n", []), (CLIENT, "", []),
        ]:
            with self.subTest(client=client, owner=owner), self.assertRaises(ValueError):
                auth.Identity(client, owner, viewers)

    def test_session_and_role_come_from_server_only(self):
        owner_token, owner = self.login(role="viewer")
        view_token, reader = self.login(viewer=True, role="owner", admin=True)
        self.assertEqual((owner.email, owner.role), (OWNER, "owner"))
        self.assertEqual((reader.email, reader.role), (VIEWER, "viewer"))
        self.assertEqual(self.auth.validate(view_token), reader)
        self.assertEqual(self.auth.validate(owner_token, fresh=True), owner)
        self.assertNotEqual(owner_token, view_token)
        self.assertNotIn(owner_token, repr(self.auth.__dict__))
        self.assertNotIn(CREDENTIAL, repr(self.auth.__dict__))
        for invalid in (None, "", owner_token + "x", [], CREDENTIAL, OWNER, self.auth.nonce()):
            self.assertIsNone(self.auth.validate(invalid))
            self.auth.logout(invalid, all_sessions=True)
        self.assertEqual(self.auth.validate(owner_token), owner)

    def test_only_the_exact_allowed_verified_google_account(self):
        for extra in ({"email_verified": False}, {"email_verified": 1}, {"email_verified": "true"},
                      {"email": "own.er@gmail.com"}, {"email": "owner+me@gmail.com"},
                      {"email": "guest@gmail.com"}, {"email": VIEWER}, {"email": VIEWER, "hd": ""},
                      {"sub": ""}, {"sub": None}, {"iss": "https://example.org"},
                      {"aud": [CLIENT]}, {"azp": "other"}, {"exp": self.now},
                      {"iat": self.now + 1}, {"iat": self.now - auth.FRESH_SECONDS},
                      {"iat": True}, {"exp": str(self.now + 30)}):
            with self.subTest(fields=extra), self.assertRaises(auth.Denied):
                self.login(**extra)
        self.assertFalse(self.auth._sessions)

    def test_nonce_is_required_once_even_on_verifier_failure_or_mismatch(self):
        cookie, other = self.auth.nonce(), self.auth.nonce()
        self.verify.return_value = claims(self.now, other)
        with self.assertRaises(auth.Denied):
            self.auth.login(CREDENTIAL, cookie)
        self.verify.return_value = claims(self.now, cookie)
        for missing in (cookie, [], None, other[:-1]):
            with self.assertRaises(auth.Denied):
                self.auth.login(CREDENTIAL, missing)
        self.verify.assert_called_once_with(CREDENTIAL, CLIENT)
        self.verify.side_effect = auth.Unavailable()
        with self.assertRaises(auth.Unavailable):
            self.auth.login(CREDENTIAL, other)
        with self.assertRaises(auth.Denied):
            self.auth.login(CREDENTIAL, other)
        self.assertEqual(self.verify.call_count, 2)

    def test_deadline_at_start_and_after_verification(self):
        nonce = self.auth.nonce()
        self.now += auth.NONCE_SECONDS
        with self.assertRaises(auth.Denied):
            self.auth.login(CREDENTIAL, nonce)
        self.verify.assert_not_called()
        nonce = self.auth.nonce()

        def slow(*_):
            self.now += auth.NONCE_SECONDS
            return claims(self.now, nonce)

        self.verify.side_effect = slow
        with self.assertRaises(auth.Denied):
            self.auth.login(CREDENTIAL, nonce)
        self.assertFalse(self.auth._sessions)

    def test_expiry_and_freshness_do_not_slide_with_reads(self):
        start = self.now
        token, user = self.login(iat=start-60)
        self.assertEqual(user.fresh_until, start + auth.FRESH_SECONDS - 60)
        self.now = user.fresh_until - 1
        self.assertEqual(self.auth.validate(token, fresh=True), user)
        self.now += 1
        self.assertIsNone(self.auth.validate(token, fresh=True))
        self.assertEqual(self.auth.validate(token), user)
        self.now = start + auth.SESSION_SECONDS
        self.assertIsNone(self.auth.validate(token))
        _, shortened = self.login(exp=self.now+45)
        self.assertEqual(shortened.fresh_until, self.now+45)

    def test_reauthentication_rotates_only_the_same_account_and_session(self):
        first, owner = self.login()
        sibling, _ = self.login()
        self.now += auth.FRESH_SECONDS
        with self.assertRaises(auth.Denied):
            self.login(current=first, viewer=True)
        self.assertEqual(self.auth.validate(first), owner)
        new, fresh = self.login(current=first)
        self.assertNotEqual(first, new)
        self.assertIsNone(self.auth.validate(first))
        self.assertEqual(self.auth.validate(new, fresh=True), fresh)
        self.assertIsNone(self.auth.validate(sibling, fresh=True))
        self.auth.logout(new)
        self.auth.logout(new)
        self.assertIsNone(self.auth.validate(new))
        self.assertEqual(self.auth.validate(sibling), owner)

    def test_logout_all_is_scoped_and_includes_outstanding_challenges(self):
        a, _ = self.login()
        b, _ = self.login()
        c, other = self.login(viewer=True)
        outstanding = self.auth.nonce()
        self.auth.logout(a, all_sessions=True)
        self.assertIsNone(self.auth.validate(a))
        self.assertIsNone(self.auth.validate(b))
        self.assertEqual(self.auth.validate(c), other)
        self.verify.return_value = claims(self.now, outstanding)
        with self.assertRaises(auth.Denied):
            self.auth.login(CREDENTIAL, outstanding)
        new, _ = self.login()
        self.assertTrue(self.auth.validate(new))

    def test_nonce_race_and_logout_during_reauthentication(self):
        current, _ = self.login()
        nonce = self.auth.nonce()
        entered, release = Event(), Event()

        def slow(*args):
            entered.set()
            self.assertTrue(release.wait(3))
            return claims(self.now, nonce)

        self.verify.side_effect = slow
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(self.auth.login, CREDENTIAL, nonce, current=current)
            try:
                self.assertTrue(entered.wait(2))
                with self.assertRaises(auth.Denied):
                    self.auth.login(CREDENTIAL, nonce)
                self.auth.logout(current)
            finally:
                release.set()
            with self.assertRaises(auth.Denied):
                result.result()
        self.assertEqual(self.verify.call_count, 2)
        self.assertFalse(self.auth._sessions)

    def test_bounded_challenges_and_per_account_session_eviction(self):
        with patch.object(auth, "_MAX_CHALLENGES", 2):
            self.auth.nonce()
            self.auth.nonce()
            with self.assertRaises(auth.Unavailable):
                self.auth.nonce()
            self.now += auth.NONCE_SECONDS
            self.auth.nonce()
        first, _ = self.login()
        viewer, _ = self.login(viewer=True)
        for _ in range(auth._MAX_SESSIONS_PER_ACCOUNT):
            last, _ = self.login()
        self.assertIsNone(self.auth.validate(first))
        self.assertTrue(self.auth.validate(last))
        self.assertTrue(self.auth.validate(viewer))

    def test_only_subject_bindings_survive_restart(self):
        directory = self.enterContext(TemporaryDirectory())
        path = Path(directory) / "identity.sqlite3"

        def open_service():
            return auth.Identity(CLIENT, OWNER, [VIEWER], bindings_path=path, clock=lambda: self.now)

        original = open_service()
        token, _ = self.login(service=original)
        nonce = original.nonce()
        for secret in (OWNER, SUB, token, CREDENTIAL, nonce):
            self.assertNotIn(secret.encode(), path.read_bytes())
        restarted = open_service()
        self.assertIsNone(restarted.validate(token))
        with self.assertRaises(auth.Denied):
            restarted.login(CREDENTIAL, nonce)
        with self.assertRaises(auth.Denied):
            self.login(service=restarted, sub="different-owner")
        with self.assertRaises(auth.Denied):
            self.login(service=restarted, email=VIEWER, hd="example.org")
        new, _ = self.login(service=restarted)
        self.assertTrue(restarted.validate(new))

    def test_binding_storage_failure_is_not_a_temporary_grant(self):
        directory = self.enterContext(TemporaryDirectory())
        broken = auth.Identity(CLIENT, OWNER, [], bindings_path=directory, clock=lambda: self.now)
        with self.assertRaises(auth.Unavailable):
            self.login(service=broken)
        self.assertFalse(broken._sessions)


@skipUnless(requests, "Hosted Google dependencies are optional in desktop Studio")
class GoogleVerificationTests(TestCase):
    """Exercise the official verifier, replacing only HTTP with a local fixture."""

    @classmethod
    def setUpClass(cls):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.signer = crypt.RSASigner(key, key_id="test-key")
        cls.public = key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()

    def setUp(self):
        self.now = int(time.time())
        self.auth = auth.Identity(CLIENT, OWNER, [])
        self.request = self.enterContext(patch.object(requests.Session, "request", autospec=True))
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps({"test-key": self.public}).encode()
        self.request.return_value = response

    def test_google_auth_verifies_a_locally_signed_assertion_and_consumes_it_once(self):
        nonce = self.auth.nonce()
        assertion = jwt.encode(self.signer, claims(self.now, nonce)).decode()
        token, user = self.auth.login(assertion, nonce)
        self.assertEqual(user.role, "owner")
        self.assertTrue(self.auth.validate(token, fresh=True))
        with self.assertRaises(auth.Denied):
            self.auth.login(assertion, nonce)
        self.request.assert_called_once()
        args, kwargs = self.request.call_args
        self.assertFalse(args[0].trust_env)
        self.assertEqual(args[1:], ("GET", "https://www.googleapis.com/oauth2/v1/certs"))
        self.assertFalse(kwargs["allow_redirects"])
        self.assertEqual(kwargs["timeout"], 5)
        self.assertNotIn(assertion, repr(self.request.call_args))

    def test_verifier_rejects_wrong_audience_issuer_and_signing_key(self):
        other = crypt.RSASigner(rsa.generate_private_key(public_exponent=65537, key_size=2048),
                                key_id="test-key")
        for signer, fields in ((self.signer, {"aud": "different"}), (self.signer, {"iss": "other"}),
                               (other, {})):
            nonce = self.auth.nonce()
            assertion = jwt.encode(signer, claims(self.now, nonce, **fields)).decode()
            with self.assertRaises(auth.Denied):
                self.auth.login(assertion, nonce)
        self.assertFalse(self.auth._sessions)

    def test_no_credentials_in_errors_and_no_session_on_network_failure(self):
        for failure, expected in ((None, auth.Denied), (requests.Timeout(CREDENTIAL), auth.Unavailable)):
            self.request.side_effect = failure
            with self.assertRaises(expected) as caught:
                self.auth.login(CREDENTIAL, self.auth.nonce())
            self.assertNotIn(CREDENTIAL, "".join(traceback.format_exception(caught.exception)))
        self.assertFalse(self.auth._sessions)
