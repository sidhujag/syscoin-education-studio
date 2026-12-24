"""Simulated registration, human attachment and verification. No external accounts."""
from contextlib import nullcontext
import json
from unittest import TestCase
from unittest.mock import patch

from studio import client_agentmail as mail, org_signup as signup

# Deliberately synthetic data, never read from a real inbox, service or environment.
KEY, CODE = "am_simulation_only", "001234"
HUMAN = "consenting-human@example.invalid"
NAME = "studio-digital-rpc"
ADDRESS = NAME + "@agentmail.to"
ORG = {"organization_id": "fixture-organization", "inbox_limit": 1, "inbox_count": 1}
INBOX = {"inbox_id": ADDRESS, "email": ADDRESS}
CREATED = {"organization_id": ORG["organization_id"], "inbox_id": ADDRESS, "api_key": KEY}
SAVED = {"organization_id": ORG["organization_id"], "inbox_id": ADDRESS,
         "address": ADDRESS, "status": "receive_only"}
PENDING = dict(SAVED, status="pending")


class Fixture(TestCase):
    def setUp(self):
        self.events, self.faults, self.responses = [], [], []
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("Offline only")))
        self.enterContext(patch.object(mail, "HTTPSConnection", self.connection))

    def tearDown(self):
        self.assertEqual(self.faults, [])
        self.assertEqual(len(self.responses), 0)

    def connection(self, host, timeout):
        if host != "api.agentmail.to" or not 0 < timeout <= 15:
            self.faults.append("wrong host or timeout")
        return self

    def connect(self):
        pass

    def close(self):
        pass

    def set_debuglevel(self, level):
        if level != 0:
            self.faults.append("request logging enabled")

    def request(self, method, path, *, body, headers):
        operations = {
            "/v0/agent/sign-up": ("POST", {"username": NAME, "source": "syscoin-education-studio"}),
            "/v0/agent/human": ("POST", {"human_email": HUMAN}),
            "/v0/agent/verify": ("POST", {"otp_code": CODE}),
            "/v0/organizations": ("GET", None),
            "/v0/inboxes/" + NAME + "%40agentmail.to": ("GET", None),
        }
        if operations.get(path) != (method, json.loads(body) if body else None):
            self.faults.append("unexpected method, path or payload")
        if headers.get("Authorization") != (None if path == "/v0/agent/sign-up" else "Bearer "+KEY):
            self.faults.append("wrong authentication")
        if method == "POST" and self.events[-1:] != ["reserve"]:
            self.faults.append("write without a fresh reservation")
        self.events.append(method)
        if not self.responses:
            self.faults.append("additional request")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        self.status, self.data = response if isinstance(response, tuple) else (200, response)

    def getresponse(self):
        return nullcontext(self)

    def read(self, maximum):
        return (self.data if isinstance(self.data, bytes) else json.dumps(self.data).encode())[:maximum]

    def approve(self):
        self.events.append("reserve")
        return True

    def store(self, private, receipt):
        if private != KEY or receipt != SAVED:
            self.faults.append("incorrect vault handoff")
        self.events.append("vault")
        return True

    def check_private(self, value):
        for token in (KEY, CODE, HUMAN):
            self.assertNotIn(token, repr(value))
        if isinstance(value, Exception):
            self.assertIsNone(value.__context__)
            self.assertIsNone(value.__cause__)

    def create(self, **changes):
        return signup.sign_up(NAME, **dict(dict(before_send=self.approve, store_key=self.store), **changes))

    def attach(self, **changes):
        return signup.attach_human(KEY, HUMAN, **dict(dict(expected=SAVED, before_send=self.approve), **changes))

    def human(self, **changes):
        return signup.verify(KEY, CODE, **dict(dict(expected=PENDING, before_send=self.approve), **changes))

    def test_full_flow_with_separate_human_direction_and_private_vault(self):
        self.responses.extend([CREATED, ORG, INBOX])
        stored = self.create()
        self.assertEqual(self.events, ["reserve", "POST", "vault", "GET", "GET"])
        self.assertEqual(stored, SAVED)
        self.responses.extend([ORG, INBOX, {"human_email": HUMAN, "instructions": KEY + CODE}])
        pending = self.attach(expected=stored)
        self.assertEqual(pending, PENDING)
        self.responses.extend([ORG, INBOX, {"verified": True, "api_key": KEY, "other": CODE}])
        verified = self.human(expected=pending)
        self.assertEqual(verified, dict(PENDING, status="verified"))
        self.assertEqual(self.events[5:], ["GET", "GET", "reserve", "POST"]*2)
        for result in (stored, pending, verified):
            self.check_private(result)
            public = signup.public(result)
            self.assertEqual(set(public), {"status", "receipt"})
            self.assertEqual(public["receipt"], signup.public(stored)["receipt"])
            self.check_private(public)
            self.assertNotIn(ADDRESS, str(public))
            self.assertNotIn(ORG["organization_id"], str(public))

    def test_no_scope_or_confirmation_no_write(self):
        for nope in (False, None, 1, "yes", {}):
            with self.assertRaises(signup.Refused) as error:
                self.create(before_send=lambda: nope)
            self.assertFalse(error.exception.dispatched)
        for username in ("", "a", "owner@example.invalid", "guest\nx", "user--name", "team a", "x"*33):
            with self.assertRaises(signup.Refused):
                signup.sign_up(username, before_send=self.approve, store_key=self.store)
        with self.assertRaises(signup.Refused):
            self.create(store_key=None)
        self.assertEqual(self.events, [])

    def test_lost_receipt_consumes_the_single_durable_reservation(self):
        prior = set()
        def reserve_once():
            if NAME in prior:
                return False
            prior.add(NAME)
            return self.approve()
        self.responses.append(TimeoutError(KEY+CODE))
        with self.assertRaises(signup.Unknown) as lost:
            self.create(before_send=reserve_once)
        self.check_private(lost.exception)
        self.assertTrue(lost.exception.dispatched)
        with self.assertRaises(signup.Refused):
            self.create(before_send=reserve_once)
        self.assertEqual(self.events, ["reserve", "POST"])

    def test_vault_or_post_signup_identity_failure_never_repeats(self):
        def vault_error(*_):
            raise RuntimeError(KEY+CODE)
        for callback in (lambda *_: False, vault_error):
            self.responses.append(CREATED)
            with self.assertRaises(signup.Unknown) as lost:
                self.create(store_key=callback)
            self.check_private(lost.exception)
        self.responses.extend([CREATED, ORG, dict(INBOX, email="wrong@example.invalid")])
        with self.assertRaises(signup.Unknown):
            self.create()
        self.assertEqual(self.events.count("POST"), 3)
        self.assertEqual(self.events[-3:], ["vault", "GET", "GET"])

    def test_no_unknown_recipient_change_or_automatic_verification(self):
        for address in (ADDRESS, "other@agentmail.to", "agent@botsinbox.com", "bad", HUMAN+"\r\n"):
            with self.assertRaises(signup.Refused):
                signup.attach_human(KEY, address, expected=SAVED, before_send=self.approve)
        for code in (None, 123456, "12", "１２３４５６", "123456 ", "1234567"):
            with self.assertRaises(signup.Refused):
                signup.verify(KEY, code, expected=PENDING, before_send=self.approve)
        with self.assertRaises(signup.Refused):
            self.attach(expected=PENDING)
        with self.assertRaises(signup.Refused):
            self.human(expected=SAVED)
        with self.assertRaises(signup.Refused):
            self.human(expected=dict(PENDING, status="verified"))
        self.assertEqual(self.events, [])

    def test_readback_blocks_another_account_unsupported_permissions_and_preverified_state(self):
        for profile in [dict(ORG, organization_id="other"), dict(ORG, suspended_at="date"),
                        dict(ORG, inbox_limit=3), dict(ORG, inbox_count=2), {"organization_id":"missing"},
                        (403, {"reason": KEY}), TimeoutError(CODE)]:
            self.responses.append(profile)
            with self.assertRaises(signup.Refused) as held:
                self.attach()
            self.check_private(held.exception)
        self.responses.extend([ORG, dict(INBOX, status="deactivated")])
        with self.assertRaises(signup.Refused):
            self.human()
        self.assertNotIn("POST", self.events)
        self.assertNotIn("reserve", self.events)

    def test_untrusted_responses_and_ambiguous_post_never_escape(self):
        for data in [(302, {}), (503, {"private":KEY+CODE}), b"not json", b"x"*16385,
                     b'{"api_key":"first","api_key":"second"}', dict(CREATED, organization_id=KEY),
                     dict(CREATED, inbox_id="different@agentmail.to"), dict(CREATED, api_key="bad")]:
            self.responses.append(data)
            with self.assertRaises(signup.Unknown) as lost:
                self.create()
            self.check_private(lost.exception)
        self.assertNotIn("vault", self.events)

    def test_wrong_attached_address_or_ambiguous_verification_is_unconfirmed(self):
        self.responses.extend([ORG, INBOX, {"human_email":"other@example.invalid", "instructions":CODE}])
        with self.assertRaises(signup.Unknown):
            self.attach()
        for value in (None, "true", 1, [True]):
            self.responses.extend([ORG, INBOX, {"verified":value}])
            with self.assertRaises(signup.Unknown):
                self.human()

    def test_explicit_denials_and_human_mistake_are_never_retried(self):
        for response in [(400, {"code":CODE}), (409, {}), (429, {}), {"verified":False}]:
            self.responses.extend([ORG, INBOX, response])
            with self.assertRaises(signup.Refused) as error:
                self.human()
            self.assertTrue(error.exception.dispatched)
            self.check_private(error.exception)
        self.assertEqual(self.events.count("POST"), 4)

    def test_failure_in_private_callback_or_late_revocation_blocks_write(self):
        def cancelled():
            raise RuntimeError(KEY + CODE + HUMAN)
        self.responses.extend([ORG, INBOX])
        with self.assertRaises(signup.Refused) as error:
            self.human(before_send=cancelled)
        self.assertFalse(error.exception.dispatched)
        self.check_private(error.exception)
        self.responses.extend([ORG, INBOX])
        with self.assertRaises(signup.Refused):
            self.attach(before_send=lambda: False)
        self.assertEqual(self.events, ["GET"]*4)

    def test_reservation_is_for_one_named_member_after_both_approvals(self):
        import sqlite3
        # Synthetic caller. The real grants and manager hierarchy belong to Studio.
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE approvals(member TEXT PRIMARY KEY, manager INTEGER, owner INTEGER, used INTEGER)")
        db.execute("INSERT INTO approvals VALUES('rpc',0,0,0)")
        def claim(member="rpc"):
            with db:
                spent = db.execute("""UPDATE approvals SET used=1 WHERE member=?
                    AND manager=1 AND owner=1 AND used=0""", (member,)).rowcount
            return self.approve() if spent else False
        with self.assertRaises(signup.Refused):
            self.create(before_send=claim)
        db.execute("UPDATE approvals SET manager=1")
        with self.assertRaises(signup.Refused):
            self.create(before_send=claim)
        db.execute("UPDATE approvals SET owner=1")
        with self.assertRaises(signup.Refused):
            self.create(before_send=lambda: claim("other-member"))
        self.responses.extend([CREATED, ORG, INBOX])
        self.assertEqual(self.create(before_send=claim), SAVED)
        with self.assertRaises(signup.Refused):
            self.create(before_send=claim)
        self.assertEqual(self.events, ["reserve", "POST", "vault", "GET", "GET"])

    def test_only_public_reference_leaves_the_backend(self):
        for extra in (dict(api_key=KEY), dict(otp_code=CODE), dict(address=HUMAN), dict(organization_id=KEY)):
            with self.assertRaises(signup.Refused) as error:
                signup.public(dict(PENDING, **extra))
            self.check_private(error.exception)
        with self.assertRaises(signup.Refused):
            signup.attach_human(KEY, "robot@sub.agentmail.to", expected=SAVED, before_send=self.approve)
        self.assertFalse(self.events)
