"""One private receipt must not close an independent owner request."""
from unittest import TestCase

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from studio import org_private_records, org_store as store
from tests import test_cloud_infer as worker, test_cloud_provider as http, test_org_attendance as meet
from tests.test_cloud_context import content
from tests.test_org_access import search
from tests.test_org_personal import MEMO
from tests.test_org_personal_worker import save
from tests.test_org_private_notes import LABEL, SAVE, TEXT, edit


def records():
    return org_private_records.Records(AESGCM(AESGCM.generate_key(bit_length=256)),namespace="delivery")


class PrivateDelivery(TestCase):
    def setUp(self):
        w=self.w=worker.PrivateInference()
        self.addCleanup(w.doCleanups)
        w.setUp()
        w.swarm.org_private_records=self.records=records()
        w.replies=[]

    def db(self):
        return store.database(self.w.path,write=True)

    def ask(self,text):
        with self.db() as db:
            return store.event(db,self.w.f.now,"owner","message","Request",text,peer="coordinator",notify=True)

    def reply(self,lookup="",**fields):
        if lookup:
            self.w.replies.append(search(lookup))
        self.w.replies.append(http.response(dict(worker.END,**fields)))
        turns=self.w.send(budget=12,urgent=False)
        self.assertTrue(all(t["status"]=="completed" for t in turns),turns)
        self.assertEqual(len(self.w.replies),len(self.w.wire()))

    def independent(self,source,question,receipt):
        self.w.f.now+=5
        store.init(self.w.path,self.w.f.now)
        with self.db() as db:
            self.assertEqual([x[0] for x in db.execute("SELECT id FROM org_events WHERE unread AND peer_id='coordinator'")],[question])
            message,body=db.execute("""SELECT a.message,e.body FROM org_chat_answers a
                                       JOIN org_events e ON e.id=a.report""").fetchone()
            self.assertEqual(message,source)
            self.assertIn(receipt,body)
            self.assertNotIn("Juniper",body)
            self.assertFalse(db.execute("SELECT 1 FROM org_private_exchanges WHERE event=?",(question,)).fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE body LIKE '%Juniper%'").fetchone())
        self.reply(report="Friday at ten.")
        packet=content(self.w.wire()[-1])
        self.assertEqual([m["id"] for m in packet["messages"]],[question])
        self.assertNotIn("Juniper",str(packet))
        self.assertNotIn(MEMO["identifier"],str(packet))
        with self.db() as db:
            self.assertEqual([tuple(r) for r in db.execute("""SELECT a.message,e.body FROM org_chat_answers a
                JOIN org_events e ON e.id=a.report ORDER BY a.report""")],[(source,body),(question,"Friday at ten.")])
            self.assertGreater(db.execute("SELECT next_at FROM org_minds WHERE id='coordinator'").fetchone()[0],self.w.f.now)

    def test_note_first(self):
        source=self.ask("Save a private note. "+TEXT)
        question=self.ask("When is the demo?")
        self.reply(private_question=source,private_note=SAVE,report=TEXT,other_answer=TEXT,memory=TEXT)
        with self.db() as db:
            self.assertEqual(self.records.count(db,"coordinator"),1)
        self.independent(source,question,"Saved")

    def test_missing_label_cannot_answer_a_separate_dm(self):
        question=self.ask("When is the demo?")
        source=self.ask("Do you have that private map?")
        self.reply("@private:label:Winter map",private_question=source,report=TEXT,memory=TEXT)
        self.independent(source,question,"couldn't find")

    def test_rename_during_lookup_invalidates_only_the_missing_receipt(self):
        with self.db() as db:
            self.records.put_note(db,"coordinator","map",0,LABEL,TEXT)
        self.ask("Is Winter map saved?")
        def rename(step):
            if step==2:
                with self.db() as db:
                    self.records.put_note(db,"coordinator","map",1,"Winter map",TEXT)
        self.w.after=rename
        self.w.replies=[search("@private:label:Winter map"),http.response(dict(worker.END,report=TEXT))]
        self.assertEqual(self.w.send(budget=12,urgent=False)[-1]["status"],"interrupted")
        with self.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers").fetchone())

    def test_superseded_revision_cannot_answer_a_separate_dm(self):
        with self.db() as db:
            self.records.put_note(db,"coordinator","map",0,LABEL,"First plan.")
            self.records.put_note(db,"coordinator","map",1,LABEL,TEXT)
        question=self.ask("When is the demo?")
        source=self.ask("Check the previous note.")
        self.reply("@private:map:1",private_question=source,report=TEXT,memory=TEXT)
        self.independent(source,question,"couldn't find")

    def test_checked_generated_inbox_can_be_quoted_but_does_not_disable_other_screening(self):
        from studio import cloud_mail
        address="astervenn-3c88e2249715f4b4c0ba@botsinbox.com"
        cloud_mail.configure(self.w.path,"botsinbox",1,True,self.w.f.now,links=[
            dict(member_id="coordinator",name="Aster Venn",address=address,account_id="example-id")])
        self.ask("What's your email?")
        self.reply("@accounts",report="Use "+address+".")
        self.w.f.now+=5
        self.ask("Please repeat it.")
        self.reply("@accounts",report="Use "+address+" or 12345678.")
        with self.db() as db:
            replies=[r[0] for r in db.execute("""SELECT e.body FROM org_chat_answers a
                JOIN org_events e ON e.id=a.report ORDER BY a.report""")]
        self.assertEqual(replies[0],"Use "+address+".")
        self.assertNotIn("12345678",replies[1])

    def test_private_account_edit_does_not_trigger_mailbox_escalation(self):
        from studio import cloud_mail
        cloud_mail.configure(self.w.path,"botsinbox:coordinator",1,True,self.w.f.now)
        self.ask("Remember my design label. Defer setup.")
        self.reply(email_plan="defer",personal_account=MEMO)
        with self.db() as db:
            self.assertEqual(db.execute("SELECT plan FROM org_enrollment WHERE member_id='coordinator'").fetchone()[0],"")

    def check_local_plan(self,lookup,plan,instruction,expected):
        from studio import cloud_mail, org_inboxes
        cloud_mail.configure(self.w.path,"botsinbox:coordinator",1,True,self.w.f.now)
        q=self.ask("Check the account information. "+instruction)
        self.reply(lookup,email_plan=plan,report="I checked. "+instruction)
        store.init(self.w.path,self.w.f.now+5)
        with self.db() as db:
            status=org_inboxes._email_state(db,"coordinator")
            self.assertEqual((status["state"],status["asked"]),expected)
            self.assertFalse(db.execute("SELECT 1 FROM org_mail_requests").fetchone())
            body,=db.execute("""SELECT e.body FROM org_chat_answers a JOIN org_events e
                ON a.report=e.id WHERE a.message=?""",(q,)).fetchone()
            return body

    def test_private_lookup_records_manager_help_but_cannot_provision(self):
        self.check_local_plan("@accounts","manager","Ask for setup help.",("needs_manager",1))

    def test_missing_note_and_local_setup_choice_both_reach_owner(self):
        body=self.check_local_plan("@private:label:Missing","defer","Wait to set up email.",("deferred",0))
        self.assertIn("couldn't find",body)
        self.assertIn("deferred",body)

    def test_private_lookup_does_not_report_an_unsubmitted_provider_request(self):
        body=self.check_local_plan("@accounts","botsinbox","I ordered a new inbox.",("choosing",0))
        self.assertIn("No new inbox",body)
        self.assertNotIn("I ordered",body)

    def test_a_separate_setup_instruction_waits_for_its_own_turn(self):
        from studio import cloud_mail, org_inboxes
        cloud_mail.configure(self.w.path,"botsinbox:coordinator",1,True,self.w.f.now)
        q=self.ask("List your personal accounts.")
        second=self.ask("Ask for help setting up email.")
        self.reply("@accounts",email_plan="manager",private_question=q,report="I requested help.")
        with self.db() as db:
            self.assertEqual(org_inboxes._email_state(db,"coordinator")["state"],"choosing")
            body=db.execute("""SELECT e.body FROM org_chat_answers a JOIN org_events e
                ON e.id=a.report WHERE a.message=?""",(q,)).fetchone()[0]
            self.assertNotIn("I requested help",body)
            self.assertIn("no saved accounts",body)
            self.assertIn("unchanged",body)
            self.assertTrue(db.execute("SELECT unread FROM org_events WHERE id=?",(second,)).fetchone()[0])
        self.w.f.now+=5
        self.reply(email_plan="manager",report="I requested help.")
        with self.db() as db:
            self.assertEqual(org_inboxes._email_state(db,"coordinator")["asked"],1)

    def test_missing_account_answer_is_scoped_to_its_question_while_setup_waits(self):
        from studio import cloud_mail
        self.ask("Remember my design email.")
        self.reply(personal_account=MEMO)
        self.w.f.now+=5
        cloud_mail.configure(self.w.path,"botsinbox:coordinator",1,True,self.w.f.now)
        q=self.ask("Do you have a saved Reddit handle?")
        second=self.ask("What is the X handle?")
        self.reply("@accounts",email_plan="defer",private_question=q,
                   report="I don't have a saved Reddit handle. I deferred setup.")
        store.init(self.w.path,self.w.f.now+5)
        with self.db() as db:
            body=db.execute("""SELECT e.body FROM org_chat_answers a JOIN org_events e
                ON e.id=a.report WHERE a.message=?""",(q,)).fetchone()[0]
            self.assertIn("no saved account for Reddit",body)
            self.assertNotIn("X",body)
            self.assertNotIn("deferred",body)
            self.assertNotIn(MEMO["identifier"],body)
            self.assertTrue(db.execute("SELECT unread FROM org_events WHERE id=?",(second,)).fetchone()[0])
            self.assertFalse(db.execute("SELECT 1 FROM org_mail_requests").fetchone())

    def check_matching_handles(self,question):
        from studio import cloud_mail
        with self.db() as db:
            for channel,identifier,label in (("x","help","Support"),("x","Demo","Social"),
                                             ("reddit","Demo","Forum")):
                self.assertIn("Saved",save(db,"coordinator",self.w.f.now,
                    dict(MEMO,channel=channel,identifier=identifier,label=label)))
        cloud_mail.configure(self.w.path,"botsinbox:coordinator",1,True,self.w.f.now)
        q=self.ask(question)
        self.ask("What's the X handle?")
        self.reply("@accounts",email_plan="manager",private_question=q,
                   report="I remember @Demo. I asked for help.")
        with self.db() as db:
            body=db.execute("""SELECT e.body FROM org_chat_answers a JOIN org_events e
                ON e.id=a.report WHERE a.message=?""",(q,)).fetchone()[0]
            self.assertIn("Forum (remembered) · @Demo",body)
            self.assertNotIn("Support",body)
            self.assertNotIn("Social",body)
            self.assertNotIn("asked for help",body)

    def test_account_reply_uses_only_the_requested_service_for_matching_handles(self):
        self.check_matching_handles("Which Reddit handle did you save?")

    def test_service_can_come_before_the_request(self):
        self.check_matching_handles("For Reddit, which handle did you save?")

    def test_specific_service_takes_precedence_over_the_word_accounts(self):
        self.check_matching_handles("Which of your accounts is the Reddit account?")

    def test_held_setup_retains_requested_account_without_uncommitted_prose(self):
        from studio import cloud_mail
        self.ask("Remember my design email.")
        self.reply(personal_account=MEMO)
        self.w.f.now+=5
        cloud_mail.configure(self.w.path,"botsinbox:coordinator",1,True,self.w.f.now)
        q=self.ask("What is the design address? Can you also set up your inbox?")
        self.ask("When is the workshop?")
        self.reply("@accounts",email_plan="botsinbox",private_question=q,
                   report="I ordered a mailbox. Design is "+MEMO["identifier"]+".")
        with self.db() as db:
            body=db.execute("""SELECT e.body FROM org_chat_answers a JOIN org_events e
                ON e.id=a.report WHERE a.message=?""",(q,)).fetchone()[0]
            self.assertIn(MEMO["identifier"],body)
            self.assertIn("remembered",body)
            self.assertNotIn("I ordered",body)
            self.assertFalse(db.execute("SELECT 1 FROM org_mail_requests").fetchone())

    def test_held_setup_retains_a_tag_but_does_not_expand_partial_matches(self):
        from studio import cloud_mail
        for name in ("@rose_fi","@rose","@design"):
            self.ask("Remember the design profile.")
            self.reply(personal_account=dict(MEMO,channel="x",identifier=name))
            self.w.f.now+=5
        cloud_mail.configure(self.w.path,"botsinbox:coordinator",1,True,self.w.f.now)
        q=self.ask("Which X handle should I use? Can you also set up email?")
        self.ask("When is the demo?")
        self.reply("@accounts",email_plan="manager",private_question=q,
                   report="I asked for help. Try @rose_fi. Contact design@example.invalid.")
        with self.db() as db:
            body=db.execute("""SELECT e.body FROM org_chat_answers a JOIN org_events e
                ON e.id=a.report WHERE a.message=?""",(q,)).fetchone()[0]
            self.assertIn("@rose_fi",body)
            self.assertEqual(body.count("remembered"),1)
            self.assertNotIn("I asked for help",body)

    def test_lookup_without_edit(self):
        with self.db() as db:
            self.records.put_note(db,"coordinator","note",0,LABEL,TEXT)
        question=self.ask("When is the demo?")
        source=self.ask("Look up my private weekend note.")
        self.reply("@private:note:1",private_question=source,report=TEXT,other_answer=TEXT,memory=TEXT)
        self.assertIn("Juniper",str(self.w.wire()[-1]["input"]))
        self.independent(source,question,"out of chat")

    def test_note_edit(self):
        with self.db() as db:
            self.records.put_note(db,"coordinator","note",0,LABEL,"The original plan.")
        question=self.ask("When is the demo?")
        source=self.ask("Change my private note to "+TEXT)
        self.reply("@private:note:1",private_question=source,private_note=edit(dict(slot="note",revision=1)))
        self.independent(source,question,"Updated")

    def test_label_second(self):
        question=self.ask("When is the demo?")
        source=self.ask("Remember this public account label "+MEMO["identifier"])
        self.reply(private_question=source,personal_account=MEMO,other_answer="Friday at ten.")
        self.independent(source,question,"unverified")

    def test_account_lookup(self):
        with self.db() as db:
            save(db,"coordinator",self.w.f.now)
        source=self.ask("Which address is under Design?")
        question=self.ask("When is the demo?")
        self.reply("@accounts",private_question=source,report=MEMO["identifier"])
        self.independent(source,question,MEMO["identifier"])

    def test_edit_account(self):
        with self.db() as db:
            save(db,"coordinator",self.w.f.now)
        source=self.ask("Rename the Design label to Studio.")
        question=self.ask("When is the demo?")
        self.reply("@accounts",private_question=source,
                   personal_account=dict(MEMO,id=1,revision=1,action="revise",label="Studio"))
        with self.db() as db:
            self.assertEqual(tuple(db.execute("SELECT label,revision FROM org_personal_accounts").fetchone()),("Studio",2))
        self.independent(source,question,"unverified")

    def test_separate_note_and_account_requests_each_get_one_receipt(self):
        account=self.ask("Remember "+MEMO["identifier"])
        note=self.ask("Save a private note. "+TEXT)
        self.reply(private_question=note,private_note=SAVE)
        self.w.f.now+=5
        store.init(self.w.path,self.w.f.now)
        self.reply(personal_account=MEMO)
        self.assertNotIn("Juniper",str(content(self.w.wire()[-1])))
        with self.db() as db:
            rows=db.execute("""SELECT a.message,e.kind FROM org_chat_answers a JOIN org_events e
                              ON e.id=a.report ORDER BY e.id""")
            self.assertEqual([tuple(r) for r in rows],[(note,"private_note"),(account,"personal_account")])
            self.assertEqual(self.records.count(db,"coordinator"),1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_personal_accounts").fetchone()[0],1)

    def test_ordinary_question_batch_still_takes_one_turn(self):
        one=self.ask("When is the demo?")
        two=self.ask("Which room?")
        self.reply(private_question=0,report="Friday at ten, in the orchard room.")
        with self.db() as db:
            rows=db.execute("SELECT report,message FROM org_chat_answers ORDER BY message").fetchall()
            self.assertEqual([r[1] for r in rows],[one,two])
            self.assertEqual(rows[0][0],rows[1][0])
            self.assertGreater(db.execute("SELECT next_at FROM org_minds WHERE id='coordinator'").fetchone()[0],self.w.f.now)

    def test_dual_action_is_refused(self):
        source=self.ask("Save my private note and remember the account.")
        question=self.ask("When is the demo?")
        self.reply(private_question=source,private_note=SAVE,personal_account=MEMO,other_answer=TEXT)
        with self.db() as db:
            self.assertEqual(self.records.count(db,"coordinator"),0)
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_personal_accounts'").fetchone())
        self.independent(source,question,"separately")

    def test_new_question_during_one_private_reply(self):
        source=self.ask("Save the private note.")
        later=[]
        self.w.after=lambda n:later.append(self.ask("When is the demo?")) if n==1 else None
        self.reply(private_note=SAVE)
        self.independent(source,later[0],"Saved")

    def test_unbound_change_preserves_both_messages(self):
        first=self.ask("When is the demo?")
        second=self.ask("Save my private note.")
        self.reply(private_question=0,private_note=SAVE,other_answer=TEXT)
        with self.db() as db:
            self.assertEqual(self.records.count(db,"coordinator"),0)
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers").fetchone())
            self.assertEqual([r[0] for r in db.execute("SELECT id FROM org_events WHERE unread ORDER BY id")],[first,second])
            self.assertGreater(db.execute("SELECT next_at FROM org_minds WHERE id='coordinator'").fetchone()[0],self.w.f.now)


class PrivateMeet(TestCase):
    def test_explicit_leave_and_note_and_an_independent_question(self):
        a=meet.Attendance()
        self.addCleanup(a.doCleanups)
        a.setUp()
        a.join(meet.PEER)
        f=a.f
        f.swarm.org_private_records=records()
        private=f.ask(meet.PEER,"Save my private plan.")
        leave=f.ask(meet.PEER,"Leave the Meet now.")
        later=f.ask(meet.PEER,"When is the demo?")
        self.assertTrue(f.tick(private_question=private,private_note=SAVE,meet_action="leave",
                               meet_request=leave,meet_status=False,other_answer=TEXT))
        self.assertEqual(a.view(meet.PEER)["state"],"leaving")
        self.assertEqual([r[0] for r in f.rows("SELECT id FROM org_events WHERE unread AND peer_id=?",meet.PEER)],[later])
        rows=f.rows("SELECT a.message,e.kind,e.body FROM org_chat_answers a JOIN org_events e ON e.id=a.report")
        self.assertEqual({k:kind for k,kind,_ in rows},{leave:"progress",private:"private_note"})
        self.assertFalse(any("Juniper" in body for _,_,body in rows))

    def test_status_without_an_id_cannot_claim_an_unrelated_dm(self):
        a=meet.Attendance()
        self.addCleanup(a.doCleanups)
        a.setUp()
        a.join(meet.PEER)
        f=a.f
        private=f.ask(meet.PEER,"Remember my account label and confirm attendance.")
        later=f.ask(meet.PEER,"When is the demo?")
        self.assertTrue(f.tick(private_question=private,personal_account=MEMO,meet_action="none",
                               meet_request=0,meet_status=True))
        self.assertEqual(f.one("SELECT message FROM org_chat_answers")[0],private)
        self.assertEqual(f.one("SELECT id FROM org_events WHERE unread AND peer_id=?",meet.PEER)[0],later)
