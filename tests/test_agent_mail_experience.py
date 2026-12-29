"""A learned lesson and its source link do not grant live mailbox access."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_mailbox, client_agentmail
from studio.agent import Agent
from tests import test_agent_mail_one_brain as mail
from tests.borrowed_fixture import setup_fixture


class MailExperience(TestCase):
    def setUp(self):
        self.box=setup_fixture(self,mail.MailOneBrain())
        self.agent=self.box.agent
        self.ident=self.agent.observations()["items"][0]["id"]
        self.box.consider(reply=True)
        self.lesson,=[r["id"] for r in self.agent.reflections() if r["insight"]==mail.LEARNED]

    def check_sent_link(self,*,lost,restricted):
        fields={"extracted_code":"withheld"} if restricted else {}
        def provider(host,key,path,**options):
            if path.endswith("/messages/sent-1"):
                options["before_read"]()
                return dict(inbox_id=mail.INBOX,message_id="sent-1",thread_id="thread-1",labels=["sent","trash"],
                            timestamp=mail.NOW,to=[mail.CONTACT],text=mail.REPLY,**{"from":mail.INBOX},**fields)
            data=self.box.provider(host,key,path,**options)
            if path.endswith("/reply"):
                if lost:
                    raise OSError("Acknowledgment lost")
                return dict(data,**fields)
            return data

        with patch.object(client_agentmail,"_request",side_effect=provider):
            self.assertEqual(self.agent.mailbox.dispatch_reply(),"unknown" if lost else "accepted")
            agent=Agent(self.agent.path)
            if lost:
                with agent.store() as db:
                    operation,=db.execute("SELECT operation FROM personal_mail_replies").fetchone()
                self.assertEqual(agent.mailbox.recover_reply(operation,candidate="sent-1",confirmed=True),
                                 dict(state="accepted",remote="sent-1"))
        agent=Agent(self.agent.path)
        self.assertEqual(agent.mailbox.dispatch_reply(),"idle")
        self.assertEqual(len(self.box.sent),1)
        with agent.store() as db:
            reply,=db.execute("SELECT state,body FROM personal_mail_replies")
            self.assertEqual(tuple(reply),("accepted",None))
        items=agent.history(mail.CONTACT)["personal"]["items"]
        self.assertIn(self.ident,[i["id"] for i in items])
        self.assertIn(mail.LEARNED,{r["insight"] for r in agent.reflections()})
        self.assertEqual(len([i for i in items if i.get("direction")=="outgoing"]),0 if restricted else 1)

    def test_recovered_restricted_reply_settles_without_a_link(self):
        self.check_sent_link(lost=True,restricted=True)

    def test_recovered_label_change_keeps_link(self):
        self.check_sent_link(lost=True,restricted=False)

    def test_acknowledged_restricted_reply_settles_without_a_link(self):
        self.check_sent_link(lost=False,restricted=True)

    def assert_held(self,agent):
        self.assertIn(agent.mailbox.dispatch_reply(),("idle","held"))
        with agent.store() as db:
            row,=db.execute("SELECT state,body FROM personal_mail_replies")
            self.assertEqual(tuple(row),("held",None))
        self.assertFalse(self.box.sent)

    def assert_remembered(self):
        agent=Agent(self.agent.path)
        with patch.object(client_agentmail,"_request",side_effect=AssertionError("Offline recall")):
            self.assert_held(agent)
            self.assertEqual({r["insight"] for r in agent.reflections()},{mail.PRIOR,mail.LEARNED})
            hit,=agent.history("correspondence")["personal"]["items"]
            self.assertEqual(hit["id"],"reflection:"+self.lesson)
            self.assertIn("personal_mail",hit["provenance"])
            note,=agent.open_observations([hit["id"]])["items"]
            self.assertIn(mail.LEARNED,note["text"])
            self.assertIn(dict(id=self.ident,relation="source"),note["links"])
            source,=agent.open_observations([self.ident])["items"]
            self.assertEqual((source["source"],source["direction"],source["claimed_sender"]),
                             ("personal_mail","incoming",mail.CONTACT))
            self.assertFalse(source["pending"])
            self.assertFalse(source.get("reply_allowed"))
            self.assertNotIn(mail.BODY,str((note,source)))
        return agent

    def assert_withdrawn(self):
        agent=Agent(self.agent.path)
        with patch.object(client_agentmail,"_request",side_effect=AssertionError("Withdrawn source")):
            self.assert_held(agent)
            self.assertEqual([r["id"] for r in agent.reflections()],[self.box.prior["id"]])
            self.assertFalse(agent.history("correspondence")["personal"]["items"])
            self.assertFalse(agent.open_observations([self.ident])["items"])
            with self.assertRaises(ValueError):
                agent.mailbox.open(self.ident,purpose=mail.PURPOSE)

    def replace_key(self,inbox):
        self.enterContext(patch.object(mail,"KEY",mail.KEY+"-renewed"))
        self.enterContext(patch.object(mail,"KEY_ID","key-2"))
        self.enterContext(patch.object(mail,"INBOX",inbox))
        purpose="Read approved build history"
        agent_mailbox.configure(self.agent,"mail",inbox=inbox,key_id=mail.KEY_ID,address=inbox,
            value=mail.KEY,purpose=purpose,recipients=[],daily=0,confirmed=True,included=True,
            history_reviewed=True,replace=True)
        return purpose

    def test_renewed_same_inbox_reopens_with_current_purpose_only(self):
        purpose=self.replace_key(mail.INBOX)
        item,=self.agent.mailbox.read(purpose=purpose)["items"]
        self.assertEqual(item["text"],mail.BODY)
        agent=self.assert_remembered()
        with self.assertRaises(ValueError):
            agent.mailbox.open(self.ident,purpose=mail.PURPOSE)
        self.assertEqual(agent.mailbox.open(self.ident,purpose=purpose)["text"],mail.BODY)

    def test_search_after_renewal_keeps_the_original_link_without_reply_authority(self):
        self.replace_key(mail.INBOX)
        agent=self.assert_remembered()
        with patch.object(client_agentmail,"_request",side_effect=AssertionError("Offline search")):
            for query in ("Juniper example",mail.CONTACT):
                hits=agent.history(query)["personal"]["items"]
                self.assertIn(self.ident,[item["id"] for item in hits])
                self.assertNotIn(mail.BODY,str(hits))

    def test_sent_and_received_contacts_survive_two_renewals_without_resending(self):
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"accepted")
        def correspondence(agent):
            hits=agent.history(mail.CONTACT)["personal"]["items"]
            return {item["id"] for item in hits if item["id"].startswith("personal_mail:")}
        expected=correspondence(self.agent)
        self.assertEqual(len(expected),2)
        self.assertIn(self.ident,expected)
        for _ in range(2):
            self.replace_key(mail.INBOX)
            agent=Agent(self.agent.path)
            with patch.object(client_agentmail,"_request",side_effect=AssertionError("Offline search")):
                self.assertEqual(correspondence(agent),expected)
                self.assertEqual(agent.mailbox.dispatch_reply(),"idle")
                cards=agent.open_observations(sorted(expected))["items"]
                self.assertEqual({c["direction"] for c in cards},{"incoming","outgoing"})
                self.assertNotIn(mail.REPLY,str(cards))
        self.assertEqual(len(self.box.sent),1)

    def test_replacement_inbox_cannot_open_another_inbox_message(self):
        purpose=self.replace_key("second@agentmail.to")
        agent=self.assert_remembered()
        with patch.object(client_agentmail,"_request",side_effect=AssertionError("Different inbox")):
            self.assertNotIn(self.ident,[item["id"] for item in agent.history(mail.CONTACT)["personal"]["items"]])
            with self.assertRaises(ValueError):
                agent.mailbox.open(self.ident,purpose=purpose)

    def test_blocked_sent_mail_requires_exact_evidence_to_remove_its_link(self):
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"accepted")
        items=self.agent.history(mail.CONTACT)["personal"]["items"]
        sent,=[item["id"] for item in items if item.get("direction")=="outgoing"]
        row=dict(inbox_id=mail.INBOX,message_id="sent-1",labels=["sent","trash"],to=[mail.CONTACT],
                 text=mail.REPLY,extracted_text="A different provider excerpt.",**{"from":mail.INBOX})
        def read(host,key,path,**kwargs):
            if path.endswith("/messages/sent-1"):
                kwargs["before_read"]()
                return row
            return self.box.provider(host,key,path,**kwargs)
        with patch.object(client_agentmail,"_request",side_effect=read):
            for edit in ({},dict(extracted_code="held",to=["other@example.org"]),
                         dict(extracted_code="held",text="A different message.")):
                with patch.dict(row,edit),self.assertRaises(client_agentmail.MailError):
                    self.agent.mailbox.open(sent,purpose=mail.PURPOSE)
                self.assertTrue(self.agent.open_observations([sent])["items"])
            with patch.dict(row,extracted_code="held"),self.assertRaises(client_agentmail.MessageWithheld):
                self.agent.mailbox.open(sent,purpose=mail.PURPOSE)
        self.assertFalse(Agent(self.agent.path).open_observations([sent])["items"])
        self.assertTrue(self.agent.open_observations([self.ident])["items"])
        self.assertEqual(len(self.box.sent),1)

    def test_bulk_label_holds_reply_but_keeps_unchanged_source(self):
        self.box.native["labels"].append("bulk")
        item,=self.agent.mailbox.read(purpose=mail.PURPOSE)["items"]
        self.assertEqual(item["text"],mail.BODY)
        agent=self.assert_remembered()
        self.assertEqual(agent.mailbox.open(self.ident,purpose=mail.PURPOSE)["text"],mail.BODY)

    def test_confirmed_classification_holds_reply_without_rewriting_the_lesson(self):
        for change in (dict(labels=[]),dict(labels=["trash"],timestamp=mail.NOW-1)):
            with patch.dict(self.box.native,change):
                self.assertFalse(self.agent.mailbox.read(purpose=mail.PURPOSE)["items"])
            with self.agent.store() as db:
                self.assertEqual(db.execute("SELECT state FROM personal_mail_replies").fetchone()[0],"ready")
        with patch.dict(self.box.native,agent_armor=dict(status="complete",verdict="review")):
            self.assertFalse(self.agent.mailbox.read(purpose=mail.PURPOSE)["items"])
        self.agent.mailbox.read(purpose=mail.PURPOSE)
        self.assert_remembered()

    def test_blocked_exact_open_holds_reply_and_an_exact_restriction_still_withdraws(self):
        with patch.dict(self.box.native,labels=["received","spam"]):
            with self.assertRaises(client_agentmail.MailError):
                self.agent.mailbox.open(self.ident,purpose=mail.PURPOSE)
            self.assert_remembered()
            with patch.dict(self.box.native,extracted_code="held"):
                self.assertFalse(self.agent.mailbox.read(purpose=mail.PURPOSE)["items"])
            self.assert_withdrawn()

    def test_label_change_at_dispatch_retires_only_the_unsent_choice(self):
        def provider(host,key,path,**kwargs):
            if path.endswith("/reply"):
                self.box.native["labels"].append("bulk")
                self.agent.mailbox.read(purpose=mail.PURPOSE)
            return self.box.provider(host,key,path,**kwargs)

        with patch.object(client_agentmail,"_request",side_effect=provider):
            self.assertEqual(self.agent.mailbox.dispatch_reply(),"refused")
        self.assertFalse(self.box.sent)
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"idle")
        self.assertIn(self.lesson,[r["id"] for r in self.agent.reflections()])

    def test_stop_blocks_access_but_allows_offline_recall_and_discard(self):
        self.agent.mailbox.stop()
        agent=self.assert_remembered()
        with self.assertRaises(ValueError):
            agent.mailbox.open(self.ident,purpose=mail.PURPOSE)
        agent.consume_observations([self.ident],retain=False)
        self.assert_withdrawn()

    def test_explicit_discard_removes_the_dependent_lesson(self):
        self.agent.consume_observations([self.ident],retain=False)
        self.assert_withdrawn()

    def test_exact_open_withdraws_a_newly_restricted_message_without_an_inbox_poll(self):
        with patch.dict(self.box.native,extracted_code="123456"):
            with self.assertRaises(client_agentmail.MailError):
                self.agent.mailbox.open(self.ident,purpose=mail.PURPOSE)
            self.assert_withdrawn()
        self.assert_withdrawn()

    def test_different_or_unavailable_message_cannot_retire_an_existing_lesson(self):
        for change in ({"labels":["received","trash"]},{"message_id":"wrong","extracted_code":"held"},
                       {"from":"another@example.org","extracted_code":"held"},
                       {"text":"Different page","extracted_code":"held"},
                       {"agent_armor":{"status":"pending"}}):
            with self.subTest(change=change), patch.dict(self.box.native,change):
                with self.assertRaises(client_agentmail.MailError):
                    self.agent.mailbox.open(self.ident,purpose=mail.PURPOSE)
                self.assertIn(self.lesson,[r["id"] for r in self.agent.reflections()])
        self.assertEqual(self.agent.mailbox.open(self.ident,purpose=mail.PURPOSE)["text"],mail.BODY)

    def test_a_reused_locator_cannot_withdraw_a_different_retained_source(self):
        for replacement in ({"from":"different@example.org"},{"text":"A different update"},
                            {"text":"<b>Different content</b>"},{"timestamp":self.box.native["timestamp"]-1},
                            {"text":None}):
            with self.subTest(replacement=replacement), patch.dict(
                    self.box.native,dict(replacement,extracted_code="held")):
                item,=self.agent.mailbox.read(purpose=mail.PURPOSE)["items"]
                self.assertTrue(item["redacted"])
                self.assertNotIn("_evidence",item)
                self.assert_remembered()
        self.assertEqual(self.agent.mailbox.open(self.ident,purpose=mail.PURPOSE)["text"],mail.BODY)

    def test_restriction_in_detail_must_match_the_correspondence_too(self):
        def provider(host,key,path,**kwargs):
            result=self.box.provider(host,key,path,**kwargs)
            if path.endswith("/messages/native"):
                return dict(result,text=replacement,prompt_injection_suspected=True)
            return result
        with patch.object(client_agentmail,"_request",side_effect=provider):
            replacement="Different body"
            self.agent.mailbox.read(purpose=mail.PURPOSE)
            self.assert_remembered()
            replacement=mail.BODY
            self.agent.mailbox.read(purpose=mail.PURPOSE)
            self.assert_withdrawn()

    def test_overlapping_pages_carry_exact_restrictions_without_reading_hidden_mail(self):
        def provider(host,key,path,**kwargs):
            if path.endswith("/messages"):
                kwargs["before_read"]()
                if kwargs["params"].get("page_token"):
                    return dict(messages=pages[1:])
                return dict(messages=pages[:1],next_page_token="next")
            self.assertFalse(path.endswith("/messages/native"))
            return self.box.provider(host,key,path,**kwargs)
        original=dict(self.box.native,extracted_code="held")
        other=dict(original,text="Unrelated replacement")
        brief={key:value for key,value in original.items() if key!="text"}
        with patch.object(client_agentmail,"_request",side_effect=provider):
            # A safe original and a different restricted body share a locator.
            # Only complete evidence from the restricted body can withdraw it.
            for pages in ([other,self.box.native],[self.box.native,other],[other,brief]):
                hidden,=self.agent.mailbox.read(purpose=mail.PURPOSE)["items"]
                self.assertTrue(hidden["redacted"])
                self.assert_remembered()
            pages=[brief,dict(original,labels=["received","read"]),other]
            hidden,=self.agent.mailbox.read(purpose=mail.PURPOSE)["items"]
            self.assertTrue(hidden["redacted"])
            self.assertNotIn("_evidence",hidden)
            self.assert_withdrawn()

    def test_newly_withheld_source_does_not_return_with_a_clean_copy(self):
        with patch.dict(self.box.native,extracted_code="123456"):
            hidden,=self.agent.mailbox.read(purpose=mail.PURPOSE)["items"]
            self.assertTrue(hidden["redacted"])
            self.assert_withdrawn()
        self.agent.mailbox.read(purpose=mail.PURPOSE)
        self.assert_withdrawn()
