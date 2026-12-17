"""A provider receipt and a manager's reply can arrive in either order."""
from unittest import TestCase

from studio import cloud_mail, org_chat, org_mailbox, org_store as store
from tests import test_org_runtime as scripted


ADDRESS="verified@example.invalid"
STATUS="Bina’s inbox is pending."


class MailReturns(TestCase):
    def setUp(self):
        self.f=f=scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.update("UPDATE org_minds SET next_at=?,review_at=0",f.now+store.DAY)
        cloud_mail.configure(f.path,"agentmail:auxpow",1,True,f.now)
        self.question=f.ask("coordinator","Ask Mika to get an inbox for Bina and confirm the address.")

    def tick(self,actor,*,after=5,**options):
        f=self.f
        f.restart()
        self.assertTrue(f.tick(after=after,**options))
        self.assertEqual(f.sent[-1]["you"]["id"],actor)
        self.assertEqual(f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"completed")
        return f.sent[-1]

    def ask(self,*,another=False):
        checks=[scripted.mail("engineering","Please arrange Bina's inbox.")]
        if another:
            self.other=self.f.ask("coordinator","Who covers Protocol?")
            checks[0]["for_owner"]=self.question
            checks.append(dict(scripted.mail("engineering","Who covers Protocol?"),for_owner=self.other))
        self.tick("coordinator",messages=checks)
        self.check=self.f.one("SELECT event FROM org_chat_routes WHERE question=?",self.question)[0]

    def history(self,actor="coordinator"):
        with store.database(self.f.path) as db:
            return org_chat.history(db,self.f.now,"dm:"+actor)["items"]

    def verify(self):
        f=self.f
        f.now+=1
        with store.database(f.path,write=True) as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                       VALUES('auxpow','email','agentmail:auxpow','example',?,'fixture',?)""",(ADDRESS,f.now))
            org_mailbox.receipt(db,"auxpow",f.now,address=ADDRESS)
        f.restart()
        with store.database(f.path,write=True) as db:
            org_mailbox.receipt(db,"auxpow",f.now,address=ADDRESS)
        self.assertFalse(f.rows("SELECT 1 FROM org_inbox_receipts"))

    def confirmed(self):
        item,=[m for m in self.history() if ADDRESS in m["body"]]
        self.assertEqual(item["answers"],[self.question])
        for colleague in ("engineering","protocol","auxpow"):
            self.assertNotIn(ADDRESS,str(self.history(colleague)))
        return item["id"]

    def test_delegate_replies_ten_minutes_after_owner_already_received_verification(self):
        self.ask()
        self.tick("engineering",inbox_for="auxpow",inbox_question=self.check,revisit_minutes=10)
        self.verify()
        report=self.confirmed()
        before=self.history()
        self.tick("engineering",after=610,messages=[dict(scripted.mail("coordinator","Waiting."),answering=[self.check])])
        returned=self.tick("coordinator",report="Still waiting.")
        self.assertEqual(returned["owner_followups"][0]["id"],self.question)
        self.assertEqual(self.history(),before)
        self.assertEqual(self.f.one("SELECT report FROM org_chat_routes WHERE event=?",self.check)[0],report)
        # Only this check was settled. A fresh explicit question still gets a current answer.
        second=self.f.ask("coordinator","Confirm Bina's address again.")
        self.tick("coordinator",inbox_for="auxpow",inbox_question=second)
        self.assertEqual([m["answers"] for m in self.history() if ADDRESS in m["body"]],[[self.question],[second]])

    def test_child_reply_is_not_the_root_answer_even_if_the_manager_never_returns(self):
        self.ask()
        self.tick("engineering",messages=[scripted.mail("protocol","Set up Bina's inbox.")])
        child=self.f.one("SELECT event FROM org_chat_routes WHERE question=?",self.check)[0]
        self.tick("protocol",inbox_for="auxpow",inbox_question=child,
                  messages=[scripted.mail("engineering","I requested it.")])
        self.verify()
        report=self.confirmed()
        self.assertIsNone(self.f.one("SELECT answer FROM org_chat_routes WHERE event=?",self.check)[0])
        self.tick("engineering",messages=[dict(scripted.mail("coordinator",STATUS),answering=[self.check])])
        self.assertIsNotNone(self.f.one("SELECT answer FROM org_chat_routes WHERE event=?",self.check)[0])
        self.tick("coordinator",report="This is pending.")
        self.assertEqual(self.confirmed(),report)
        self.assertEqual(self.history()[-1]["id"],report)

    def test_pending_private_status_is_a_reply_and_root_uses_current_verification(self):
        self.ask()
        self.tick("engineering",inbox_for="auxpow",inbox_question=self.check,
                  messages=[scripted.mail("coordinator",STATUS)])
        self.assertIsNotNone(self.f.one("SELECT answer FROM org_chat_routes WHERE event=?",self.check)[0])
        self.verify()
        self.assertNotIn(ADDRESS,str(self.history()))
        self.tick("coordinator",report="Waiting for verification.")
        self.confirmed()

    def test_earlier_confirmation_cannot_swallow_a_second_question_in_the_same_reply(self):
        self.ask(another=True)
        second=self.f.one("SELECT event FROM org_chat_routes WHERE question=?",self.other)[0]
        self.tick("engineering",inbox_for="auxpow",inbox_question=self.check,revisit_minutes=10)
        self.verify()
        report=self.confirmed()
        both=dict(scripted.mail("coordinator","Flint leads Protocol. The address has been requested."),
                  answering=[self.check,second])
        self.tick("engineering",after=610,messages=[both])
        self.tick("coordinator",other_answer="Flint leads Protocol.",report="Waiting on the inbox.")
        self.assertEqual(self.confirmed(),report)
        answer=self.history()[-1]
        self.assertEqual(answer["answers"],[self.other])
        self.assertEqual(answer["body"],"Flint leads Protocol.")

    def test_preexisting_private_confirmation_is_reused_only_for_its_exact_question(self):
        self.ask()
        self.tick("engineering",inbox_for="auxpow",inbox_question=self.check,revisit_minutes=10)
        self.verify()
        previous=self.history()
        # Old workspaces only recorded the direct confirmation in the chat.
        self.f.update("UPDATE org_mail_handoffs SET delivered=NULL")
        self.tick("engineering",after=610,messages=[dict(scripted.mail("coordinator","Checking."),answering=[self.check])])
        self.tick("coordinator",report="Checking.")
        self.assertEqual(self.history(),previous)
        self.assertEqual(self.f.one("SELECT report FROM org_chat_routes WHERE event=?",self.check)[0],
                         self.confirmed())

    def test_private_return_does_not_allow_a_survey_or_an_unrelated_recipient(self):
        self.ask()
        self.tick("engineering",inbox_for="auxpow",inbox_question=self.check,
            messages=[scripted.mail("coordinator","Ask everyone if their inbox is active."),
                      scripted.mail("protocol",STATUS)])
        self.assertFalse(self.f.rows("SELECT 1 FROM org_events WHERE member_id='engineering' AND kind='handoff'"))
        self.verify()
        self.confirmed()

    def test_waiting_notice_cannot_complete_a_request_before_verification(self):
        self.ask()
        self.tick("engineering",inbox_for="auxpow",inbox_question=self.check,revisit_minutes=10)
        with store.database(self.f.path,write=True) as db:
            org_mailbox.receipt(db,"auxpow",self.f.now,problem="Checking again later.",waiting=True)
        self.assertIn("Checking again",self.history()[-1]["body"])
        self.tick("engineering",after=610,messages=[dict(scripted.mail("coordinator",STATUS),answering=[self.check])])
        self.tick("coordinator",report="Pending.")
        self.assertIn("queued",self.history()[-1]["body"])
        self.verify()
        self.confirmed()
