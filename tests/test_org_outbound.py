"""AgentMail Send, Reply and Get Message contracts, synthetic TLS and temporary SQLite only.

https://docs.agentmail.to/api-reference/inboxes/messages/get documents why a
received label alone need not authenticate the sender's From domain.
"""
import json
from unittest import TestCase
from unittest.mock import MagicMock, patch

from studio import client_agentmail as mail, client_mail_send as outbound, org_store as store
from tests.native_pg_fixture import native_workspace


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
        # Exercise the actor-local reusable provider parser directly. The
        # retired central SQL inbox is not part of this contract.
        parsed = mail.read(KEY, OWNER["inbox_id"], since=0, expected=OWNER["email"])
        self.assertFalse(self.responses)
        self.last_items=parsed["items"]
        return [dict(item,message_id=item["_origin"][0],thread=item["_origin"][1],
                     binding=item["_origin"][2],calendar=False)
                for item in self.last_items if item.get("_origin")]

    def send(self, *, row=None, **changes):
        args = dict(expected=OWNER["email"], to=SENDER, subject="Next steps", text="The first example.",
                    before_send=lambda: self.timeline.append("dispatch"))
        if row:
            args.update(message_id=row["message_id"], binding=row["binding"], subject="")
        return outbound.send(KEY, OWNER["inbox_id"], **{**args, **changes})

    def shared_mail_snapshot(self, workspace):
        # Current shared tables contain only their existing coordination data;
        # the actor's provider parser and send must not create central mail.
        with store.database(workspace) as db:
            for table in ("org_mail_contacts", "org_mail_outbox"):
                self.assertFalse(db.table_exists(table))
            self.assertFalse(db.execute("SELECT 1 FROM org_mail_pool WHERE provider='agentmail'").fetchone())
            return {table: sorted(map(tuple, db.execute("SELECT * FROM " + table)), key=repr)
                    for table in ("org_events", "org_notes", "org_mail_pool", "org_accounts",
                                  "org_mail_requests", "org_notifications")}

    def test_agent_inquiry_reopens_privately_and_replies_only_to_original_author(self):
        workspace = self.enterContext(native_workspace("demo", now=NOW-10))
        before = self.shared_mail_snapshot(workspace)
        item = incoming(reply_to=[SENDER], headers={"Reply-To": SENDER, "Auto-Submitted": "no"})
        row, = self.deliver(item)
        self.assertEqual(row["sender"], SENDER)
        self.assertEqual(len(row["binding"]), 64)
        self.assertEqual(len(row["thread"]), 64)
        self.assertNotIn(THREAD, str(row))
        self.assertEqual(self.shared_mail_snapshot(workspace), before)
        self.responses.extend([OWNER, item, RECEIPT])
        self.assertEqual(self.send(row=row), RECEIPT["message_id"])
        self.assertEqual(self.timeline[-4:], ["GET", "GET", "dispatch", "POST"])
        self.assertEqual(self.requests[-1], ("POST",
            "/v0/inboxes/box%40provider.invalid/messages/%3Coriginal%40provider.invalid%3E/reply",
            dict(text="The first example.", to=[SENDER], reply_all=False, track_opens=False)))
        after = self.shared_mail_snapshot(workspace)
        self.assertEqual(after, before)
        for value in (KEY, NATIVE, THREAD, row["binding"], item["text"], RECEIPT["message_id"]):
            self.assertNotIn(value, str(after))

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

    def test_opt_out_variants_are_not_reply_candidates(self):
        for i, body in enumerate(["STOP", "Unsubscribe me", "Please remove me", "Don’t contact me again",
                                  "Do not send further emails.", "No me escribas de nuevo."]):
            addr = f"agent{i}@agentmail.to"
            self.assertFalse(self.deliver(incoming(message_id=f"opt-{i}", text=body, **{"from":addr})))
            self.assertEqual(self.last_items[0]["_optout"],outbound._hash(OWNER["inbox_id"],addr))

    def test_last_preflight_does_not_authorize_on_stale_or_suppressed_contact(self):
        row, = self.deliver(incoming())
        def withdraw():
            self.timeline.append("held")
            self.deliver(incoming(message_id="stop", text="STOP"))
            return not any(item.get("_optout")==outbound._hash(OWNER["inbox_id"],SENDER) for item in self.last_items)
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
        self.assertEqual(self.last_items[0]["_optout"],outbound._hash(OWNER["inbox_id"],SENDER))

    def test_calendar_notice_and_prior_native_binding_never_allow_ordinary_mail(self):
        message = incoming(text="Would you like to join? https://meet.google.com/abc-defg-hij")
        self.assertFalse(self.deliver(message))
        self.assertTrue(self.last_items[0]["url"])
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
        self.assertEqual(self.last_items[0]["_optout"],outbound._hash(OWNER["inbox_id"],SENDER))
