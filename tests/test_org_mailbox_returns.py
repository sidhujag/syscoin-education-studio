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

    def tick(self,actor,*,after=5,**options):
        f=self.f
        f.restart()
        self.assertTrue(f.tick(after=after,**options))
        self.assertEqual(f.sent[-1]["you"]["id"],actor)
        self.assertEqual(f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"completed")
        return f.sent[-1]

    def ask(self,*,another=False):
        self.question=self.f.ask("coordinator","Ask Mika to get an inbox for Bina and confirm the address.")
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

    def verify(self,*,after=1):
        f=self.f
        f.now+=after
        with store.database(f.path,write=True) as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                       VALUES('auxpow','email','agentmail:auxpow','example',?,'fixture',?)""",(ADDRESS,f.now))
            org_mailbox.receipt(db,"auxpow",f.now,address=ADDRESS)
        f.restart()
        with store.database(f.path,write=True) as db:
            org_mailbox.receipt(db,"auxpow",f.now,address=ADDRESS)
            if org_mailbox._receipts(db):
                self.assertFalse(db.execute("SELECT 1 FROM org_inbox_receipts").fetchone())

    def answer(self,check):
        return self.f.one("""SELECT e.body FROM org_chat_routes r LEFT JOIN org_events e
                            ON e.id=r.answer WHERE r.event=?""",check)[0]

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

    def test_linked_member_with_unused_grant_gets_a_current_status(self):
        self.verify()
        cloud_mail.configure(self.f.path,"agentmail:protocol-research",1,True,self.f.now)
        self.ask()
        self.tick("engineering",inbox_for="auxpow",inbox_question=self.check,
                  messages=[scripted.mail("coordinator","I can confirm Bina’s inbox is ready for you to use.")])
        self.assertIn("verified",self.answer(self.check))
        self.assertNotIn(ADDRESS,self.answer(self.check))
        self.tick("coordinator")
        self.confirmed()

    def test_last_grant_consumed_named_check_can_report_existing_address(self):
        self.verify()
        self.ask()
        self.tick("engineering",messages=[scripted.mail("coordinator","Bina’s inbox is ready.")])
        self.assertIn("verified",self.answer(self.check))
        self.tick("coordinator",inbox_for="auxpow")
        self.confirmed()
        self.assertFalse(self.f.rows("SELECT 1 FROM org_mail_requests"))

    def test_middle_manager_returns_on_exact_chain_before_and_after_verification(self):
        self.ask()
        self.tick("engineering",messages=[scripted.mail("protocol","Please arrange that inbox for Bina.")])
        middle=self.f.one("SELECT event FROM org_chat_routes WHERE question=?",self.check)[0]
        self.tick("protocol",messages=[scripted.mail("auxpow","Please set up your inbox for invitations.")])
        leaf=self.f.one("SELECT event FROM org_chat_routes WHERE question=?",middle)[0]
        self.tick("auxpow",email_plan="agentmail",inbox_for="self",inbox_question=leaf,
                  messages=[scripted.mail("protocol","I asked for the address.")])
        self.tick("protocol",messages=[dict(scripted.mail("engineering",STATUS),answering=[middle])])
        self.assertIn("not yet verified",self.answer(middle))
        self.verify(after=0)
        receipt=self.confirmed()
        self.tick("engineering",messages=[dict(scripted.mail("coordinator",STATUS),answering=[self.check])])
        self.assertIn("is verified",self.answer(self.check))
        self.tick("coordinator")
        self.assertEqual(self.confirmed(),receipt)
        self.assertEqual(len(self.f.rows("SELECT 1 FROM org_chat_routes WHERE answer AND report")),3)

    def test_same_second_mixed_returns_keep_the_actual_independent_result(self):
        self.ask(another=True)
        second=self.f.one("SELECT event FROM org_chat_routes WHERE question=?",self.other)[0]
        body="Flint covers Protocol at 16:40 UTC, and Bina’s inbox is pending."
        self.tick("engineering",inbox_for="auxpow",inbox_question=self.check,
                  messages=[dict(scripted.mail("coordinator",body),answering=[self.check,second])])
        self.verify(after=0)
        response=self.tick("coordinator",other_answer="Flint covers Protocol at 16:40 UTC.")
        rows={item["id"]:item["result"] for item in response["owner_followups"]}
        self.assertIn("Flint covers Protocol at 16:40 UTC",rows[self.other])
        self.assertIn("not yet verified",rows[self.question])
        self.assertIn("16:40 UTC",self.history()[-1]["body"])
        item,=[m for m in self.history() if ADDRESS in m["body"]]
        self.assertIn(self.question,item["answers"])
        self.assertEqual(self.f.one("SELECT count(*) FROM org_chat_routes WHERE answer AND report")[0],2)

    def test_same_second_sibling_cannot_borrow_the_provisioning_route(self):
        self.ask()
        self.tick("engineering",messages=[scripted.mail("protocol","Arrange the inbox for Bina."),
                                          scripted.mail("protocol","Check Bina’s inbox launch announcement.")])
        chosen,sibling=[r[0] for r in self.f.rows("SELECT event FROM org_chat_routes WHERE question=? ORDER BY event",
                                                 self.check)]
        self.tick("protocol",inbox_for="auxpow",inbox_question=chosen,revisit_minutes=10)
        self.verify(after=0)
        self.tick("protocol",after=610,messages=[dict(scripted.mail("engineering",STATUS),answering=[sibling])])
        self.assertIsNone(self.answer(sibling))
        self.assertIsNone(self.answer(chosen))
        self.confirmed()

    def test_status_alone_does_not_consume_the_unrelated_check(self):
        self.ask(another=True)
        second=self.f.one("SELECT event FROM org_chat_routes WHERE question=?",self.other)[0]
        self.tick("engineering",inbox_for="auxpow",inbox_question=self.check,
                  messages=[dict(scripted.mail("coordinator","The inbox is pending."),answering=[self.check,second])])
        self.assertIsNone(self.answer(second))
        self.assertIn("not yet verified",self.answer(self.check))

    def ask_with_meet(self):
        from studio import org_attendance
        from tests.test_org_attendance import event
        f=self.f
        visit=event("engineering",f.now)
        with store.database(f.path,write=True) as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                VALUES('engineering','email','agentmail','visit',?,'fixture',?)""",(visit.address,f.now))
            org_attendance.sync(db,{"engineering":visit},f.now)
        self.question=f.ask("coordinator","Have Mika get an inbox for Bina.")
        self.meeting=f.ask("coordinator","Ask Mika if she's on Meet.")
        self.tick("coordinator",messages=[
            dict(scripted.mail("engineering","Arrange Bina's inbox."),for_owner=self.question),
            dict(scripted.mail("engineering","Are you on Meet?"),for_owner=self.meeting)])
        self.check=f.one("SELECT event FROM org_chat_routes WHERE question=?",self.question)[0]
        self.attendance=f.one("SELECT event FROM org_chat_routes WHERE question=?",self.meeting)[0]

    def test_generated_attendance_and_inbox_both_return_after_restart(self):
        self.ask_with_meet()
        self.tick("engineering",inbox_for="auxpow",inbox_question=self.check,meet_action="none",
                  messages=[dict(scripted.mail("coordinator",STATUS),attendance_for=self.attendance,
                                 answering=[self.attendance,self.check])])
        body=self.answer(self.check)
        self.assertEqual(body,self.answer(self.attendance))
        self.assertIn("Meet status",body)
        self.assertIn("not yet verified",body)
        self.assertNotIn(ADDRESS,body)
        self.verify()
        packet=self.tick("coordinator",other_answer="Mika is ready for Meet.")
        self.assertCountEqual([q["id"] for q in packet["owner_followups"]],[self.question,self.meeting])
        report,=[m for m in self.history() if ADDRESS in m["body"]]
        self.assertCountEqual(report["answers"],[self.question,self.meeting])
        self.assertIn("Mika is ready for Meet.",report["body"])

    def combined_with_third_check(self,body):
        other=self.f.ask("coordinator","Ask Mika who covers Protocol.")
        self.tick("coordinator",messages=[scripted.mail("engineering","Who covers Protocol?")])
        self.tick("engineering",revisit_minutes=10)
        prior=self.f.one("SELECT event FROM org_chat_routes WHERE question=?",other)[0]
        self.ask_with_meet()
        self.tick("engineering",inbox_for="auxpow",inbox_question=self.check,meet_action="none",
                  messages=[dict(scripted.mail("coordinator",body),attendance_for=self.attendance,
                                 answering=[self.check,prior,self.attendance])])
        self.assertIn("Meet status",self.answer(self.attendance))
        self.assertIn("not yet verified",self.answer(self.check))
        return self.answer(prior)

    def test_two_generated_statuses_leave_unanswered_third_check_open(self):
        self.assertIsNone(self.combined_with_third_check(STATUS))

    def test_long_third_answer_cannot_truncate_the_mailbox_result(self):
        body="Protocol coverage "+"details "*140+"confirmed. "+STATUS
        self.assertLess(len(body),1200)
        self.assertIsNone(self.combined_with_third_check(body))

    def test_independent_answer_survives_both_generated_statuses(self):
        answer=self.combined_with_third_check("Flint covers Protocol. "+STATUS)
        self.assertIn("Flint covers Protocol.",answer)

    def test_attendance_selector_cannot_add_an_omitted_check(self):
        self.ask_with_meet()
        self.tick("engineering",inbox_for="auxpow",inbox_question=self.check,meet_action="none",
                  messages=[dict(scripted.mail("coordinator",STATUS),attendance_for=self.attendance,
                                 answering=[self.check])])
        self.assertIsNone(self.answer(self.attendance))
        self.assertIsNone(self.answer(self.check))
        self.verify()
        self.confirmed()

    def test_product_copy_is_not_rewritten_as_account_status(self):
        self.ask()
        body="The inbox status API returns 200. The badge copy should say ‘Bina’s inbox is ready.’"
        self.tick("engineering",messages=[scripted.mail("coordinator",body)])
        self.assertEqual(self.answer(self.check),body)
        self.assertFalse(self.f.rows("SELECT 1 FROM org_mail_requests"))

    def test_matching_sender_cannot_poll_or_forward_another_members_status(self):
        self.ask()
        self.tick("engineering",inbox_for="auxpow",inbox_question=self.check,messages=[
            scripted.mail("coordinator","Is Bina’s inbox ready?"),
            scripted.mail("coordinator","Can you check whether your inbox is ready?"),
            scripted.mail("coordinator","Flint’s inbox is ready.")])
        self.assertIsNone(self.answer(self.check))
        self.verify()
        self.confirmed()

    def test_late_reply_keeps_the_same_private_call_receipt_across_restart(self):
        from studio import cloud_voice,org_spoken
        f=self.f
        with store.database(f.path,write=True) as db:
            org_spoken.install(db)
            who=store.member(db,"coordinator")
            db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,
                          deployment,room,usage_final,dm_cursor)
                          VALUES('trial','coordinator','Studio call',?,?,?,'live',1,'local','',NULL,0)""",
                       (who["sector"],f.now,f.now+1800))
            call=db.execute("SELECT * FROM org_calls").fetchone()
            cloud_voice._remember(db,call,who,f.now,"example","Ask Mika for Bina’s inbox.","neutral",work=True)
            db.execute("UPDATE org_calls SET status='closed',finished=?",(f.now+1,))
        self.tick("coordinator",messages=[scripted.mail("engineering","Arrange an inbox for Bina.")])
        check=f.one("SELECT event FROM org_chat_routes WHERE voice IS NOT NULL")[0]
        self.tick("engineering",inbox_for="auxpow",inbox_question=check,revisit_minutes=10)
        self.verify()
        receipt=self.history()[-1]["id"]
        self.assertIn(ADDRESS,self.history()[-1]["body"])
        self.tick("engineering",after=610,messages=[dict(scripted.mail("coordinator",STATUS),answering=[check])])
        self.tick("coordinator")
        f.restart()
        with store.database(f.path) as db:
            status,=org_spoken.work_status(db,who,f.now)
        self.assertEqual(status["receipt"],receipt)
        self.assertEqual(f.one("SELECT report FROM org_chat_routes WHERE event=?",check)[0],receipt)
        self.assertEqual(len(f.rows("SELECT 1 FROM org_events WHERE body LIKE ?","%"+ADDRESS+"%")),1)
