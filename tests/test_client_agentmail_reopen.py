"""Exact message reads against the offline AgentMail HTTP fixture."""
from unittest.mock import Mock

from studio import client_agentmail as mail
from tests.test_org_mail import AT, INBOX, KEY, MailFixture, incoming


class Reopen(MailFixture):
    def batch(self, row, *, local=True):
        summary = {k: row[k] for k in ("message_id", "inbox_id", "timestamp", "labels")}
        self.replies.extend([INBOX, {"messages": [summary]}, row])
        item, = mail.read(KEY, INBOX["inbox_id"], actor_local=local)["items"]
        return item

    def read(self, row, **overrides):
        self.replies.extend([INBOX, row])
        args = dict(expected=INBOX["email"], locator="one", content=mail.original_stamp(AT, "sender@example.org", incoming()["text"]),
                    sender="sender@example.org", direction="incoming", at=AT)
        return mail.read_message(KEY, INBOX["inbox_id"], **{**args, **overrides})

    def test_private_pointer_reopens_only_the_selected_text_without_reply_authority(self):
        body = "Cedar " * 120 + "Final action. https://example.org/private"
        row = incoming("<one@example.org>", extracted_text=body, text="Quoted thread",
                       attachments=[dict(filename="attachment.txt")])
        item = self.batch(row)
        self.assertNotIn("_origin", item)
        self.assertEqual(item["_locator"], row["message_id"])
        self.assertEqual(item["_content"], mail.original_stamp(AT, row["from"], body))
        self.assertEqual(item["text"], body[:600])
        check = Mock(return_value=True)
        text = self.read(row, locator=item["_locator"], content=item["_content"], check=check)
        self.assertEqual(text, body.split("https:")[0] + "[link removed]")
        self.assertEqual(check.call_count, 2)
        self.assertEqual(self.calls[-2:], [("GET", "/v0/inboxes/inbox-1", None),
                                           ("GET", "/v0/inboxes/inbox-1/messages/%3Cone%40example.org%3E", None)])
        public = self.batch(row, local=False)
        self.assertNotIn("_locator", public)
        self.assertNotIn("_content", public)

    def test_sender_formatting_is_independent_of_the_mailbox_receipt(self):
        address = "case+one@example.org"
        raw = incoming(**{"from": address})
        receipt = self.batch(raw)["_content"]
        for form in (f' "Editor @ Studio, East" <{address}> ', f"{address} (Editor)",
                     f"  {address}  ", f"Equipe <{address}>"):
            row = dict(raw, **{"from": form})
            with self.subTest(form=form):
                item = self.batch(row)
                self.assertEqual(item["_content"], receipt)
                self.assertEqual(item["sender"], address)
                self.assertEqual(self.read(raw, content=item["_content"], sender=address), raw["text"])
                with self.assertRaises(mail.MessageWithheld):
                    self.read(dict(row, extracted_code="held"), content=receipt, sender=address)
        for form in (f"{address}, another@example.org", f"Team: {address};",
                     f"Other <{address}", "case+two@example.org"):
            with self.subTest(other=form), self.assertRaisesRegex(mail.MailError, "original correspondence changed"):
                self.read(dict(raw, **{"from": form}), content=receipt, sender=address)

    def test_display_fallback_is_never_the_identity_of_a_retained_message(self):
        row = incoming(**{"from": "Reader <o'neil@example.org>"})
        original = self.batch(row)
        self.assertEqual(original["sender"], "Unknown sender")
        self.assertNotIn("o'neil", str(original))
        pointer = dict(content=original["_content"], sender=original["sender"])
        # Listing and full detail may format the same address differently.
        bare = {**row, "from": "o'neil@example.org"}
        self.assertEqual(self.read(bare, **pointer), row["text"])
        with self.assertRaises(mail.MessageWithheld):
            self.read(dict(bare, extracted_code="held"), **pointer)
        for replacement in ("d'angelo@example.org", "Unknown sender", None,
                            "o'neil@exam\u200bple.org", "o'neil@ｅxample.org"):
            changed = dict(row)
            if replacement is None:
                del changed["from"]
            else:
                changed["from"] = replacement
            with self.subTest(replacement=replacement):
                for entry in (changed, dict(changed, extracted_code="held")):
                    with self.assertRaisesRegex(mail.MailError, "original correspondence changed"):
                        self.read(entry, **pointer)
                self.replies.extend([INBOX, {"messages": [dict(changed, extracted_code="held")]}])
                hidden, = mail.read(KEY, INBOX["inbox_id"], actor_local=True)["items"]
                self.assertTrue(hidden["redacted"])
                self.assertNotIn(original["_content"], hidden.get("_evidence", ()))

    def test_provider_revision_holds_reply_but_preserves_retained_reflection(self):
        import sqlite3
        from contextlib import closing
        from types import SimpleNamespace
        from unittest.mock import patch
        from studio import agent_mailbox as local,agent_memory as memory,agent_observation_turn as attention,agent_store as store
        from studio import agent_local

        row=incoming(text="North quay weather. Storm expected overnight.")
        source=self.batch(row)
        policy=dict(inbox=INBOX["inbox_id"],address=INBOX["email"],permission="permit",
                    seat=None,reply_inbound=False,recipients=[],purpose="Research")
        agent=SimpleNamespace(identity="local-actor")
        worker=local.Tools(agent)
        with closing(sqlite3.connect(":memory:")) as db, patch.object(agent_local,"now",return_value=AT+1):
            db.row_factory=sqlite3.Row
            db.execute("CREATE TABLE person(identity TEXT,epoch INTEGER,paused INTEGER)")
            db.execute("INSERT INTO person VALUES(?,1,0)",(agent.identity,))
            local._install(db)
            memory._install(db)
            original=worker._projection(policy,source)
            native=db.execute("""INSERT INTO personal_mail_observations
                (mailbox,source,generation,payload,stamp,pending) VALUES(?,?,?,?,?,0)""",
                (local._mailbox(policy),source["source"],policy["permission"],store.encode(original),store.digest(original))).lastrowid
            scope=("local-mail",agent.identity,policy["permission"])
            item=attention._item("personal_mail",scope,native,dict(original,id=native),AT)
            page=dict(source="personal_mail",scope=list(scope),items=[attention.pin_item(item)])
            origins=dict(observations={store.digest(page):page})
            memory._remember(db,"lesson","personal",dict(topic="Marine advisory",insight="Check the pier by morning.",
                summary="Check pier.",importance=1,origins=origins,parents=[],literal_terms=True),AT)
            before,=memory.review(db,"Marine advisory")
            self.assertNotIn(row["text"],store.encode(original))
            # Install a previously committed draft to test retirement on this writer.
            db.execute("""INSERT INTO personal_mail_replies
                (operation,goal,decision,observation,stamp,permission,standing,body,state)
                VALUES('operation','goal','decision',?,'stamp','permit','standing','A draft','ready')""",(native,))
            changed=dict(row,text="North quay weather. Rain expected.",subject="Updated advisory")
            worker._suppress(db,policy,[self.batch(changed)])
            self.assertEqual(memory.review(db,"Marine advisory"),[before])
            self.assertEqual(db.execute("SELECT payload FROM personal_mail_observations").fetchone()[0],store.encode(original))
            self.assertEqual(tuple(db.execute("SELECT state,body FROM personal_mail_replies").fetchone()),("held",None))
            self.assertIsNotNone(attention.open_observation(db,agent,attention.pin_item(item),retained=True))
            with self.assertRaises(mail.MailError):
                self.read(changed,content=source["_content"])
            self.assertEqual(self.read(row,content=source["_content"]),row["text"])
            # Explicit restricted classification continues to retire the source
            # and consequently its exact dependent learned reflection.
            worker._suppress(db,policy,[self.batch(dict(row,extracted_code="123456"))])
            self.assertIsNone(db.execute("SELECT payload FROM personal_mail_observations").fetchone()[0])
            self.assertEqual(memory.review(db,"Marine advisory"),[])

    def test_no_private_pointer_for_withheld_or_empty_mail(self):
        for row in (incoming(text="<p>HTML only</p>"), incoming(text=""), incoming(text="x"*32769)):
            item = self.batch(row)
            self.assertNotIn("_locator", item)
            self.assertNotIn("_content", item)
        self.replies.extend([INBOX, {"messages": [incoming(extracted_code="held")]}])
        item, = mail.read(KEY, INBOX["inbox_id"], actor_local=True)["items"]
        self.assertTrue(item["redacted"])
        self.assertNotIn("_locator", item)
        self.assertNotIn("_content", item)

    def test_unchanged_preview_cannot_hide_changed_full_source(self):
        start = "Maple " * 160
        original = self.batch(incoming(text=start + "Approved"))
        changed = incoming(text=start + "Deferred")
        current = self.batch(changed)
        self.assertEqual(current["text"], original["text"])
        self.assertNotEqual(current["_content"], original["_content"])
        with self.assertRaises(mail.MailError):
            self.read(changed, content=original["_content"])

    def test_changed_or_withheld_provider_record_stays_unavailable(self):
        for change in ({"message_id":"another"}, {"inbox_id":"another"}, {"timestamp":AT + 1},
                       {"from":"other@example.org"}, {"labels":["received","sent"]}, {"labels":["trash"]},
                       {"agent_armor":{"status":"pending"}}, {"agent_armor":{"status":"complete","verdict":"blocked"}},
                       {"prompt_injection_suspected":True}, {"extracted_code":"held"}, {"subject":"<b>markup</b>"}):
            with self.subTest(change=change), self.assertRaises(mail.MailError):
                self.read({**incoming(), **change})

    def test_guard_and_identity_checked_before_detail(self):
        self.replies.append(dict(INBOX, email="changed@example.org"))
        with self.assertRaises(mail.MailError):
            mail.read_message(KEY, INBOX["inbox_id"], expected=INBOX["email"], locator="one", content="0" * 64,
                              sender="sender@example.org", direction="incoming", at=AT)
        with self.assertRaises(mail.MailError):
            self.read(incoming(), check=Mock(side_effect=[True, False]))
        self.assertEqual([path for _,path,_ in self.calls], ["/v0/inboxes/inbox-1"] * 2)

    def test_malformed_pointer_does_not_dispatch(self):
        for patch in (dict(locator="bad/id"), dict(content=""), dict(direction="all")):
            with self.subTest(patch=patch), self.assertRaises(mail.MailError):
                self.read(incoming(), **patch)
        self.assertEqual(self.calls, [])

    def test_outgoing_only_matches_the_exact_author_and_single_recipient(self):
        body = "Sent text at the accepted source."
        args = dict(direction="outgoing", sender=INBOX["email"], recipient="friend@example.org",
                    content=mail.original_stamp(AT, INBOX["email"], body))
        row = incoming(at=AT + 1, labels=["sent"], to=["Friend <friend@example.org>"], text=body,
                       extracted_text="Different provider excerpt", **{"from": INBOX["email"]})
        self.assertEqual(self.read(row, **args), body)
        for change in ({"from":"other@example.org"}, {"to":["friend@example.org","second@example.org"]},
                       {"to":["second@example.org"]}, {"cc":["other@example.org"]}, {"bcc":["other@example.org"]},
                       {"labels":"sent"}, {"labels":["draft","sent"]}, {"labels":["sent","received"]},
                       {"labels":["outbound"]}, {"inbox_id":"different"}, {"message_id":"other"},
                       {"text":body + " Quoted earlier message"}, {"extracted_code":"held"}):
            with self.subTest(change=change), self.assertRaises(mail.MailError):
                self.read({**row, **change}, **args)
