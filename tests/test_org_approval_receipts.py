"""A decision has its own audience and lifetime, independent of action receipts."""
from unittest import TestCase

from studio import org_chat, org_decisions, org_guides, org_store as store
from tests import test_org_economy as economy, test_org_paired_answers as paired, test_org_skills as tools
from tests.test_org_runtime import mail


QUESTION="Should the planning meeting be Tuesday or Thursday?"
PRIVATE="The review is due Friday."
CLAIM="I published the new reference."
IDLE=dict(paired.TASK,kind="",title="",brief="",cents=0)


class ApprovalReceipts(TestCase):
    def start(self,signal,*,reverse=False,single=False):
        case=paired.PairedAnswers()
        self.addCleanup(case.doCleanups)
        case.setUp()
        f=self.f=case.f
        with store.database(f.path,write=True) as db:
            if signal=="delegate":
                org_decisions.configure(db,f.now,dict(enabled=True))
            org_guides.apply(db,store.member(db,"engineering"),{},dict(guide=paired.GUIDE),f.now)
        recipient="Aster" if signal=="delegate" else "me"
        messages=["Check the old reference and start the review.",
                  f"Ask {recipient} to choose Tuesday or Thursday. Tell me the due date privately."]
        if reverse:
            messages.reverse()
        self.ids=[f.ask("engineering",m) for m in ([" ".join(messages)] if single else messages)]
        self.signal=signal
        return f

    def act(self,**fields):
        f=self.f
        result=dict(signal=self.signal,task=paired.TASK,report=QUESTION,other_answer=PRIVATE,
                    title="Planning question",guide=paired.GUIDE)
        self.assertTrue(f.tick(**dict(result,**fields)))
        f.restart()
        self.assertEqual([tuple(t) for t in f.rows("SELECT member_id,status,charged FROM org_turns")],
                         [("engineering","completed",1)])
        with store.database(f.path) as db:
            items=org_chat.history(db,f.now,"dm:engineering")["items"]
            reply,=[m for m in items if m["answers"]]
            self.assertCountEqual(reply["answers"],self.ids)
            self.assertEqual(reply["body"].count(PRIVATE),1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_guides").fetchone()[0],1)
        return reply["body"]

    def decision(self,question=QUESTION,*,notice=""):
        f=self.f
        if notice:
            question=notice+"\n\n"+question
        event,signal,body=f.one("SELECT id,kind,body FROM org_events WHERE attention=1 AND member_id='engineering'")
        self.assertEqual((signal,body),(self.signal,question))
        self.assertFalse(f.rows("SELECT 1 FROM org_chat_answers WHERE report=?",event))
        if signal=="delegate":
            self.assertTrue(f.tick(after=5,team_decision=dict(action="resolve",body="Tuesday.")))
            packet=f.sent[-1]
            self.assertEqual(packet["you"]["id"],"coordinator")
            self.assertEqual(packet["decision_request"]["body"],question)
            self.assertNotIn(PRIVATE,str(packet))
            self.assertNotIn(CLAIM,str(packet))
            f.restart()
            self.assertEqual(f.one("SELECT action FROM org_decision_queue")[0],"resolve")
        else:
            for delay in (301,600):
                self.assertFalse(f.tick(after=delay))
                f.restart()
            self.assertEqual(f.one("SELECT sum(charged) FROM org_turns")[0],1)

    def test_duplicate_guide_never_swallows_a_decision_or_repeats_an_accepted_task(self):
        for signal in ("owner","delegate"):
            for reverse in (True,False):
                with self.subTest(signal=signal,reverse=reverse):
                    f=self.start(signal,reverse=reverse)
                    body=self.act(title=CLAIM,memory=CLAIM,team_lesson=CLAIM,
                                  messages=[dict(mail("protocol",CLAIM),for_owner=0)])
                    for word in ("Task queued.","Guide held."):
                        self.assertEqual(body.count(word),1)
                    self.assertFalse(f.rows("SELECT 1 FROM org_events WHERE title=? OR instr(body,?)",CLAIM,CLAIM))
                    self.assertFalse(f.rows("SELECT 1 FROM org_notes WHERE instr(body,?)",CLAIM))
                    self.decision(notice="Guide held.")
                    self.assertEqual(tuple(f.one("SELECT state,cents FROM org_sessions")),("queued",20))

    def test_offered_but_unused_task_does_not_drop_a_private_answer(self):
        for signal in ("owner","delegate"):
            for reverse in (True,False):
                with self.subTest(signal=signal,reverse=reverse):
                    f=self.start(signal,reverse=reverse)
                    reply=self.act(task=IDLE,guide=None)
                    self.assertEqual(reply,PRIVATE if signal=="owner" else QUESTION+"\n\n"+PRIVATE)
                    with store.database(f.path) as db:
                        items=org_chat.history(db,f.now,"dm:engineering")["items"]
                    self.assertEqual(sum(m["body"].count(QUESTION) for m in items),1)
                    self.assertEqual(sum(m["body"].count(PRIVATE) for m in items),1)
                    self.decision()
                    self.assertFalse(f.rows("SELECT 1 FROM org_sessions"))

    def test_single_dm_and_held_skill(self):
        self.start("delegate",single=True)
        skill=tools.action(action="run",id=99,revision=1,refs=tools.PUBLIC)
        body=self.act(guide=None,skill=skill)
        self.assertIn("held",body)
        self.assertIn("Task queued.",body)
        self.decision(notice="Skill held.")

    def test_long_delegated_question_does_not_displace_the_private_answer(self):
        self.start("delegate")
        question="Should we discuss "+("the itinerary "*140)+"on Tuesday?"
        self.assertEqual(self.act(guide=None,report=question),"Task queued.\n\n"+PRIVATE)
        self.decision(question)

    def test_multiline_private_answer_is_not_repeated_under_owner_question(self):
        self.start("owner")
        answer=PRIVATE+"\nPlease keep it in chat."
        self.assertEqual(self.act(guide=None,task=IDLE,other_answer=answer),answer)
        self.decision()

    def test_unavailable_contribution(self):
        f=self.start("delegate")
        with store.database(f.path,write=True) as db:
            ident=economy.tool(db,"auxpow","words",["max"])
            trial=economy.run(db,ident,"engineering")
        action=dict(action="adopt",id=trial+1,replace=0,objective="max",reason="Compare the examples.")
        self.assertIn("Credit held.",self.act(guide=None,economy=action))
        self.decision(notice="Credit held.")

    def test_task_itself_exceeds_allowance(self):
        f=self.start("owner")
        body=self.act(task=dict(paired.TASK,cents=101),guide=None)
        self.assertIn("No task started.",body)
        self.assertFalse(f.rows("SELECT 1 FROM org_sessions"))
        self.decision(notice="No task started.")

    def test_decider_sees_actual_outcome_before_a_question_that_assumes_success(self):
        for signal in ("owner","delegate"):
            for task in (True,False):
                with self.subTest(signal=signal,task=task):
                    f=self.start(signal)
                    if task:
                        question="Should we discuss the review I just queued on Tuesday?"
                        reply=self.act(report=question,task=dict(paired.TASK,cents=101),guide=None)
                        self.assertFalse(f.rows("SELECT 1 FROM org_sessions"))
                        self.assertIn("No task started.",reply)
                        self.decision(question,notice="No task started.")
                    else:
                        question="Should we use the new guide I just published?"
                        reply=self.act(report=question)
                        self.assertIn("Task queued.",reply)
                        self.assertIn("Guide held.",reply)
                        self.decision(question,notice="Guide held.")

    def test_refused_execution_skips_other_proposals_and_reports_both_outcomes(self):
        self.start("delegate")
        body=self.act(task=dict(paired.TASK,cents=101),guide=dict(paired.GUIDE,title="Another guide"))
        self.assertIn("No task started.",body)
        self.decision(notice="No task started. Guide held.")

    def test_mixed_claim_and_single_dm_do_not_create_a_decision(self):
        for report in (CLAIM,CLAIM+" "+QUESTION):
            with self.subTest(report=report):
                f=self.start("delegate",single=True)
                body=self.act(report=report,title=CLAIM)
                self.assertIn("Guide held.",body)
                self.assertIn("held the decision request",body)
                self.assertFalse(f.rows("SELECT 1 FROM org_decision_queue"))
                self.assertFalse(f.rows("SELECT 1 FROM org_events WHERE title=? OR instr(body,?)",CLAIM,CLAIM))

    def test_standalone_questions_keep_language_and_version_punctuation(self):
        for question in ("¿Martes o jueves?","Can we use v2.1?","¿A las 14:30?"):
            with self.subTest(question=question):
                self.start("delegate")
                self.assertIn("Guide held.",self.act(report=question))
                self.decision(question,notice="Guide held.")

    def test_unrelated_delivery_failure_does_not_forward_private_answer(self):
        self.start("delegate")
        body=self.act(task=IDLE,guide=None,messages=[dict(mail("unknown"),for_owner=0)])
        self.assertIn("couldn't deliver",body)
        self.decision()
