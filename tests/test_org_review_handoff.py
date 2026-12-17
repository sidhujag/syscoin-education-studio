"""An agent's assignment is reusable only while the result it cites is current."""
from unittest import TestCase
from unittest.mock import patch

from studio import org_chat, org_delivery, org_dialogue, org_evidence, org_knowledge
from studio import org_lineage, org_perspective, org_replies, org_spoken, org_store as store
from tests import test_org_decision_review as decisions, test_org_quality as q
from tests import test_org_review_memory as fixture
from tests.test_org_runtime import mail


PEER="auxpow"
CLAIM="Red v12 returned a block hash in the compatibility check."
ASSIGN="Draft a private example using the approved Task #1 result. "+CLAIM
AGENDA="Prepare a separate agenda for the design session."
OWNER="What is the current state of that check?"


class Handoffs(TestCase):
    def setUp(self):
        d=self.decisions=decisions.DecisionReview()
        self.addCleanup(d.doCleanups)
        d.setUp()
        self.t,self.f=d.t,d.f
        self.boss=d.t.boss
        self.job,self.source=self.t.result()

    def assign(self,*bodies,**fields):
        self.t.turn(self.boss,quality=q.vote(self.job),
                    messages=[mail(PEER,v) for v in bodies],**fields)
        self.assertEqual(self.f.one("SELECT status FROM org_quality WHERE job=?",self.job)[0],"met")
        return self.f.one("SELECT min(id) FROM org_events WHERE kind='handoff'")[0]

    def correct(self):
        with store.database(self.f.path,write=True) as db:
            org_knowledge.supersede(db,self.source,now=self.f.now+1,title="Correction",
                                    body="Red v12 failed verification.",source="Second trial")

    def assert_only_independent(self,packet):
        self.assertCountEqual([m["body"] for m in packet["messages"]],[OWNER,AGENDA])
        self.assertNotIn(CLAIM,str(packet))

    def test_after_owner_answer_only_reviewed_assignment_and_stale_quote_retire(self):
        key=self.assign(ASSIGN,AGENDA,signal="delegate",report=CLAIM+" Prepare an example?")
        self.t.turn("coordinator",signal="owner",report="Waiting on the owner.",
                    team_decision=dict(action="escalate",body="Confirm this evidence first."))
        card,=self.decisions.work()
        self.assertTrue(self.decisions.submit(card)["ok"])
        self.t.withdraw(self.source)
        self.assert_only_independent(self.t.turn(PEER,OWNER))
        packet=self.t.turn(self.boss)
        msg,=[m for m in packet["messages"] if m["sender"]=="owner"]
        self.assertEqual(msg["body"],"Keep this draft internal.")
        self.assertNotIn("answers",msg)
        self.assertNotIn(CLAIM,str(packet))
        with store.database(self.f.path) as db:
            self.assertEqual(tuple(db.execute("SELECT body,unread FROM org_events WHERE id=?",(key,)).fetchone()),
                             (ASSIGN,0))
            first,last=org_chat.history(db,self.f.now,org_chat.pair(self.boss,PEER))["items"]
            self.assertTrue(first["held"])
            self.assertEqual(last["body"],AGENDA)

    def test_an_approved_quote_without_a_number_keeps_its_source_binding(self):
        self.assign("Use the approved result. Red v12 returned a block hash.",AGENDA)
        self.t.withdraw(self.source)
        packet=self.t.turn(PEER,OWNER)
        self.assert_only_independent(packet)
        self.assertNotIn("Red v12 returned",str(packet))

    def test_shared_topic_alone_is_not_a_dependency(self):
        independent="Please add a section on Red v12 to the editorial agenda."
        self.assign(independent)
        self.t.withdraw(self.source)
        self.assertIn(independent,str(self.t.turn(PEER,OWNER)))

    def brief(self,body=fixture.FACT,**fields):
        self.t.turn(self.boss,quality=q.vote(self.job),
            deliverable=dict(kind="brief",title="Client comparison",body=body),
            messages=[dict(mail(PEER,"Draft a chart from the brief."),attach_work=-1),
                      dict(mail(PEER,AGENDA),attach_work=0)],**fields)
        return self.f.one("SELECT id FROM org_work WHERE title='Client comparison'")[0]

    def test_withdrawn_attachment_keeps_the_owner_decision_and_unrelated_mail(self):
        work=self.brief(signal="delegate",report="Table for the release?",decision_work=-1)
        self.t.turn("coordinator",signal="owner",report="Waiting on the owner.",
                    team_decision=dict(action="escalate",body="Confirm this evidence first."))
        card,=self.decisions.work()
        self.assertEqual(card["work_id"],work)
        self.assertTrue(self.decisions.submit(card)["ok"])
        self.t.withdraw(self.source)
        self.assert_only_independent(self.t.turn(PEER,OWNER))
        packet=self.t.turn(self.boss)
        self.assertIn("Keep this draft internal.",str(packet["messages"]))
        self.assertNotIn(fixture.FACT,str(packet))
        self.assertNotIn(work,packet["my_work"]["revisable_ids"])
        self.assertEqual(self.f.one("SELECT body FROM org_work WHERE id=?",work)[0],fixture.FACT)

    def test_correcting_a_brief_during_delivery_blocks_the_derived_answer(self):
        self.brief()
        sent=self.t.turn(PEER,OWNER,report=fixture.FACT,during=self.correct,memory=fixture.FACT)
        self.assertIn(fixture.FACT,str(sent["my_work"]))
        self.assertEqual(self.f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"interrupted")
        self.assertFalse(self.t.active(fixture.FACT))
        self.assert_only_independent(self.t.turn(PEER))

    def test_work_reference_and_repeated_report_retain_the_original_source(self):
        work=self.brief()
        sent=self.t.turn(PEER,OWNER,report=fixture.FACT,memory=fixture.view("work:"+str(work)))
        self.assertIn(fixture.FACT,str(sent["my_work"]))
        with store.database(self.f.path) as db:
            self.assertTrue(org_perspective.changes(db,PEER,self.f.now))
        self.correct()
        with store.database(self.f.path) as db:
            self.assertFalse(org_perspective.changes(db,PEER,self.f.now+2))
        self.assertNotIn(fixture.FACT,str(self.t.turn(PEER,"What did the lead find?")))

    def test_quote_recalled_from_an_earlier_review_stays_linked_after_restart(self):
        self.t.turn(self.boss,quality=q.vote(self.job),memory=fixture.FACT)
        packet=self.t.turn(self.boss,"Send the Red v12 finding for review.",
                           messages=[mail(PEER,"Check this response. "+fixture.FACT),mail(PEER,AGENDA)])
        self.assertIn(fixture.FACT,str(packet["memory"]))
        self.t.withdraw(self.source)
        self.assert_only_independent(self.t.turn(PEER,OWNER))

    def test_shorter_reply_inherits_the_exact_finding_inside_a_formatted_brief(self):
        self.brief("Client response. «"+fixture.FACT+"» Review the table.")
        reply="The brief says "+fixture.FACT
        self.t.turn(PEER,OWNER,report=reply,memory=reply)
        self.assertTrue(self.t.active(reply))
        self.correct()
        self.assertFalse(self.t.active(reply))
        self.assertNotIn(fixture.FACT,str(self.t.turn(PEER,"Can we use the finding?")))

    def assert_copied_reply_retires(self):
        text="The exact observation was "+fixture.FACT
        packet=self.t.turn(PEER,OWNER,report=text,memory=text)
        self.assertIn(fixture.FACT,str(packet))
        self.assertTrue(self.t.active(text))
        self.correct()
        self.assertFalse(self.t.active(text))
        with store.database(self.f.path) as db:
            self.assertNotIn(text,str(org_chat.history(db,self.f.now+2,"dm:"+PEER)))
        return packet

    def test_only_the_subject_contains_the_finding(self):
        self.t.turn(self.boss,quality=q.vote(self.job),messages=[
            dict(mail(PEER),subject=fixture.FACT),mail(PEER,AGENDA)])
        self.assertIn(fixture.FACT,str(self.assert_copied_reply_retires()["messages"]))

    def test_only_the_attachment_title_contains_the_finding(self):
        self.t.turn(self.boss,quality=q.vote(self.job),
            deliverable=dict(kind="brief",title=fixture.FACT,body="Verify the example."),
            messages=[dict(mail(PEER),attach_work=-1),dict(mail(PEER,AGENDA),attach_work=0)])
        self.assertIn(fixture.FACT,str(self.assert_copied_reply_retires()["my_work"]))

    def test_copy_from_read_private_history_inherits_only_the_shown_result(self):
        self.assign("Use this example. "+fixture.FACT)
        self.t.turn(PEER)
        packet=self.assert_copied_reply_retires()
        self.assertIn(fixture.FACT,str(packet["direct_history"]))
        self.assertNotIn(fixture.FACT,str(packet["messages"]))

    def test_open_check_is_the_only_remaining_copy_of_a_finding(self):
        self.f.owner_action("message",member_id=self.boss,body="Ask Bina to verify the result.")
        self.assign("Please verify this. "+fixture.FACT)
        self.t.turn(PEER,report="Reading the request.")
        for first,second in (("Plan the meeting.","Review slides."),("Check the venue.","Plan lunch.")):
            self.t.turn(self.boss,messages=[mail(PEER,first),mail(PEER,second)])
            self.t.turn(PEER,report="Reviewing the agenda.")
        packet=self.assert_copied_reply_retires()
        self.assertEqual([key for key,value in packet.items() if fixture.FACT in str(value)],["open_checks"])

    def test_followup_carries_only_the_text_shown_from_each_individual_answer(self):
        from studio import org_review_links
        key=self.assign(fixture.FACT,AGENDA)
        other=self.f.one("SELECT id FROM org_events WHERE body=?",AGENDA)[0]
        shown=dict(answer=key,result=fixture.FACT)
        agenda=dict(answer=other,result=AGENDA)
        with store.database(self.f.path) as db:
            for packet in (
                dict(team_result=dict(shown,other_answers=[agenda])),
                dict(team_result=dict(agenda,other_answers=[shown])),
                dict(owner_followups=[shown,agenda]),
                dict(team_result=dict(event=key,request=fixture.FACT,**agenda)),
                dict(coaching_request=dict(id=key,body=fixture.FACT)),
            ):
                with self.subTest(packet=packet):
                    self.assertEqual(set(org_review_links.copied(db,packet,fixture.FACT)),{self.job})
                    self.assertFalse(list(org_review_links.copied(db,packet,AGENDA)))
            redacted=dict(team_result=dict(agenda,other_answers=[dict(shown,result="Held.")]))
            self.assertFalse(list(org_review_links.copied(db,redacted,fixture.FACT)))

    def test_private_finding_copied_into_an_independent_group_answer(self):
        self.t.turn(self.boss,quality=q.vote(self.job),messages=[
            dict(action="create_group",members=[PEER],teams=[],title="Examples",
                 body="@Bina Voss Which observation should we use?"),
            mail(PEER,"Use this example. "+fixture.FACT),mail(PEER,AGENDA)])
        self.t.turn(PEER,group_reply="Use the recorded result. "+fixture.FACT)
        self.correct()
        with store.database(self.f.path) as db:
            items=org_chat.history(db,self.f.now+2,"group:1")["items"]
            self.assertEqual([bool(m.get("held")) for m in items],[False,True])

    def test_group_finding_copied_to_a_private_message_retires_independently(self):
        self.t.turn(self.boss,quality=q.vote(self.job),messages=[
            dict(action="create_group",members=[PEER],teams=[],title="Examples",
                 body="@Bina Voss Verify this. "+fixture.FACT)])
        self.t.turn(PEER,group_reply="I replied privately.",messages=[
            mail(self.boss,"My example. "+fixture.FACT),mail(self.boss,AGENDA)])
        self.correct()
        with store.database(self.f.path) as db:
            items=org_chat.history(db,self.f.now+2,org_chat.pair(self.boss,PEER))["items"]
            self.assertEqual([bool(m.get("held")) for m in items],[True,False])

    def test_unseen_portion_of_a_result_cannot_control_an_independent_reply(self):
        self.brief("Client response. «"+fixture.FACT+"»")
        independent=q.EVIDENCE[2]["quote"]
        sent=self.t.turn(PEER,OWNER,report=independent,memory=independent)
        self.assertNotIn(independent,str(sent))
        self.correct()
        self.assertTrue(self.t.active(independent))
        with store.database(self.f.path) as db:
            self.assertIn(independent,str(org_chat.history(db,self.f.now+2,"dm:"+PEER)))

    def test_author_rereading_a_brief_cannot_revive_its_evidence(self):
        self.brief()
        text="Before launch, check the draft. "+fixture.FACT
        packet=self.t.turn(self.boss,"Which finding is in the latest brief?",memory=text)
        self.assertIn(fixture.FACT,str(packet["my_work"]["inspect"]))
        self.assertTrue(self.t.active(text))
        self.correct()
        self.assertFalse(self.t.active(text))

    def test_short_approved_finding_is_distinct_from_a_reference_to_the_brand(self):
        fact="Red v12 returned 0x01."
        with store.database(self.f.path,write=True) as db:
            job=self.t.tasks.launch(db,PEER)
            note=self.t.tasks.finish(db,job,q.REPORT.replace(fixture.FACT,fact))
        evidence=[dict(e) for e in q.EVIDENCE]
        evidence[0]["quote"]=fact
        text="Review the Red v12 name."
        self.t.turn(self.boss,quality=q.vote(job,evidence=evidence),
                    messages=[mail(q.AUTHOR,"Please verify. "+fact),mail(q.AUTHOR,text)])
        self.assertEqual(self.f.one("SELECT status FROM org_quality WHERE job=?",job)[0],"met")
        self.assertEqual(self.f.one("SELECT count(*) FROM org_events WHERE kind='handoff' AND peer_id=?",
                                    q.AUTHOR)[0],2)
        self.t.withdraw(note)
        packet=self.t.turn(q.AUTHOR,OWNER)
        self.assertIn(text,str(packet["messages"]))
        self.assertNotIn(fact,str(packet))

    def test_withdrawal_before_send_is_free_and_reoffers_other_inputs(self):
        self.assign(ASSIGN,AGENDA)
        f=self.f
        f.ask(PEER,OWNER)
        count=len(f.sent)
        self.assertTrue(f.tick(after=5,task=fixture.IDLE,before=lambda:self.t.withdraw(self.source)))
        self.assertEqual(len(f.sent),count)
        self.assertEqual(f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"interrupted")
        self.assert_only_independent(self.t.turn(PEER))

    def test_correction_in_flight_blocks_commit_not_independent_mail(self):
        self.assign(ASSIGN,AGENDA)
        sent=self.t.turn(PEER,OWNER,during=self.correct,memory=CLAIM,report=CLAIM,
                         messages=[mail(self.boss,"Using that example now.")])
        self.assertIn(ASSIGN,str(sent["messages"]))
        self.assertEqual(self.f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"interrupted")
        self.assertFalse(self.t.active(CLAIM))
        self.assertFalse(self.f.rows("SELECT 1 FROM org_events WHERE member_id=?",PEER))
        self.assert_only_independent(self.t.turn(PEER))

    def test_in_flight_unrelated_withdrawal_does_not_interrupt_the_turn(self):
        _,other=self.t.result("engineering")
        self.assign(ASSIGN,AGENDA)
        packet=self.t.turn(PEER,OWNER,during=lambda:self.t.withdraw(other),memory=CLAIM)
        self.assertIn(ASSIGN,str(packet["messages"]))
        self.assertTrue(self.t.active(CLAIM))

    def test_private_updates_count_only_current_evidence_in_work_and_inbox(self):
        self.t.turn(self.boss,quality=q.vote(self.job),messages=[mail("owner",ASSIGN)])
        self.t.turn(self.boss,messages=[mail("owner",AGENDA)])
        thread="dm:"+self.boss
        for expected in (2,1):
            self.f.restart()
            with store.database(self.f.path) as db:
                inbox=org_chat.inbox(db,self.f.now)
                activity=org_chat.index(db,self.f.now,kind="dm")
                self.assertEqual(next(i for i in inbox["latest"] if i["thread"]==thread)["count"],expected)
                item=next(i for i in activity["items"] if i["thread"]==thread)
                self.assertEqual(item["unread"],expected)
                self.assertEqual(item["preview"],AGENDA)
            if expected==2:
                self.correct()

    def test_delivered_answer_and_memory_leave_voice_and_worker_recall_after_correction(self):
        self.assign(ASSIGN,AGENDA)
        self.t.turn(PEER,OWNER,report="The lead said that "+CLAIM,memory=CLAIM)
        self.assertTrue(self.t.active(CLAIM))
        with store.database(self.f.path) as db:
            self.assertIn(CLAIM,str(org_spoken.history(db,PEER,self.f.now)))
        self.correct()
        self.assertFalse(self.t.active(CLAIM))
        with store.database(self.f.path) as db:
            self.assertNotIn(CLAIM,str(org_spoken.history(db,PEER,self.f.now)))
            self.assertNotIn(CLAIM,str(list(org_dialogue.rows(db,PEER,self.f.now))))
        self.assertNotIn(CLAIM,str(self.t.turn(PEER,"Remind me of the Red v12 finding.")))

    def test_independent_note_and_owner_answer_survive_mixed_handoff(self):
        self.assign(ASSIGN,AGENDA)
        self.t.turn(PEER,OWNER,report="I kept the agenda.",memory=AGENDA)
        self.t.withdraw(self.source)
        self.assertTrue(self.t.active(AGENDA))
        with store.database(self.f.path) as db:
            self.assertIn("I kept the agenda.",str(org_spoken.history(db,PEER,self.f.now)))

    def test_dependent_thought_and_private_answer_inherit_the_origin(self):
        key=self.assign(ASSIGN)
        self.t.turn(PEER,memory=fixture.view(f"message:{key}"),
                    messages=[mail(self.boss,"The example is ready for checking.")])
        thought=self.f.one("SELECT n.body FROM org_notes n JOIN org_perspectives p ON p.note_id=n.id")[0]
        self.assertTrue(self.t.active(thought))
        self.t.withdraw(self.source)
        self.assertFalse(self.t.active(thought))
        self.assertNotIn("The example is ready",str(self.t.turn(self.boss,"What changed?")))

    def test_only_stale_pending_handoff_restores_the_previous_wake(self):
        key=self.assign("Prepara un ejemplo basado en la tarea #1.")
        before=self.f.one("SELECT prior_due FROM org_brief_wakes WHERE member_id=?",PEER)[0]
        self.t.withdraw(self.source)
        with store.database(self.f.path,write=True) as db:
            org_lineage.resume(db,self.f.now+2)
            self.assertEqual(db.execute("SELECT next_at FROM org_minds WHERE id=?",(PEER,)).fetchone()[0],before)
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE id=?",(key,)).fetchone()[0],0)

    def test_pending_group_and_group_answer_carry_the_same_check(self):
        self.t.turn(self.boss,quality=q.vote(self.job),messages=[
            dict(action="create_group",members=[PEER],teams=[],title="Examples",body="@Bina Voss "+ASSIGN)])
        sent=self.t.turn(PEER,group_reply="A draft is ready.")
        self.assertTrue(sent["group_request"]["posts"])
        self.correct()
        with store.database(self.f.path) as db:
            self.assertFalse(org_replies.pending(db,self.f.now+2))
            history=org_chat.history(db,self.f.now+2,"group:1")["items"]
            self.assertEqual([m.get("held") for m in history],[True,True])
        self.assertNotIn(CLAIM,str(self.t.turn(PEER,OWNER)))

    def test_before_first_group_read_no_unavailable_question_is_offered(self):
        self.t.turn(self.boss,quality=q.vote(self.job),messages=[
            dict(action="create_group",members=[PEER],teams=[],title="Examples",body="@Bina Voss "+ASSIGN)])
        self.t.withdraw(self.source)
        with store.database(self.f.path) as db:
            self.assertFalse(org_replies.pending(db,self.f.now+2))
        packet=self.t.turn(PEER,OWNER)
        self.assertNotIn("group_request",packet)
        self.assertNotIn(CLAIM,str(packet))

    def test_reviewer_can_assign_after_restart_without_reloading_private_evidence(self):
        self.t.turn(self.boss,quality=q.vote(self.job))
        packet=self.t.turn(self.boss,"Send Bina the approved task #1.",messages=[mail(PEER,ASSIGN),mail(PEER,AGENDA)])
        self.assertNotIn("quality_inbox",packet)
        self.correct()
        self.assert_only_independent(self.t.turn(PEER,OWNER))

    def test_reviewer_cannot_send_a_previously_retired_result(self):
        self.t.turn(self.boss,quality=q.vote(self.job))
        self.t.withdraw(self.source)
        self.t.turn(self.boss,"Send Bina the approved task #1.",
                    messages=[mail(PEER,ASSIGN),mail(PEER,AGENDA)])
        self.assertFalse(self.f.rows("SELECT id FROM org_events WHERE body=?",ASSIGN))
        self.assertTrue(self.f.rows("SELECT id FROM org_events WHERE body LIKE '%reviewed result changed%'"))
        self.assert_only_independent(self.t.turn(PEER,OWNER))

    def test_amended_execution_checks_revalidate_the_exact_receipt_without_trial_replay(self):
        key=self.assign(ASSIGN,AGENDA)
        inputs=org_lineage.Inputs()
        with store.database(self.f.path,write=True) as db, patch.object(org_evidence,"_resolve",side_effect=AssertionError):
            self.assertFalse(inputs.filter(db,self.f.now,"event",[key]))
            self.assertTrue(inputs.current(db,self.f.now))
            db.execute("""UPDATE org_quality SET checks='{"failed":1}' WHERE job=?""",(self.job,))
            self.assertFalse(inputs.current(db,self.f.now))
            messages,*_=org_delivery.packet(db,PEER,now=self.f.now)
            self.assertEqual([m["body"] for m in messages],[AGENDA])

    def test_no_extra_task_access_from_an_unoffered_number(self):
        self.t.turn("marketing",messages=[mail("community","Mention Task #1 at the meeting.")])
        self.t.withdraw(self.source)
        with store.database(self.f.path) as db, patch.object(org_evidence,"_resolve",side_effect=AssertionError):
            mailbag=org_delivery.packet(db,"community",now=self.f.now+2)
            self.assertIn("Mention Task #1",str(mailbag))
