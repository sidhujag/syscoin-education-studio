"""Owner questions paired with private account actions. Synthetic SQLite and fake transports."""
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_correspondence, cloud_mail, org_attendance, org_outbound
from studio import org_decisions, org_sessions, org_store as store
from tests import test_signup_returns as signup, test_org_correspondence as outbound
from tests.test_org_attendance import event
from tests.test_org_paired_answers import TASK
from tests.test_org_runtime import mail

MEMBER="engineering"
TARGET=signup.ACTOR
REQUEST="Register the approved RPC inbox."
DEMO="The demo begins at 4:20."
QUESTION="Should the workshop be on Wednesday?"


class PairedMail(TestCase):
    def setUp(self):
        self.t=signup.SignupReturns()
        self.addCleanup(self.t.doCleanups)
        self.t.setUp()
        self.f=self.t.f
        with self.db() as db:
            org_decisions.configure(db,self.f.now,dict(enabled=True))

    def db(self):
        return store.database(self.f.path,write=True)

    def ask(self,body):
        return self.f.owner_action("message",member_id=MEMBER,body=body)["event_id"]

    def answers(self,*requests):
        self.t.restart()
        history=self.t.history(MEMBER)
        return [i["body"] for i in history if sorted(i["answers"])==sorted(requests)]

    def task(self,kind,**fields):
        self.t.restart()
        f=self.f
        f.swarm.org_cloud_engineering=True
        model=f.swarm.org_api_model
        with self.db() as db:
            org_sessions.configure(db,f.now,dict(revision=0,daily=100,model=model,key_revision=1,
                confirm_spend=True),model=model,key_revision=1)
        self.assertTrue(f.tick(task=dict(TASK,kind=kind,cents=101),**fields))

    def test_declining_both_offers_keeps_other_answer_and_later_arrival_unread(self):
        first=self.ask(REQUEST)
        side=self.ask("When is the demo?")
        late=[]
        self.task("",signup="",signup_question=0,other_answer=DEMO,report="I declined the signup.",
                  during=lambda:late.append(self.ask("Who is the presenter?")))
        self.assertEqual(self.answers(first,side),["I declined the signup.\n\n"+DEMO])
        self.assertEqual(self.f.one("SELECT unread FROM org_events WHERE id=?",late[0])[0],1)
        self.assertEqual(self.t.state(),"allowed")
        self.assertFalse(self.t.dispatch())

    def test_refused_review_leaves_signup_unsent_and_private_answer_separate(self):
        first=self.ask(REQUEST+" Also start a review.")
        side=self.ask("When is the demo?")
        self.task("review",signup=TARGET,signup_question=first,other_answer=DEMO)
        body,=self.answers(first)
        self.assertIn("No task started.",body)
        self.assertIn("No registration was queued.",body)
        self.assertEqual(self.answers(side),[DEMO])
        self.assertFalse(self.f.rows("SELECT 1 FROM org_sessions"))
        self.assertFalse(self.t.dispatch())

    def test_revoked_signup_and_suppressed_handoff_keep_the_decision_private(self):
        first=self.ask(REQUEST)
        side=self.ask("Ask Protocol about the build and Aster about Wednesday. When is the demo?")
        revoke=self.t.h.form("revoke")
        self.t.turn(MEMBER,signup=TARGET,signup_question=first,signal="delegate",report=QUESTION,
            other_answer=DEMO,messages=[dict(mail("protocol","Check the demo build."),for_owner=side)],
            during=lambda:self.t.h.route(revoke))
        body,=self.answers(first)
        self.assertIn("Registration held.",body)
        self.assertNotIn(DEMO,body)
        separate,=self.answers(side)
        self.assertIn("did not send",separate)
        self.assertEqual(separate.count(DEMO),1)
        self.assertFalse(self.f.rows("SELECT 1 FROM org_events WHERE kind='handoff'"))
        self.t.turn("coordinator",team_decision=dict(action="resolve",body="Wednesday works."))
        packet=self.f.sent[-1]
        self.assertEqual(packet["decision_request"]["body"],"Registration held.\n\n"+QUESTION)
        self.assertNotIn(DEMO,str(packet))
        self.assertNotIn("did not send",str(packet))
        self.assertFalse(self.t.dispatch())
        self.assertFalse(self.t.adapter.events)

    def test_queued_signup_never_publishes_a_premature_claim_as_a_decision(self):
        first=self.ask(REQUEST)
        second=self.ask("Ask Aster about Wednesday. When is the demo?")
        claim="Registration is verified."
        self.t.turn(MEMBER,signup=TARGET,signup_question=first,signal="delegate",
                    title=claim,report=claim+" "+QUESTION,other_answer=DEMO)
        body,=self.answers(first)
        self.assertIn("registration queued",body)
        self.assertIn("held the decision",body)
        self.assertEqual(self.answers(second),[DEMO])
        self.assertEqual(self.t.state(),"queued")
        self.assertFalse(self.t.adapter.events)
        self.assertFalse(self.f.rows("SELECT 1 FROM org_decision_queue"))
        self.assertFalse(self.f.rows("SELECT 1 FROM org_events WHERE title=? OR instr(body,?)",claim,claim))

    def test_independent_question_survives_without_the_queued_registration_claim(self):
        first=self.ask(REQUEST)
        second=self.ask("Ask Aster about Wednesday. When is the demo?")
        self.t.turn(MEMBER,signup=TARGET,signup_question=first,signal="delegate",
            title="Registration is verified.",report=QUESTION,other_answer=DEMO)
        self.assertEqual(self.answers(second),[DEMO])
        self.assertIn("registration queued",self.answers(first)[0])
        self.t.turn("coordinator",team_decision=dict(action="resolve",body="Wednesday works."))
        packet=self.f.sent[-1]
        self.assertEqual(packet["decision_request"]["body"],QUESTION)
        self.assertIn("queued, unverified",packet["decision_request"]["title"])
        self.assertNotIn("Registration is verified.",str(packet))
        self.assertNotIn(DEMO,str(packet))

    def mailbox(self):
        case=outbound.Correspondence()
        self.transport=outbound.Transport()
        self.enterContext(patch.object(org_outbound,"send",self.transport.send))
        self.enterContext(patch.object(cloud_mail,"_key",return_value=object()))
        with self.db() as db:
            slot="agentmail:"+MEMBER
            db.execute("INSERT INTO org_mail_pool VALUES(?,4,1,0)",(slot,))
            case.account(db,MEMBER,MEMBER+"@example.invalid")
            db.execute("UPDATE org_accounts SET provider=?,key_ref=? WHERE member_id=?",(slot,slot,MEMBER))
            case.inbound(db,1,actor=MEMBER)
            case.issue(db,actor=MEMBER)
            return case.select(db,actor=MEMBER)[1]["correspondence"]

    def invitation(self):
        reply=self.mailbox()
        with self.db() as db:
            org_attendance.sync(db,{MEMBER:event(MEMBER,self.f.now)},self.f.now)
        return reply

    def test_refused_review_routes_each_notice_to_its_own_question(self):
        reply=self.mailbox()
        email=self.ask("Reply to the inquiry. When is the demo?")
        register=self.ask(REQUEST+" Launch a review.")
        self.task("review",signup=TARGET,signup_question=register,correspondence=reply,email_question=email,
                  signal="delegate",report=QUESTION,other_answer=DEMO,other_answer_for=email)
        body,=self.answers(register)
        self.assertIn("No task started.",body)
        self.assertIn("No registration was queued.",body)
        self.assertNotIn("email",body)
        self.assertEqual(self.answers(email),["No email was queued.\n\n"+DEMO])
        self.assertEqual(self.t.state(),"allowed")
        self.assertFalse(self.t.dispatch())
        self.assertFalse(cloud_correspondence.tick(self.t.h.service,clock=lambda:self.f.now))
        self.assertFalse(self.t.adapter.events or self.transport.posts)

    def test_independent_signup_keeps_refused_review_on_email_question(self):
        reply=self.mailbox()
        email=self.ask("Reply to the inquiry and launch a review. When is the demo?")
        other=self.ask("Who is presenting?")
        self.task("review",signup=TARGET,signup_question=0,correspondence=reply,email_question=email,
                  signal="delegate",report=QUESTION,other_answer=DEMO,other_answer_for=email)
        body,=self.answers(email)
        self.assertIn("No task started.",body)
        self.assertIn("No email was queued.",body)
        self.assertNotIn("registration",body)
        self.assertEqual(body.count(DEMO),1)
        self.assertEqual([m["id"] for m in self.t.history(MEMBER) if m["unread"]],[other])
        self.assertFalse(self.t.adapter.events or self.transport.posts)

    def _independent_review(self,*,register=True,email=True,meet=False):
        reply=self.invitation() if meet else self.mailbox()
        question=self.ask("Launch the review. When is the demo?"+(" Are you in Meet?" if meet else ""))
        other=self.ask("Who is presenting?")
        status=dict(meet_action="none",meet_status=True,meet_request=question) if meet else {}
        self.task("review",signup=TARGET if register else "",signup_question=0,
                  correspondence=reply if email else None,email_question=0,
                  signal="delegate",report=QUESTION,other_answer=DEMO,other_answer_for=question,**status)
        body,=self.answers(question)
        self.assertEqual(body.count("No task started."),1)
        self.assertEqual(body.count(DEMO),1)
        self.assertEqual(body.count("Meet status"),int(meet))
        self.assertNotIn("queued",body)
        self.assertEqual([m["id"] for m in self.t.history(MEMBER) if m["unread"]],[other])
        decision=self.f.one("SELECT body FROM org_events WHERE id IN (SELECT event_id FROM org_decision_queue)")[0]
        self.assertIn("No task started.",decision)
        self.assertIn(QUESTION,decision)
        self.assertNotIn(DEMO,decision)
        self.assertFalse(self.t.dispatch())
        self.assertFalse(cloud_correspondence.tick(self.t.h.service,clock=lambda:self.f.now))
        self.assertFalse(self.t.adapter.events or self.transport.posts)

    def test_refusal_follows_explicit_answer_when_both_account_actions_are_independent(self):
        self._independent_review()

    def test_refusal_follows_explicit_answer_with_independent_registration(self):
        self._independent_review(email=False)

    def test_refusal_follows_explicit_answer_with_independent_email(self):
        self._independent_review(register=False)

    def test_declining_both_offers_keeps_unrelated_questions_unread_after_refusal(self):
        self._independent_review(register=False,email=False)

    def test_refusal_and_meet_status_share_the_explicit_answer(self):
        self._independent_review(meet=True)

    def test_refusal_of_combined_request_preserves_all_three_notices(self):
        reply=self.invitation()
        both=self.ask(REQUEST+" Reply to the inquiry and launch a review. Are you in the Meet?")
        other=self.ask("When is the demo?")
        self.task("review",signup=TARGET,signup_question=both,correspondence=reply,email_question=both,
                  meet_action="none",meet_status=True,meet_request=both,other_answer=DEMO,other_answer_for=other)
        body,=self.answers(both)
        for text in ("Meet status","No task started.","No registration was queued.","No email was queued."):
            self.assertEqual(body.count(text),1)
        self.assertEqual(self.answers(other),[DEMO])

    def test_independent_email_stays_off_registration_and_private_answer(self):
        reply=self.mailbox()
        register=self.ask(REQUEST)
        other=self.ask("When is the demo?")
        self.t.turn(MEMBER,signup=TARGET,signup_question=register,correspondence=reply,email_question=0,
                    other_answer=DEMO,other_answer_for=other)
        body,=self.answers(register)
        self.assertIn("registration queued",body)
        self.assertNotIn("Email #",body)
        self.assertEqual(self.answers(other),[DEMO])
        self.assertEqual(self.f.one("SELECT status FROM org_mail_outbox")[0],"queued")
        self.assertTrue(cloud_correspondence.tick(self.t.h.service,clock=lambda:self.f.now))
        self.t.restart()
        self.assertFalse(cloud_correspondence.tick(self.t.h.service,clock=lambda:self.f.now))
        self.assertEqual(len(self.transport.posts),1)
        self.assertNotIn(DEMO,str(self.transport.posts))

    def test_zero_answer_selector_does_not_consume_an_unanswered_question(self):
        reply=self.mailbox()
        email=self.ask("Reply to the inquiry.")
        other=self.ask("When is the demo?")
        self.t.turn(MEMBER,signup="",signup_question=0,correspondence=reply,email_question=email,
                    other_answer=DEMO,other_answer_for=0)
        body,=self.answers(email)
        self.assertNotIn(DEMO,body)
        self.assertFalse(self.answers(other))
        self.assertEqual([m["id"] for m in self.t.history(MEMBER) if m["unread"]],[other])

    def test_leave_does_not_steal_a_separate_answer_or_buy_a_replay(self):
        self.invitation()
        register=self.ask(REQUEST)
        meeting=self.ask("Leave this Meet.")
        other=self.ask("When is the demo?")
        self.t.turn(MEMBER,signup=TARGET,signup_question=register,meet_action="leave",
                    meet_request=meeting,other_answer=DEMO)
        self.assertEqual(self.answers(other),[DEMO])
        leave,=self.answers(meeting)
        self.assertIn("stay out",leave)
        self.assertNotIn(DEMO,leave)
        self.f.tick(after=5)  # An unrelated member may still have a turn.
        self.assertEqual(self.f.one("SELECT sum(charged) FROM org_turns WHERE member_id=?",MEMBER)[0],1)
        self.assertFalse(any(m["id"]==other for call in self.f.sent[1:] for m in call["messages"]))

    def test_status_does_not_settle_a_question_with_no_answer(self):
        reply=self.invitation()
        other=self.ask("When is the demo?")
        meeting=self.ask("Are you in the Meet?")
        email=self.ask("Answer the release inquiry.")
        register=self.ask(REQUEST)
        self.t.turn(MEMBER,signup=TARGET,signup_question=register,correspondence=reply,email_question=email,
                    meet_action="none",meet_status=True,meet_request=meeting,other_answer="",other_answer_for=0)
        self.assertIn("Meet status",self.answers(meeting)[0])
        self.assertIn("Delivery is unconfirmed",self.answers(email)[0])
        self.assertFalse(any(other in m["answers"] for m in self.t.history(MEMBER)))
        self.t.turn(MEMBER,report=DEMO,meet_action="none")
        self.assertEqual([m["id"] for m in self.f.sent[-1]["messages"]],[other])
        self.assertEqual(self.answers(other),[DEMO])

    def test_answer_ids_keep_email_and_combined_meet_apart_from_untouched_dm(self):
        reply=self.invitation()
        register=self.ask(REQUEST)
        email=self.ask("Answer the release inquiry.")
        other=self.ask("Who will present?")
        meeting=self.ask("Leave Meet. When is the demo?")
        self.t.turn(MEMBER,signup=TARGET,signup_question=register,correspondence=reply,email_question=email,
                    meet_action="leave",meet_request=meeting,other_answer=DEMO,other_answer_for=meeting)
        fields=self.f.request.call_args.args[3]["properties"]
        for name in ("email_question","other_answer_for"):
            self.assertEqual(set(fields[name]["enum"]),{0,register,email,other,meeting})
        body,=self.answers(meeting)
        self.assertIn("stay out",body)
        self.assertIn(DEMO,body)
        self.assertNotIn(DEMO,self.answers(email)[0])
        self.assertEqual([m["id"] for m in self.t.history(MEMBER) if m["unread"]],[other])

    def test_private_answer_and_failed_handoff_stay_separate_from_status(self):
        self.invitation()
        register=self.ask(REQUEST)
        meeting=self.ask("Are you in the Meet?")
        other=self.ask("Ask Aster about Wednesday and tell me the demo time.")
        contact=self.ask("Ask Protocol who will present.")
        self.t.turn(MEMBER,signup=TARGET,signup_question=register,meet_action="none",meet_status=True,
            meet_request=meeting,other_answer=DEMO,signal="delegate",report=QUESTION,
            messages=[dict(mail("protocol","Who is presenting?"),for_owner=contact)])
        self.assertEqual(self.answers(other),[DEMO])
        self.assertIn("did not send",self.answers(contact)[0])
        self.assertNotIn(DEMO,self.answers(meeting)[0])
        self.assertFalse(self.f.rows("SELECT 1 FROM org_events WHERE kind='handoff'"))
        self.assertEqual(self.f.one("SELECT body FROM org_events WHERE kind='delegate'")[0],QUESTION)
        self.assertFalse([m for m in self.t.history(MEMBER) if m["unread"]])

    def test_explicit_shared_action_source_and_separate_answer_survive_restart(self):
        reply=self.invitation()
        both=self.ask("Leave the Meet and answer the release inquiry.")
        other=self.ask("When is the demo?")
        register=self.ask(REQUEST)
        self.t.turn(MEMBER,signup=TARGET,signup_question=register,correspondence=reply,email_question=both,
            meet_action="leave",meet_request=both,other_answer_for=other,other_answer=DEMO)
        body,=self.answers(both)
        self.assertIn("stay out",body)
        self.assertIn("Delivery is unconfirmed",body)
        self.assertNotIn(DEMO,body)
        self.assertEqual(self.answers(other),[DEMO])
        self.assertNotIn("Email #",self.answers(register)[0])
        self.assertFalse(self.t.adapter.events or self.transport.posts)

    def test_three_private_questions_get_three_distinct_outcomes_across_restart(self):
        reply=self.mailbox()
        with self.db() as db:
            org_attendance.sync(db,{MEMBER:event(MEMBER,self.f.now)},self.f.now)
        email=self.ask("Reply to the release inquiry.")
        meeting=self.ask("Leave the Meet. When is the demo?")
        register=self.ask(REQUEST)
        self.t.turn(MEMBER,signup=TARGET,signup_question=register,correspondence=reply,
                    meet_request=meeting,meet_action="leave",meet_status=False,other_answer=DEMO)
        body,=self.answers(meeting)
        self.assertEqual(body.count("stay out"),1)
        self.assertEqual(body.count(DEMO),1)
        self.assertNotIn("queued",body)
        mail_body,=self.answers(email)
        self.assertIn("Delivery is unconfirmed",mail_body)
        self.assertNotIn("registration",mail_body)
        self.assertNotIn(DEMO,mail_body)
        notice,=self.answers(register)
        self.assertIn("registration queued",notice)
        self.assertNotIn("Email #",notice)
        self.assertNotIn("Meet",notice)
        def tick():
            return cloud_correspondence.tick(self.t.h.service,clock=lambda:self.f.now)
        self.assertTrue(tick())
        self.assertTrue(self.t.dispatch((409,{})))
        self.t.restart()
        self.assertFalse(tick())
        self.assertFalse(self.t.dispatch())
        self.assertEqual((len(self.transport.posts),self.t.adapter.events.count("POST")),(1,1))
        self.assertEqual([i["answers"] for i in self.t.history(MEMBER) if "was refused" in i["body"]],[[register]])

    def test_email_hold_and_delegate_disclose_unlaunched_handoff_without_an_outbound(self):
        reply=self.mailbox()
        first=self.ask("Reply to the release inquiry.")
        side=self.ask("Ask Protocol to check the demo and Aster about Wednesday. When is the demo?")
        def withdraw():
            with self.db() as db:
                outbound.suppress(db,MEMBER)
        self.t.turn(MEMBER,signup="",signup_question=0,correspondence=reply,signal="delegate",
            report=QUESTION,other_answer=DEMO,messages=[dict(mail("protocol"),for_owner=side)],
            during=withdraw)
        body,=self.answers(first,side)
        for phrase in ("Email held.","did not send",DEMO):
            self.assertEqual(body.count(phrase),1)
        self.assertFalse(self.f.rows("SELECT 1 FROM org_events WHERE kind='handoff'"))
        self.assertFalse(cloud_correspondence.tick(self.t.h.service,clock=lambda:self.f.now))
        self.assertEqual(self.transport.posts,[])
        self.assertEqual(self.f.one("SELECT body FROM org_events WHERE kind='delegate'")[0],
                         "Email held.\n\n"+QUESTION)
