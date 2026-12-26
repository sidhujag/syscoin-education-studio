"""Google sign-in for individual channel participants, using a disposable auth schema."""

from contextlib import contextmanager
from hashlib import sha256
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud_identity as auth
from tests.pg_fixture import pg_pool
from tests.test_cloud_identity import CLIENT, CREDENTIAL, OWNER, VIEWER, claims


ADDRESS = "sam+work@gmail.com"
SUBJECT = "google-person-711"
PERSON = "human-" + "ac" * 16
NEXT = "human-" + "87" * 16


def address_hex(email):
    return sha256(email.lower().encode("ascii")).hexdigest()


class PeopleIdentity(TestCase):
    def setUp(self):
        self.now = 1800000000
        self.pool = self.enterContext(pg_pool(shared=True))
        self.borrowed = 0
        self.grants = {address_hex(ADDRESS): PERSON}
        self.lookup = Mock(side_effect=self.membership)
        self.auth = self.service()
        self.verify = self.enterContext(patch.object(auth, "_verify"))

    @contextmanager
    def connection(self):
        self.borrowed += 1
        try:
            with self.pool.connection() as db:
                yield db
        finally:
            self.borrowed -= 1

    def membership(self, digest):
        self.assertEqual(self.borrowed, 0)
        return self.grants.get(digest)

    def service(self, owner=OWNER, viewers=(VIEWER,), client=CLIENT):
        service = auth.Identity(client, owner, viewers, pool=self, clock=lambda: self.now)
        service.participant = self.lookup
        return service

    def login(self, service=None, *, current=None, **changes):
        service = service or self.auth
        nonce = service.nonce()
        fields = dict(email=ADDRESS.upper(), sub=SUBJECT)
        fields.update(changes)
        self.verify.return_value = claims(self.now, nonce, **fields)
        return service.login(CREDENTIAL, nonce, current=current)

    def test_only_the_public_id_survives_login_and_cold_reopen(self):
        cookie, user = self.login(role="owner", admin=True)
        self.assertEqual((user.email, user.role), (PERSON, "participant"))
        other = self.service()
        self.assertEqual(other.validate(cookie, fresh=True), user)
        self.assertEqual({c.args for c in self.lookup.call_args_list}, {(address_hex(ADDRESS),)})
        with self.pool.connection() as db:
            for table in ("studio_auth_accounts", "studio_auth_sessions"):
                rows = db.execute(f"SELECT * FROM {table}").fetchall()
                self.assertTrue(rows)
                for value in (ADDRESS, SUBJECT, PERSON, CREDENTIAL, cookie):
                    self.assertNotIn(value, repr(rows))
                    self.assertNotIn(value.encode().hex(), repr(rows))

    def test_google_checks_still_apply_to_workspace_invitations(self):
        self.grants = {address_hex("sam@example.org"): PERSON}
        for change in ({"hd": ""}, {"hd": "!"}, {"email_verified": 1},
                       {"iss": "example.org"}, {"azp": "other"}, {"aud": "other"},
                       {"email": "other@example.org"}, {"email": "sam+alias@example.org"}):
            fields = dict(email="sam@example.org", hd="example.org")
            fields.update(change)
            with self.subTest(change=change), self.assertRaises(auth.Denied):
                self.login(**fields)
        user = self.login(email="sam@example.org", hd="example.org")[1]
        self.assertEqual((user.email, user.role), (PERSON, "participant"))

    def test_missing_or_invalid_membership_cannot_create_an_account(self):
        for grant in (None, "owner", VIEWER, True, PERSON.upper(), PERSON[:-1], PERSON + " "):
            self.grants[address_hex(ADDRESS)] = grant
            with self.subTest(grant=grant), self.assertRaises(auth.Denied):
                self.login()
        self.auth.participant = None
        with self.assertRaises(auth.Denied):
            self.login()
        with self.pool.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM studio_auth_accounts").fetchone(), (0,))

    def test_reinvite_requires_fresh_google_login_even_in_the_same_second(self):
        old, _ = self.login()
        self.grants.clear()
        self.assertIsNone(self.auth.validate(old))
        self.grants[address_hex(ADDRESS)] = NEXT
        self.assertIsNone(self.service().validate(old))
        new, person = self.login(current=old)
        self.assertEqual(person.email, NEXT)
        self.auth.logout(old, all_sessions=True)
        self.assertIsNone(self.auth.validate(old))
        self.assertEqual(self.auth.validate(new), person)

    def test_google_binding_survives_leave_and_reinvite_in_both_directions(self):
        cookie, _ = self.login()
        self.auth.logout(cookie)
        self.grants = {address_hex(ADDRESS): NEXT, address_hex("other@gmail.com"): PERSON}
        with self.assertRaises(auth.Denied):
            self.login(sub="replacement")
        with self.assertRaises(auth.Denied):
            self.login(email="other@gmail.com")
        self.assertEqual(self.login()[1].email, NEXT)

    def test_static_configuration_is_authoritative_and_cookies_cannot_change_roles(self):
        participant, _ = self.login()
        for service, role in ((self.service(owner=ADDRESS), "owner"),
                              (self.service(viewers=[ADDRESS]), "viewer")):
            self.lookup.reset_mock()
            self.assertIsNone(service.validate(participant))
            cookie, user = self.login(service)
            self.assertEqual((user.email, user.role), (ADDRESS, role))
            self.assertEqual(service.validate(cookie), user)
            self.lookup.assert_not_called()
            self.assertIsNone(self.auth.validate(cookie))
        self.assertIsNone(self.service(client="another.apps.googleusercontent.com").validate(participant))
        self.assertIsNone(self.service(viewers=[]).validate(participant))

    def test_lookup_error_is_closed_and_does_not_affect_configured_roles(self):
        cookie, _ = self.login()
        self.lookup.side_effect = OSError(ADDRESS)
        for attempt in (self.login, lambda: self.auth.validate(cookie)):
            with self.assertRaises(auth.Unavailable) as caught:
                attempt()
            self.assertNotIn(ADDRESS, str(caught.exception))
        self.assertEqual(self.login(email=OWNER, sub="owner-subject")[1].role, "owner")
        self.auth.participant = None
        self.assertIsNone(self.auth.validate(cookie))

    def test_lost_membership_before_return_rejects_and_discards_new_cookie(self):
        self.lookup.side_effect = [PERSON, NEXT]
        with self.assertRaises(auth.Denied):
            self.login()
        with self.pool.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM studio_auth_sessions").fetchone(), (0,))

    def test_membership_change_during_rotation_rejects_new_generation(self):
        old, _ = self.login()

        def change(*args):
            self.grants[address_hex(ADDRESS)] = NEXT
            return self.verify.return_value

        self.verify.side_effect = change
        with self.assertRaises(auth.Denied):
            self.login(current=old)
        self.assertIsNone(self.auth.validate(old))

    def test_logout_while_resolving_membership_is_immediate(self):
        cookie, _ = self.login()
        other = self.service()

        def revoke(digest):
            other.logout(cookie)
            return self.membership(digest)

        self.auth.participant = revoke
        self.assertIsNone(self.auth.validate(cookie))

    def test_freshness_and_expiry_apply_after_lookup(self):
        cookie, user = self.login()

        def delay(digest):
            self.now += 1
            return self.membership(digest)

        self.auth.participant = delay
        self.now = user.fresh_until - 1
        self.assertIsNone(self.auth.validate(cookie, fresh=True))
        self.assertEqual(self.auth.validate(cookie), user)
        self.now = user.expires_at - 1
        self.assertIsNone(self.auth.validate(cookie))
