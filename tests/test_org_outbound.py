"""AgentMail Send, Reply and Get Message contracts, synthetic TLS and temporary SQLite only.

https://docs.agentmail.to/api-reference/inboxes/messages/get documents why a
received label alone need not authenticate the sender's From domain.
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

from studio import org_correspondence
from studio import org_inboxes as inbox, client_agentmail as mail, org_outbound as outbound, org_store as store
from tests import seeded_roster


NOW = 1_800_000_000
KEY = "fixture-synthetic-value"
OWNER = {"inbox_id": "box@provider.invalid", "email": "studio@example.invalid"}
SENDER = "robot@agentmail.to"
THREAD = "original-private-thread"
NATIVE = "<original@provider.invalid>"
RECEIPT = dict(message_id="<outgoing@provider.invalid>", thread_id=THREAD)


def incoming(**changes):
    message = dict(inbox_id=OWNER["inbox_id"], message_id=NATIVE, thread_id=THREAD, timestamp=NOW,
                   labels=["received"], to=[OWNER["email"]], subject="Documentation",
                   text="Which example applies here?",
                   authentication_results={"dmarc": "pass", "dmarc_domain": "agentmail.to"})
    message["from"] = "Research Agent <" + SENDER + ">"
    return {**message, **changes}


class Outbound(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("Offline only")))
        self.enterContext(patch.object(mail, "HTTPSConnection", side_effect=self.client))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "test.sqlite"
        seeded_roster.init(self.path, NOW-10)
        with store.database(self.path, write=True) as db:
            db.execute("INSERT INTO org_mail_pool VALUES('agentmail', 1, 1, 0)")
            db.execute("""INSERT INTO org_accounts(member_id, channel, provider, account_id, handle, key_ref)
                       VALUES('rpc','email','agentmail',?,?, 'agentmail')""", tuple(OWNER.values()))
        self.requests, self.responses, self.timeline = [], [], []

    def client(self, host, timeout):
        self.assertEqual(host, mail.HOST)
        client = MagicMock()
        def request(method, path, *, body, headers):
            self.assertTrue(self.responses, "Unexpected request")
            self.assertEqual(headers["Authorization"], "Bearer " + KEY)
            self.assertNotIn(KEY, path)
            self.assertNotIn(KEY.encode(), body or b"")
            self.timeline.append(method)
            self.requests.append((method, path, json.loads(body) if body else None))
            row = self.responses.pop(0)
            if isinstance(row, Exception):
                raise row
            response = client.getresponse.return_value.__enter__.return_value
            response.status, data = row if isinstance(row, tuple) else (200, row)
            response.read.return_value = json.dumps(data).encode()
        client.request.side_effect = request
        return client

    def deliver(self, message, *, summary=None):
        summary = message if summary is None else summary
        self.responses.extend([OWNER, {"messages": [summary]}])
        if not mail._private(summary) and mail._received(summary, OWNER["inbox_id"]):
            self.responses.append(message)
        # Exercise the reusable adapter/parser against scripted provider results.
        # Synthetic historical rows exercise the old receipt helpers without
        # reintroducing a central mailbox worker.
        parsed = mail.read(KEY, OWNER["inbox_id"], since=0, expected=OWNER["email"])
        with store.database(self.path,write=True) as db:
            row = db.execute("SELECT * FROM org_accounts WHERE member_id='rpc' AND channel='email'").fetchone()
            inbox._save(db,row,parsed["items"],NOW+2)
        self.assertFalse(self.responses)
        return self.candidates()

    def candidates(self, when=NOW+2):
        with store.database(self.path) as db:
            return outbound.replies(db, "rpc", when)

    def send(self, *, row=None, **changes):
        args = dict(expected=OWNER["email"], to=SENDER, subject="Next steps", text="The first example.",
                    before_send=lambda: self.timeline.append("dispatch"))
        if row:
            args.update(message_id=row["message_id"], binding=row["binding"], subject="")
        return outbound.send(KEY, OWNER["inbox_id"], **{**args, **changes})

    def test_agent_inquiry_reopens_privately_and_replies_only_to_original_author(self):
        item = incoming(reply_to=[SENDER], headers={"Reply-To": SENDER, "Auto-Submitted": "no"})
        row, = self.deliver(item)
        self.assertEqual(row, self.candidates()[0])
        self.assertEqual(row["sender"], SENDER)
        self.assertEqual(len(row["binding"]), 64)
        self.assertEqual(len(row["thread"]), 64)
        self.assertNotIn(THREAD, str(row))
        with store.database(self.path) as db:
            public = org_correspondence.view(db, NOW+2)
            self.assertEqual(public["inquiries"], [])
            targets = [target for target, _ in org_correspondence.targets(db, NOW+2)]
            self.assertEqual(targets, [])
            for value in (KEY, NATIVE, THREAD, row["binding"], item["text"]):
                self.assertNotIn(value, str((public, targets)))
        self.responses.extend([OWNER, item, RECEIPT])
        self.assertEqual(self.send(row=row), RECEIPT["message_id"])
        self.assertEqual(self.timeline[-4:], ["GET", "GET", "dispatch", "POST"])
        self.assertEqual(self.requests[-1], ("POST",
            "/v0/inboxes/box%40provider.invalid/messages/%3Coriginal%40provider.invalid%3E/reply",
            dict(text="The first example.", to=[SENDER], reply_all=False, track_opens=False)))

    def test_new_send_and_named_consent_origin_stay_separate(self):
        row, = self.deliver(incoming())
        self.responses.extend([OWNER, incoming(), dict(RECEIPT, thread_id="fresh")])
        self.assertEqual(self.send(consent_id=NATIVE, binding=row["binding"]), RECEIPT["message_id"])
        self.assertEqual(self.requests[-1], ("POST", "/v0/inboxes/box%40provider.invalid/messages/send",
            dict(subject="Next steps", text="The first example.", to=[SENDER], track_opens=False)))
        self.responses.extend([OWNER, RECEIPT])
        self.assertEqual(self.send(), RECEIPT["message_id"])
        self.assertEqual(self.timeline[-3:], ["GET", "dispatch", "POST"])

    def test_domain_authentication_plaintext_and_single_recipient_required(self):
        cases = [dict(authentication_results={}), dict(authentication_results={"spf": "pass", "spf_domain":"other.org"}),
                 dict(authentication_results={}, headers={"Authentication-Results":"dmarc=pass"}),
                 dict(reply_to=["elsewhere@example.invalid"]), dict(headers={"Reply-To":"else@example.invalid"}),
                 dict(headers={"Auto-Submitted":"auto-generated"}), dict(headers={"List-ID":"mailing list"}),
                 dict(headers={"Precedence":"bulk"}), dict(headers={"Return-Path":"<>"}),
                 dict(labels=["received","bounced"]), dict(subject="Out of office"),
                 dict(to=["someone@example.invalid"]), dict(to=[OWNER["email"], SENDER]),
                 dict(text="<p>HTML only</p>"), dict(text="Account verification 12345"),
                 {"from":"mailer-daemon@agentmail.to"}, {"from":"two@agentmail.to, Agent <"+SENDER+">"}]
        for index, changes in enumerate(cases):
            with self.subTest(case=index):
                self.assertFalse(self.deliver(incoming(message_id=f"invalid-{index}", **changes)))
        good = incoming(authentication_results={"dkim":"pass", "dkim_domain":"agentmail.to"})
        self.assertEqual(len(self.deliver(good)), 1)

    def test_fresh_read_rejects_changed_thread_content_or_routing_before_dispatch(self):
        row, = self.deliver(incoming())
        for changes in (dict(thread_id="new"), dict(text="New request"), dict(reply_to=["other@example.org"]),
                        dict(message_id="missing"), dict(labels=["received","spam"]), dict(text="unsubscribe"),
                        dict(subject="New"), dict(authentication_results={}), dict(timestamp=NOW+1),
                        {"from":"other@agentmail.to"}):
            self.responses.extend([OWNER, incoming(**changes)])
            with self.assertRaises(outbound.Refused):
                self.send(row=row)
        self.responses.append(dict(OWNER, email="new@example.org"))
        with self.assertRaises(outbound.Refused):
            self.send(row=row)
        self.assertNotIn("POST", self.timeline)
        self.assertNotIn("dispatch", self.timeline)

    def test_stop_withdraws_earlier_message_across_restart_and_is_account_scoped(self):
        self.assertTrue(self.deliver(incoming()))
        private = incoming(message_id="hidden", text="Please stop emailing me. Account password.")
        self.assertFalse(self.deliver(private))
        with store.database(self.path, write=True) as db:
            self.assertTrue(outbound.blocked(db, "rpc", SENDER.upper()))
            self.assertFalse(outbound.blocked(db, "rpc", "another@agentmail.to"))
            self.assertTrue(outbound.blocked(db, "rpc", OWNER["email"]))
            self.assertTrue(outbound.blocked(db, "rpc", "mailer-daemon@agentmail.to"))
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref)
                VALUES ('engineering','email','agentmail','second','second@example.invalid','agentmail')""")
            self.assertFalse(outbound.blocked(db, "engineering", SENDER))
            self.assertNotIn("Account password", str(list(db.iterdump())))
            db.execute("DELETE FROM org_notifications")
        self.assertFalse(self.deliver(incoming(message_id="newer")))
        with store.database(self.path) as db:
            self.assertTrue(outbound.blocked(db, "rpc", SENDER))
            self.assertNotIn(SENDER, str(db.execute("SELECT digest FROM org_mail_optouts").fetchone()[0]))

    def test_opt_out_variants_are_not_reply_candidates(self):
        for i, body in enumerate(["STOP", "Unsubscribe me", "Please remove me", "Don’t contact me again",
                                  "Do not send further emails.", "No me escribas de nuevo."]):
            addr = f"agent{i}@agentmail.to"
            self.assertFalse(self.deliver(incoming(message_id=f"opt-{i}", text=body, **{"from":addr})))
            with store.database(self.path) as db:
                self.assertTrue(outbound.blocked(db, "rpc", addr))

    def test_legacy_or_later_hidden_messages_cannot_regain_authority(self):
        self.assertTrue(self.deliver(incoming()))
        self.assertFalse(self.deliver(incoming(text="Verification message")))
        self.assertFalse(self.deliver(incoming()))
        with store.database(self.path, write=True) as db:
            self.assertFalse(db.execute("SELECT * FROM org_mail_origins").fetchall())
            self.assertNotIn(NATIVE, str(list(db.iterdump())))
            db.execute("DELETE FROM org_notifications")
            item = mail._item(NATIVE, NOW, incoming(), sender=SENDER, text="Legacy inquiry")
            account = db.execute("SELECT * FROM org_accounts WHERE member_id='rpc'").fetchone()
            inbox._save(db, account, [item], NOW)
        self.assertFalse(self.deliver(incoming()))

    def test_age_active_member_account_slot_and_provider_are_bound(self):
        self.deliver(incoming())
        self.assertTrue(self.candidates(NOW+7*store.DAY))
        self.assertFalse(self.candidates(NOW+7*store.DAY+1))
        self.assertFalse(self.candidates(NOW-1))
        with store.database(self.path, write=True) as db:
            for statement in ("UPDATE org_accounts SET handle='wrong@example.invalid'",
                              "UPDATE org_accounts SET account_id='different'",
                              "UPDATE org_accounts SET key_ref=''", "UPDATE org_accounts SET issue='held'",
                              "UPDATE org_mail_pool SET enabled=2", "UPDATE org_mail_pool SET revision=0",
                              "UPDATE org_accounts SET key_ref='other'", "UPDATE org_mail_pool SET enabled=0", "UPDATE org_members SET active=0,retired_at=1800000000 WHERE id='rpc'",
                              "UPDATE org_accounts SET provider='botsinbox'",
                              "UPDATE org_notifications SET source='different'",
                              "UPDATE org_notifications SET calendar=1"):
                db.execute("SAVEPOINT account")
                db.execute(statement)
                self.assertFalse(outbound.replies(db, "rpc", NOW))
                db.execute("ROLLBACK TO account")
                db.execute("RELEASE account")
            self.assertTrue(outbound.replies(db, "rpc", NOW))
            db.execute("DELETE FROM org_accounts")
            self.assertFalse(db.execute("SELECT 1 FROM org_mail_origins").fetchone())

    def test_last_preflight_does_not_authorize_on_stale_or_suppressed_contact(self):
        row, = self.deliver(incoming())
        def withdraw():
            self.timeline.append("held")
            self.deliver(incoming(message_id="stop", text="STOP"))
            with store.database(self.path) as db:
                return not outbound.blocked(db, "rpc", SENDER)
        self.responses.extend([OWNER, incoming()])
        with self.assertRaises(outbound.Refused):
            self.send(row=row, before_send=withdraw)
        self.assertEqual(self.timeline.count("held"), 1)
        self.assertNotIn("POST", self.timeline)

    def test_known_rejection_and_ambiguous_charge_never_retry_or_reveal_details(self):
        for reply in [(400, {}), (403, {"error": "message_rejected"}), (404, {}), (429, {})]:
            self.responses.extend([OWNER, reply])
            with self.assertRaises(outbound.Refused):
                self.send()
        for reply in [(302, {}), (409, {}), (503, {"detail":KEY}), OSError(KEY),
                      {}, dict(RECEIPT, message_id=KEY), dict(RECEIPT, inbox_id="wrong")]:
            self.responses.extend([OWNER, reply])
            with self.assertRaises(mail.MailError) as raised:
                self.send()
            self.assertNotIsInstance(raised.exception, outbound.Refused)
            self.assertNotIn(KEY, str(raised.exception))
        self.assertEqual(self.timeline.count("dispatch"), 11)
        self.assertEqual(self.timeline.count("POST"), 11)
        self.assertEqual(len(self.requests), 22)

    def test_destination_and_subject_fixed_before_request(self):
        for kwargs in [dict(to=OWNER["email"]), dict(to="no-reply@example.invalid"),
                       dict(to="x@example.invalid, y@example.invalid"), dict(to="Agent <a@b.invalid>"),
                       dict(subject="Extra\nCc: example"), dict(subject=""), dict(text=""),
                       dict(message_id=NATIVE), dict(consent_id=NATIVE), dict(binding="missing")]:
            with self.assertRaises(outbound.Refused):
                self.send(**kwargs)
        self.assertFalse(self.requests)

    def test_alias_malformed_reply_to_and_conflicting_summary(self):
        self.assertTrue(outbound._loop("studio+updates@example.invalid", OWNER["email"]))
        self.assertFalse(self.deliver(incoming(reply_to={})))
        self.assertFalse(self.deliver(incoming(message_id="new"),
                                      summary=incoming(message_id="new", reply_to=["other@example.net"])))
        with self.assertRaises(outbound.Refused):
            self.send(to="Studio+promotion@example.invalid")
        self.assertNotIn("POST", self.timeline)
        self.assertFalse(self.deliver(incoming(message_id="stop", text="STOP\n\nSent from my phone")))
        with store.database(self.path) as db:
            self.assertTrue(outbound.blocked(db, "rpc", SENDER))

    def test_calendar_notice_and_prior_native_binding_never_allow_ordinary_mail(self):
        message = incoming(text="Would you like to join? https://meet.google.com/abc-defg-hij")
        self.assertFalse(self.deliver(message))
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT calendar FROM org_notifications").fetchone()[0], 1)
        # Replay the exact binding stored by older workers. The new provider
        # read must refuse both ordinary uses before asking for dispatch.
        thread = outbound._hash(OWNER["inbox_id"], THREAD)
        binding = outbound._hash(OWNER["inbox_id"], OWNER["email"], NATIVE, thread, SENDER,
                                 NOW, message["subject"], message["text"], None)
        for key in ("message_id", "consent_id"):
            self.responses.extend([OWNER, message])
            with self.assertRaises(outbound.Refused):
                self.send(binding=binding, **{key:NATIVE})
            self.assertFalse(self.responses)
        self.assertNotIn("dispatch", self.timeline)
        self.assertNotIn("POST", self.timeline)

    def test_native_thread_confirmation_still_required_for_ordinary_reply(self):
        message = incoming()
        row, = self.deliver(message)
        self.assertIs(row["calendar"], False)
        self.responses.extend([OWNER, message, dict(RECEIPT, thread_id="different")])
        with self.assertRaises(mail.MailError) as raised:
            self.send(row=row)
        self.assertNotIsInstance(raised.exception, outbound.Refused)
        self.assertEqual(self.timeline.count("POST"), 1)

    def test_calendar_mail_preserves_opt_out_without_hiding_ordinary_guide(self):
        question = incoming(text="Does this guide apply? https://docs.example.invalid/guide")
        self.assertTrue(self.deliver(question))
        self.assertFalse(self.deliver(incoming(message_id="stop-invitation",
            text="Please stop sending emails.\nhttps://meet.google.com/abc-defg-hij")))
        with store.database(self.path) as db:
            self.assertTrue(outbound.blocked(db, "rpc", SENDER))
