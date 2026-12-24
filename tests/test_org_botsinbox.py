"""Offline BotsInbox contract tests. No registration, account, mailbox or SMTP access."""

from hashlib import sha256

from studio import org_botsinbox as bots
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

    def test_read_uses_verified_scope_oldest_first_only_and_never_fetches_attachments(self):
        first, second = incoming("one"), incoming("two", AT+1)
        listed = [second, first, first, incoming("stale", AT-1), incoming("example", test=True),
                  incoming("unrelated", direction="outbound"), incoming("bad", spam=True)]
        self.replies.extend([LIST, {"messages": listed}, first,
                             dict(second, attachments=[{"url": "https://never.example/"}])])
        batch = bots.read(KEY, "box-1", since=AT)
        self.assertEqual({k: batch[k] for k in OWNER}, OWNER)
        self.assertEqual([item["id"] for item in batch["items"]], ["one", "two"])
        self.assertEqual(batch["items"][0]["url"], "https://meet.google.com/abc-defg-hij")
        self.assertEqual(self.query(1), {"limit": ["50"], "since": ["2027-01-15T07:59:59Z"]})
        self.assertEqual(self.calls[1][1].split("?")[0], "/v0/inboxes/box-1/messages")
        self.assertEqual(self.calls[2:], [("GET","/v0/messages/one",None),("GET","/v0/messages/two",None)])

    def test_received_mail_cannot_cross_inboxes_or_swap_bodies(self):
        for detail in (incoming("wrong"), incoming(inbox_id="box-2"), incoming(at=AT+100),
                       incoming(to_addr="another@botsinbox.com")):
            self.replies.extend([LIST, {"messages": [incoming()]}, detail])
            with self.assertRaises(bots.MailError):
                bots.read(KEY, "box-1")
        self.replies.extend([LIST, {"messages": [incoming(inbox_id="wrong")]}])
        with self.assertRaises(bots.MailError):
            bots.read(KEY, "box-1")
        self.replies.extend([LIST, {"messages": []}])
        self.assertEqual(bots.read(KEY, "box-1")["items"], [])

    def test_private_fields_from_list_or_body_and_injection_flags_are_withheld(self):
        for fields in ({"extracted_code": "A2B3"}, {"prompt_injection_suspected": True},
                       {"snippet": "Confirm your email"}, {"subject": "2FA"}):
            for details in (True, False):
                self.replies.extend([LIST, {"messages": [incoming(**({} if details else fields))]}])
                if details:
                    self.replies.append(incoming(**fields))
                item, = bots.read(KEY, "box-1")["items"]
                self.assertTrue(item["redacted"])
                self.assertFalse(item["url"])
                self.assertNotIn("A2B3", str(item))
                self.assertNotIn("other@example.org", str(item))
                self.assertNotIn("Join", str(item))

    def test_screening_change_preserves_the_original_message_source(self):
        row = incoming()
        self.replies.extend([LIST, {"messages": [row]}, row,
                             LIST, {"messages": [dict(row, prompt_injection_suspected=True)]}])
        plain, = bots.read(KEY, "box-1")["items"]
        withheld, = bots.read(KEY, "box-1", since=AT)["items"]
        self.assertFalse(plain["redacted"])
        self.assertTrue(withheld["redacted"])
        self.assertEqual(plain["source"], sha256(row["id"].encode()).hexdigest())
        self.assertEqual(plain["source"], withheld["source"])
        self.assertNotIn(row["id"], str(withheld))
        self.assertEqual(len(self.calls), 5)

    def test_conflicting_summaries_cannot_restore_an_invitation(self):
        calendar = incoming(has_attachments=True, extracted_code="12345678")
        withheld = dict(calendar, prompt_injection_suspected=True)
        for rows in ([calendar, withheld], [withheld, calendar]):
            self.replies.extend([LIST, {"messages": rows}])
            item, = bots.read(KEY, "box-1")["items"]
            self.assertTrue(item["redacted"])
            self.assertFalse(item.get("calendar"))
            self.assertFalse(item["url"])
        self.assertEqual(len(self.calls), 4)

    def test_real_field_shape_and_documented_clean_text(self):
        base = incoming()
        del base["body_text"]
        for body in ({"text_body": "Current thought", "html_body": "<img src='https://blocked.example/'>"},
                     {"body_text": "Current thought\n>Old text", "body_text_clean": "Current thought"}):
            message = dict(base, inbox_id=BOX["id"], to_addr=BOX["address"], **body)
            self.replies.extend([LIST, {"messages": [base]}, message])
            item, = bots.read(KEY, "box-1")["items"]
            self.assertEqual(item["text"], "Current thought")
            self.assertEqual(item["sender"], "other@example.org")
            self.assertFalse(item["redacted"])

    def test_calendar_phone_pin_allows_only_an_owner_only_meet_url(self):
        url = "https://meet.google.com/abc-defg-hij"
        summary = incoming(extracted_code="12345678", has_attachments=True)
        del summary["body_text"]
        text = (f"Join with Google Meet {url}?hs=224\nJoin by phone +1 202 555 0100\n"
                "PIN: 12345678#\nConfidential meeting information.")
        detail = dict(summary, inbox_id=BOX["id"], to_addr=BOX["address"], text_body=text,
                      attachments=[{"content_type": "text/calendar; method=REQUEST", "id": "never-open"}])
        self.replies.extend([LIST, {"messages": [summary]}, detail])
        item, = bots.read(KEY, "box-1")["items"]
        self.assertTrue(item["redacted"])
        self.assertTrue(item["calendar"])
        self.assertEqual(item["source"], sha256(summary["id"].encode()).hexdigest())
        self.assertEqual(item["url"], url)
        self.assertEqual(item["title"], "Google Meet invitation")
        for private in ("12345678", "555", "Confidential", "other@example.org", "never-open", "message-1"):
            self.assertNotIn(private, str(item))
        self.assertEqual(len(self.calls), 3)
        for override in ({"attachments": []}, {"attachments": [{"content_type": "text/plain"}]},
                         {"prompt_injection_suspected": True}, {"subject": "Verify your account"},
                         {"text_body": text.replace("phone", "phone for password reset")},
                         {"extracted_code": "12345679"}, {"text_body": text.replace("phone", "code")},
                         {"text_body": text.replace("12345678", "87654321")},
                         {"text_body": text.replace(url, "https://evil.example/?url=" + url)}):
            with self.subTest(fields=list(override)):
                self.replies.extend([LIST, {"messages": [summary]}, dict(detail, **override)])
                item, = bots.read(KEY, "box-1")["items"]
                self.assertTrue(item["redacted"])
                self.assertFalse(item.get("calendar"))
                self.assertEqual(item["url"], "")

    def test_incomplete_address_list_cannot_trigger_creation(self):
        for response in ({"inboxes": [], "has_more": True}, {"inboxes": [], "error": "failed"}):
            self.replies.append(response)
            with self.assertRaises(bots.MailError):
                self.provision()
        self.assertEqual([call[0] for call in self.calls], ["GET", "GET"])

    def test_nine_digit_dial_pin_with_missing_or_partial_provider_detection(self):
        url = "https://meet.google.com/abc-defg-hij"
        text = f"Join with Google Meet {url}\nJoin by phone: +1 555 0100 PIN: 123 456 789#"
        for code, allowed in ((None, True), ("123456789", True), ("12345678", True),
                              ("23456789", True), ("87654321", False), ("123456", False)):
            summary = incoming(has_attachments=1, extracted_code=code)
            del summary["body_text"]
            self.replies.extend([LIST, {"messages": [summary]}])
            if code != "123456":
                self.replies.append(dict(summary, text_body=text, attachments=[{"content_type": "text/calendar"}]))
            with self.subTest(detected=code):
                item, = bots.read(KEY, "box-1")["items"]
                self.assertTrue(item["redacted"])
                self.assertEqual(item.get("calendar", False), allowed)
                self.assertEqual(item["url"], url if allowed else "")
                self.assertNotIn("123 456", str(item))
                self.assertNotIn("555", str(item))

    def test_saturated_newest_first_listing_never_returns_a_false_watermark(self):
        for batch in ({"messages": [incoming(str(i), AT+i) for i in range(50)]},
                      {"messages": [incoming()], "has_more": True}):
            self.replies.extend([LIST, batch])
            with self.assertRaisesRegex(bots.MailError, "incomplete"):
                bots.read(KEY, "box-1", since=AT)
        self.assertEqual(len(self.calls), 4)

    def test_receive_metadata_only_does_not_fetch_message_details(self):
        first = incoming("only-metadata", subject="private subject", body_text="private body")
        self.replies.extend([LIST, {"messages": [first]}])
        result = bots.read(KEY, "box-1", notification_only=True)
        self.assertEqual(len(result["items"]), 1)
        item = result["items"][0]
        self.assertTrue(item["redacted"])
        self.assertNotIn("private subject", str(item))
        self.assertNotIn("private body", str(item))
        self.assertNotIn(first["from_addr"], str(item))
        self.assertEqual(len(self.calls), 2)
        self.assertTrue(self.calls[1][1].split("?")[0].endswith("/messages"))
