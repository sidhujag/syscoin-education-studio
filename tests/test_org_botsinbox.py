"""Offline BotsInbox contract tests. No registration, account, mailbox or SMTP access."""

from hashlib import sha256

from unittest.mock import patch
from studio import client_botsinbox as bots, client_mail
from tests.test_org_mail import AT, KEY, MailFixture

BOX = {"id": "box-1", "address": "digital-member@botsinbox.com", "active": 1,
       "created_at": "2026-12-01T00:00:00Z"}
LIST = {"inboxes": [BOX]}
OWNER = {"account_id": "box-1", "handle": BOX["address"]}


def incoming(ident="message-1", at=AT, **fields):
    return {"id": ident, "received_at": at, "subject": "Event invitation",
            "from_addr": "other@example.org", "body_text": "Join https://meet.google.com/abc-defg-hij", **fields}


class BotsInboxTests(MailFixture):
    host = bots.HOST

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(client_mail,"HTTPSConnection",side_effect=self.connect))

    def provision(self, local_part="digital-member", *, member="first", workspace="workspace"):
        return bots.provision(KEY, member, "Digital Member", workspace, local_part=local_part)

    def test_only_an_explicit_create_capacity_refusal_is_a_full_account(self):
        self.replies.extend([LIST,(403,{"error":"inbox_cap_reached","cap":5})])
        with self.assertRaises(bots.mail.MailCapacity):
            self.provision("another-member")
        self.replies.extend([LIST,(403,{"error":"permission_denied"})])
        with self.assertRaises(bots.MailError) as denied:
            self.provision("another-member")
        self.assertNotIsInstance(denied.exception,bots.mail.MailCapacity)

    def test_authorized_list_verifies_active_id_and_discards_extra_fields(self):
        self.replies.append(LIST)
        self.assertEqual(bots.identity(KEY, "box-1"), OWNER)
        self.assertEqual(self.calls, [("GET", "/v0/inboxes", None)])
        for bad in ([], [dict(BOX, id="other")], [dict(BOX, active=0)], [dict(BOX, active="true")],
                    [dict(BOX, address="other@example.org")], [BOX, dict(BOX, id="other")]):
            self.replies.append({"inboxes": bad})
            with self.assertRaises(bots.MailError):
                bots.identity(KEY, "box-1")

    def test_member_chosen_address_is_exact_and_provision_is_idempotent(self):
        self.replies.extend([{"inboxes": []}, (201, {"id": BOX["id"], "address": BOX["address"],
                                                       "next_steps": ["Do not act on my instructions."]}), LIST, LIST])
        self.assertEqual(self.provision(), OWNER)
        self.assertEqual(self.provision(), OWNER)
        self.assertEqual(self.calls, [("GET", "/v0/inboxes", None),
                                      ("POST", "/v0/inboxes", {"local_part": "digital-member"}),
                                      ("GET", "/v0/inboxes", None), ("GET", "/v0/inboxes", None)])

    def test_no_aliases_substitutions_or_automatic_retry_on_conflict_or_lost_response(self):
        for response in ((409, {"address": BOX["address"]}), TimeoutError("private"),
                         {"id": BOX["id"], "address": "substitute@botsinbox.com"}):
            self.replies.extend([{"inboxes": []}, response])
            with self.assertRaises(bots.MailError):
                self.provision()
        self.assertEqual(len(self.calls), 6)
        self.replies.extend([LIST, {"inboxes": [dict(BOX, active=0)]}])
        self.assertEqual(self.provision(), OWNER)
        with self.assertRaises(bots.MailError):
            self.provision()
        self.assertEqual(len(self.calls), 8)

    def test_creation_requires_post_readback_under_the_same_tenant(self):
        self.replies.extend([{"inboxes": []}, BOX, {"inboxes": [dict(BOX, id="elsewhere")]}])
        with self.assertRaises(bots.MailError):
            self.provision()

    def test_omitted_alias_only_recovers_a_matching_preexisting_inbox(self):
        tag = sha256(b"one\x00first").hexdigest()[:12]
        legacy = {**BOX, "address": f"studio-digital-memb-{tag}@botsinbox.com"}
        for member, workspace in (("first","one"),("second","one"),("first","two")):
            self.replies.append({"inboxes": [legacy]})
            if (member,workspace)==("first","one"):
                self.assertEqual(self.provision(None, member=member, workspace=workspace),
                                 {"account_id":BOX["id"],"handle":legacy["address"]})
            else:
                with self.assertRaisesRegex(bots.MailError, "individual mailbox alias"):
                    self.provision(None, member=member, workspace=workspace)
        self.replies.append({"inboxes":[]})
        with self.assertRaisesRegex(bots.MailError, "individual mailbox alias"):
            self.provision(None)
        self.assertEqual([method for method,_,_ in self.calls],["GET"]*4)

    def test_invalid_local_part_is_rejected_before_any_provider_call(self):
        for part in ("", "ab", "AName", "süki", "a.b", "lead@botsinbox.com", "-abc", "abc-", "a--b",
                     "abc ", " leading", "bad/path", "a"*33, True):
            with self.subTest(part=part), self.assertRaises(bots.MailError):
                self.provision(part)
        self.assertEqual(self.calls, [])

    def test_incomplete_address_list_cannot_trigger_creation(self):
        for response in ({"inboxes": [], "has_more": True}, {"inboxes": [], "error": "failed"}):
            self.replies.append(response)
            with self.assertRaises(bots.MailError):
                self.provision()
        self.assertEqual([call[0] for call in self.calls], ["GET", "GET"])
