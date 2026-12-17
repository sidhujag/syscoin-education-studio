"""An independent decision stays actionable if an owner-requested handoff failed."""
from unittest import TestCase

from studio import org_chat, org_decisions, org_store as store
from tests import test_org_paired_answers as paired
from tests.test_org_runtime import mail


IDLE=dict(paired.TASK,kind="",title="",brief="",cents=0)
QUESTION="Should we schedule the build demo for Wednesday?"
CHECKS=["Check the demo build.","Confirm the date.","Confirm the speaker."]
WAITING="Two messages are already waiting with this person."
FAILED="I couldn't deliver every message."


class ApprovalDelivery(TestCase):
    def setUp(self):
        case=paired.PairedAnswers()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.f=case.f
        with store.database(self.f.path,write=True) as db:
            org_decisions.configure(db,self.f.now,dict(enabled=True))

    def ask(self,body):
        return self.f.owner_action("message",member_id="engineering",body=body)["event_id"]

    def restart(self):
        self.f.restart()
        self.f.swarm.org_cloud_engineering=True

    def check_delivery(self,signal,*,backlog=False,reverse=False,extra="",success=False,combined=False):
        f=self.f
        if backlog:
            previous=self.ask("Ask Protocol to check the build and date.")
            self.assertTrue(f.tick(after=5,task=IDLE,report="I asked Protocol.",
                                   messages=[mail("protocol",q) for q in CHECKS[:2]]))
            self.restart()
        reviewer="Aster" if signal=="delegate" else "me"
        ask="Ask "+reviewer+" whether Wednesday works."
        check=("Ask Protocol to confirm the speaker." if backlog else
               "Ask Protocol to check the build and date." if success else
               "Ask Protocol for the build, date and speaker.")
        if extra:
            check+=" Tell me the meeting date privately."
        if combined:
            decision=source=self.ask(ask+" "+check)
        elif reverse:
            source,decision=self.ask(check),self.ask(ask)
        else:
            decision,source=self.ask(ask),self.ask(check)
        checks=CHECKS[2:] if backlog else CHECKS[:2] if success else CHECKS
        self.assertTrue(f.tick(after=5,signal=signal,report=QUESTION,task=IDLE,other_answer=extra,
                               messages=[mail("protocol",q) if combined else dict(mail("protocol",q),for_owner=source)
                                         for q in checks]))
        self.assertIn("protocol",[m["id"] for m in f.sent[-1]["contacts"]])
        alert,kind,body=f.one("SELECT id,kind,body FROM org_events WHERE member_id='engineering' AND attention=1")
        self.assertEqual((kind,body),(signal,QUESTION))
        for _ in range(2):
            self.restart()
            with store.database(f.path) as db:
                items=org_chat.history(db,f.now,"dm:engineering")["items"]
            reply,=[m for m in items if set(m["answers"]) & {source,decision}]
            self.assertCountEqual(reply["answers"],{source,decision})
            sent=[tuple(r) for r in f.rows("""SELECT e.body,r.question FROM org_events e
                JOIN org_chat_routes r ON r.event=e.id WHERE e.kind='handoff' AND e.unread ORDER BY e.id""")]
            self.assertEqual(sent,[(q,previous if backlog else source) for q in CHECKS[:2]])
            self.assertEqual(f.one("SELECT sum(charged) FROM org_turns")[0],1+int(backlog))
            self.assertFalse(f.rows("SELECT id FROM org_sessions"))
            self.assertEqual(sum(m["body"].count(FAILED) for m in items),int(not success))
            if success:
                self.assertEqual((reply["id"],reply["body"]),(alert,QUESTION))
                continue
            if combined:
                self.assertEqual((reply["id"],reply["body"]),(alert,QUESTION+"\n\n"+FAILED+" "+WAITING))
                self.assertEqual(f.one("SELECT body FROM org_events WHERE id=?",alert)[0],QUESTION)
                self.assertEqual(sum(QUESTION in m["body"] for m in items),1)
                continue
            self.assertNotEqual(reply["id"],alert)
            self.assertEqual(reply["body"],FAILED+" "+WAITING+("\n\n"+extra if extra else ""))
            self.assertEqual(tuple(f.one("SELECT reply_to,body FROM org_events WHERE kind='returned'")),(alert,WAITING))
            self.assertEqual(sum(m["body"].count(QUESTION) for m in items),int(signal=="owner"))

    def test_bound_owner_limit(self):
        self.check_delivery("owner")

    def test_bound_delegate_limit(self):
        self.check_delivery("delegate")

    def test_bound_delegate_limit_with_reversed_questions(self):
        self.check_delivery("delegate",reverse=True)

    def test_backlog_owner(self):
        self.check_delivery("owner",backlog=True)

    def test_backlog_delegate(self):
        self.check_delivery("delegate",backlog=True)

    def test_one_dm_gets_its_handoff_failure_without_a_second_alert(self):
        self.check_delivery("owner",backlog=True,combined=True)

    def test_one_delegated_question_and_its_handoff_in_one_dm(self):
        self.check_delivery("delegate",combined=True)

    def test_existing_private_answer_has_one_failure_receipt(self):
        self.check_delivery("delegate",extra=paired.EXTRA)

    def test_successful_handoffs_do_not_add_a_receipt(self):
        self.check_delivery("owner",success=True)

    def test_unavailable_contact_does_not_change_aster_decision_or_repeat_failure(self):
        f=self.f
        first=self.ask("Ask Aster whether Wednesday works.")
        second=self.ask("Ask the former lead to check the build.")
        self.assertTrue(f.tick(signal="delegate",report=QUESTION,task=IDLE,other_answer="",
                                messages=[dict(mail("unknown"),for_owner=second)]))
        self.restart()
        self.assertTrue(f.tick(after=5,task=IDLE,team_decision=dict(action="resolve",body="Use Wednesday.")))
        packet=f.sent[-1]
        self.assertEqual(packet["you"]["id"],"coordinator")
        decision=packet["decision_request"]
        self.assertEqual(decision["body"],QUESTION)
        self.assertNotIn(FAILED,str(packet))
        self.restart()
        with store.database(f.path) as db:
            receipt,=[m for m in org_chat.history(db,f.now,"dm:engineering")["items"] if m["answers"]]
        self.assertIn(FAILED,receipt["body"])
        self.assertCountEqual(receipt["answers"],[first,second])
        self.assertEqual(tuple(f.one("SELECT event_id,action FROM org_decision_queue")),
                         (decision["event_id"],"resolve"))
        self.assertEqual(f.one("SELECT count(*) FROM org_turns WHERE member_id='engineering'")[0],1)
