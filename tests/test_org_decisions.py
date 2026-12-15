"""Exercise manager → coordinator → manager using the actual scheduler and offline replies."""

from unittest import TestCase

from studio import attention, organization, org_store
from tests import test_org_runtime as turns, test_org_coordination as coordination


QUESTION = "Should we fix the stale page or prepare a larger redesign?"
REPLY = dict(action="resolve",body="Fix the stale page first. Check the wording with DevOps.")


class Decisions(TestCase):
    def setUp(self):
        r = self.r = turns.OrganizationRuntime()
        self.addCleanup(r.doCleanups)
        r.setUp()
        r.update("UPDATE org_minds SET next_at=?,review_at=?",r.now+86400,r.now+86400)

    def state(self):
        return organization.read(self.r.swarm,now=self.r.now)

    def grant(self, on=True):
        return self.r.owner_action("delegate_decisions",enabled=on)

    def submit(self, signal="delegate"):
        r = self.r
        r.update("UPDATE org_minds SET next_at=0 WHERE id='engineering'")
        self.assertTrue(r.tick(signal=signal,report=QUESTION))
        self.assertEqual(r.sent[-1]["you"]["id"],"engineering")
        return self.state()["decisions"][0]

    def test_real_turn_relay_exact_question_restart_and_ledger(self):
        self.grant()
        item = self.submit()
        self.assertTrue(item["with_aster"])
        self.assertEqual(self.state()["metrics"]["decisions"],0)
        self.r.restart()
        self.assertEqual(self.state()["delegation"]["waiting"],1)
        self.assertTrue(self.r.tick(after=6,team_decision=REPLY))
        ctx = self.r.sent[-1]
        self.assertEqual(ctx["you"]["id"],"coordinator")
        self.assertEqual(ctx["decision_request"]["body"],QUESTION)
        self.r.restart()
        state = self.state()
        self.assertFalse(state["decisions"])
        self.assertEqual(state["delegation"]["history"][0]["body"],REPLY["body"])
        self.assertTrue(self.r.tick(after=6))
        ctx = self.r.sent[-1]
        self.assertEqual(ctx["you"]["id"],"engineering")
        reply, = ctx["messages"]
        self.assertEqual((reply["sender"],reply["body"]),("coordinator",REPLY["body"]))
        self.assertEqual(reply["answers"]["id"],item["id"])
        self.assertEqual(reply["answers"]["body"],QUESTION)
        self.assertEqual(self.r.usage()["calls"],3)
        self.assertFalse(self.r.rows("SELECT * FROM org_events WHERE member_id='owner' AND kind='decision'"))

    def test_owner_queue_and_explicit_second_opinion_do_not_grant_any_merge(self):
        item = self.submit("owner")
        self.assertFalse(item["with_aster"])
        self.grant()
        self.assertEqual(self.state()["metrics"]["decisions"],1)
        self.assertTrue(self.state()["decisions"][0]["can_delegate"])
        self.r.owner_action("delegate_decision",event_id=item["id"])
        answer = dict(action="escalate",body="Jag needs to review the target and approve the Core merge.")
        self.assertTrue(self.r.tick(after=6,team_decision=answer))
        state = self.state()
        self.assertEqual(state["decisions"][0]["escalation"],answer["body"])
        self.assertEqual(state["metrics"]["decisions"],1)
        self.assertFalse(state["decisions"][0]["can_delegate"])
        self.assertFalse(self.r.rows("SELECT * FROM org_events WHERE kind='handoff'"))
        self.assertFalse(self.r.rows("SELECT * FROM org_coding"))
        self.assertFalse(self.r.rows("SELECT * FROM org_code_reviews"))
        with self.assertRaises(org_store.Conflict):
            self.r.owner_action("delegate_decision",event_id=item["id"])
        self.r.owner_action("resolve",event_id=item["id"],body="Leave it open.")
        self.assertFalse(self.state()["decisions"])

    def test_revocation_and_regrant_during_inference_discard_whole_result(self):
        self.grant()
        item = self.submit()
        def revoke():
            self.grant(False)
            self.grant()
        self.assertTrue(self.r.tick(after=6,during=revoke,team_decision=REPLY,
                                    memory="I decided the question.",messages=[turns.mail("engineering")]))
        self.assertEqual(self.r.usage()["calls"],2)
        self.assertFalse(self.r.rows("SELECT * FROM org_events WHERE kind='handoff'"))
        self.assertFalse(self.state()["delegation"]["history"])
        self.assertEqual(self.state()["decisions"][0]["id"],item["id"])
        self.assertFalse(self.state()["decisions"][0]["with_aster"])
        self.assertEqual(self.r.one("SELECT status FROM org_turns WHERE member_id='coordinator'")[0],"interrupted")

    def test_model_cannot_turn_owner_approval_into_a_team_instruction(self):
        self.grant()
        item = self.submit("owner")
        self.r.owner_action("delegate_decision",event_id=item["id"])
        self.r.tick(after=6,signal="owner",team_decision=dict(action="resolve",body="Approved to publish."))
        question, = self.state()["decisions"]
        self.assertEqual(question["id"],item["id"])
        self.assertEqual(question["escalation"],"Approved to publish.")
        self.assertFalse(self.r.rows("SELECT * FROM org_events WHERE kind='handoff'"))
        self.assertEqual(self.state()["metrics"]["decisions"],1)

    def test_owner_response_during_preparation_cancels_before_charge(self):
        self.grant()
        item = self.submit()
        self.assertTrue(self.r.tick(after=6,team_decision=REPLY,
            before=lambda:self.r.owner_action("resolve",event_id=item["id"],body="Choose a redesign.")))
        self.assertEqual(self.r.usage()["calls"],1)
        self.assertFalse(self.state()["decisions"])
        self.assertFalse(self.state()["delegation"]["history"])

    def test_grant_while_stopped_idempotent_and_no_work(self):
        self.r.stop()
        data = dict(action="delegate_decisions",request_id="grant",enabled=True,
                    version=self.state()["config"]["version"])
        receipts = [organization.act(self.r.swarm,data,now=self.r.now) for _ in range(2)]
        self.assertEqual(receipts[0],receipts[1])
        self.assertEqual(self.r.one("SELECT revision FROM org_decision_policy")[0],1)
        self.assertFalse(self.r.tick())
        self.assertFalse(self.r.request.called)
        self.assertFalse(self.state()["config"]["enabled"])

    def test_dismissal_and_revocation_do_not_spend_a_turn(self):
        self.grant()
        item = self.submit()
        self.r.owner_action("resolve",event_id=item["id"],body="")
        self.r.restart()
        self.assertFalse(self.r.tick(after=6))
        self.submit()
        self.grant(False)
        self.assertFalse(self.r.tick(after=6))
        self.assertEqual(self.r.usage()["calls"],2)

    def test_exact_work_is_visible_but_revising_mid_turn_cancels_the_answer(self):
        self.grant()
        r = self.r
        r.update("UPDATE org_minds SET next_at=0 WHERE id='engineering'")
        self.assertTrue(r.tick(signal="delegate",deliverable=turns.BRIEF))
        def revise():
            from studio import org_work
            with org_store.database(r.path,write=True) as db:
                author = org_store.member(db,"engineering")
                draft = dict(turns.BRIEF,revision_of=1,body="Revised content.",fixture="")
                org_work.save(db,r.now,author,org_work.prepare(draft,None),[])
        self.assertTrue(r.tick(after=6,during=revise,team_decision=REPLY))
        packet = r.sent[-1]
        self.assertEqual(packet["my_work"]["inspect"]["body"],turns.BRIEF["body"])
        self.assertEqual(packet["decision_request"]["work_id"],1)
        self.assertNotIn(turns.BRIEF["code"],str(packet))
        self.assertFalse(self.state()["delegation"]["history"])
        self.assertFalse(self.state()["decisions"])

    def test_pending_request_respects_failure_delay_across_restart(self):
        self.grant()
        self.submit()
        self.r.tick(after=6,team_decision=REPLY,deliverable=dict(kind="brief",title="",body="Missing title."))
        self.r.restart()
        self.assertFalse(self.r.tick(after=6))
        self.assertFalse(self.r.tick(after=880))
        self.assertEqual(self.r.usage()["calls"],2)
        self.assertTrue(self.r.tick(after=15,team_decision=REPLY))
        self.assertEqual(len(self.state()["delegation"]["history"]),1)

    def assigned(self):
        case = coordination.Coordination()
        case.r = self.r
        self.grant()
        source = case.source()
        case.create("engineering",**source)
        case.turn("coordinator",lead="engineering",status="active")
        self.r.tick(after=6,signal="delegate",report=QUESTION)
        return case,source["source_id"]

    def test_hold_preserves_question_without_spend_and_release_makes_it_due(self):
        case, source = self.assigned()
        key = attention.enqueue(self.r.path,event_key="hold",title="Review",body="Clarify",
                                category="release_authority",run_id=source,mode="openai")
        self.r.restart()
        self.assertFalse(self.r.tick(after=6))
        self.assertFalse(self.state()["decisions"][0]["can_delegate"])
        attention.act(self.r.path,key,"resolve")
        self.assertTrue(self.r.tick(after=65,team_decision=REPLY))
        self.assertEqual(self.r.sent[-1]["decision_request"]["body"],QUESTION)

    def test_owner_return_supersedes_the_old_question(self):
        case,_ = self.assigned()
        case.decide("return",body="Drop this question and start a new example.")
        self.r.restart()
        self.assertTrue(self.r.tick(after=6))
        self.assertNotIn("decision_request",self.r.sent[-1])
        self.assertFalse(self.state()["decisions"])

    def test_other_team_assignment_never_inherits_the_question(self):
        case,_ = self.assigned()
        project = case.create("marketing",title="A distinct request",body="Discuss a public release.")
        ctx = case.turn("coordinator",key=project,lead="marketing",status="active")
        self.assertNotIn("decision_request",ctx)
        case.decide("archive")
        self.r.restart()
        self.assertFalse(case.item(project)["issue"])
        self.assertTrue(self.r.tick(after=6))
        self.assertEqual(self.r.sent[-1]["you"]["id"],"marketing")

    def test_coding_alert_stays_with_owner_ahead_of_many_routine_questions(self):
        self.grant()
        with org_store.database(self.r.path,write=True) as db:
            from studio import org_decisions
            case = org_store.event(db,self.r.now,"engineering","case","Job requires review",attention=True)
            for _ in range(27):
                key = org_store.event(db,self.r.now,"engineering","delegate","Review",QUESTION,attention=True)
                org_decisions.queue(db,self.r.now,key)
        state = self.state()
        self.assertEqual((state["metrics"]["decisions"],state["delegation"]["waiting"]),(1,27))
        self.assertEqual(state["decisions"][0]["id"],case)
        with self.assertRaises(org_store.Conflict):
            self.r.owner_action("delegate_decision",event_id=case)
