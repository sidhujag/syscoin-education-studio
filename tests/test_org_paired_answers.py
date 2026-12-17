"""Independent answers survive execution receipts in their own chat only."""
from unittest import TestCase

from studio import org_chat, org_sessions, org_store as store
from tests import test_org_readers, test_org_runtime as scripted


TASK=dict(kind="review",title="Review",brief="Compare both samples.",helpers=0,cents=20,verify="",targets=[])
CLAIM="I started the review."
EXTRA="The meeting is Friday."
GUIDE=dict(action="share",id=0,revision=0,source_note=0,title="Samples",summary="Compare two public samples.",
           url="https://docs.example.invalid/samples",example="")
HINT="What did the review find?"


class PairedAnswers(TestCase):
    def setUp(self):
        f=self.f=scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.update("UPDATE org_minds SET next_at=?,review_at=0",f.now+86400)
        f.swarm.org_cloud_engineering=True
        model=f.swarm.org_api_model
        with store.database(f.path,write=True) as db:
            org_sessions.configure(db,f.now,dict(revision=0,daily=100,model=model,key_revision=1,
                confirm_spend=True),model=model,key_revision=1)

    def group(self):
        f=self.f
        room=f.owner_action("create_group",title="Meeting",members=["coordinator","marketing"])["group_id"]
        return f.owner_action("group_message",group_id=room,revision=1,
                              body="@Aster start the review. When is the meeting?")["event_id"]

    def answer(self,thread,ids):
        f=self.f
        with store.database(f.path) as db:
            page=org_chat.history(db,f.now,thread)
            item=page["items"][-1]
            self.assertCountEqual(item["answers"],ids)
            self.assertFalse(org_chat.suggestion(db,page,None))
            return item["body"]

    def test_two_dms_one_accepted_task_one_bound_answer(self):
        f=self.f
        ids=[f.ask("coordinator",q) for q in ("Start the review.","When is the meeting?")]
        self.assertTrue(f.tick(task=TASK,report=CLAIM,other_answer=EXTRA,follow_up=HINT,
            management=dict(for_owner=0),messages=[dict(scripted.mail("engineering"),for_owner=0)]))
        f.restart()
        self.assertEqual(self.answer("dm:coordinator",ids),CLAIM+"\n\n"+EXTRA)
        self.assertEqual(f.one("SELECT count(*) FROM org_sessions")[0],1)
        self.assertNotIn(EXTRA,f.one("SELECT body FROM org_events WHERE kind='handoff'")[0])

    def test_already_queued_task_hides_choice_but_not_the_next_answer(self):
        f=self.f
        f.ask("rpc","Queue the review.")
        self.assertTrue(f.tick(task=TASK,report=CLAIM))
        source=f.ask("rpc","Can you queue another? When is the meeting?")
        pending="The first review is pending."
        self.assertTrue(f.tick(after=5,report=pending,other_answer=EXTRA,follow_up=HINT))
        self.assertNotIn("session_offer",f.sent[-1])
        f.restart()
        self.assertEqual(self.answer("dm:rpc",[source]),pending+"\n\n"+EXTRA)
        self.assertEqual(f.one("SELECT count(*) FROM org_sessions")[0],1)

    def test_held_guide_keeps_the_queued_task_and_other_answer(self):
        f=self.f
        f.ask("engineering","Share the example.")
        self.assertTrue(f.tick(task=dict(TASK,kind=""),guide=GUIDE))
        source=f.ask("engineering","Share again, queue a review and confirm the meeting.")
        claim="I shared the guide and finished the review."
        self.assertTrue(f.tick(after=5,task=TASK,guide=GUIDE,report=claim,other_answer=EXTRA))
        f.restart()
        body=self.answer("dm:engineering",[source])
        self.assertIn("Guide held",body)
        self.assertIn("Task queued",body)
        self.assertEqual(body.count(EXTRA),1)
        self.assertNotIn(claim,body)
        self.assertEqual(tuple(f.one("SELECT state,cents FROM org_sessions")),("queued",20))
        self.assertEqual(f.one("SELECT count(*) FROM org_guides")[0],1)

    def test_accepted_guide_and_task_group_receipts_exclude_private_report(self):
        source=self.group()
        self.assertTrue(self.f.tick(task=TASK,guide=GUIDE,report="Private plan.",
            group_reply="I finished the review.",other_answer=EXTRA,follow_up=HINT))
        self.f.restart()
        body=self.answer("group:1",[source])
        self.assertIn("Shared team guide",body)
        self.assertIn("Task queued",body)
        self.assertEqual(body.count(EXTRA),1)
        self.assertNotIn("finished",body)
        self.assertNotIn("Private",body)
        self.assertFalse(self.f.rows("SELECT id FROM org_events WHERE kind!='group' AND instr(body,?)",EXTRA))

    def test_partial_delivery_retains_both_committed_actions_and_answer(self):
        source=self.group()
        self.assertTrue(self.f.tick(task=TASK,guide=GUIDE,group_reply=CLAIM,other_answer=EXTRA,
            messages=[scripted.mail("engineering",text) for text in ("First.","Second.","Third.")]))
        self.f.restart()
        body=self.answer("group:1",[source])
        for detail in ("Task queued","Shared team guide","couldn't deliver",EXTRA):
            self.assertEqual(body.count(detail),1)
        self.assertNotIn("Two messages",body)
        self.assertNotIn(CLAIM,body)

    def test_rejected_guide_does_not_republish_a_duplicate_claim(self):
        source=self.f.ask("engineering","Update the current example.")
        claim="I shared the new version."
        self.assertTrue(self.f.tick(task=dict(TASK,kind=""),guide=dict(GUIDE,action="replace",id=1,revision=1),
                                    report=claim,other_answer=claim))
        self.f.restart()
        body=self.answer("dm:engineering",[source])
        self.assertIn("Guide held",body)
        self.assertNotIn(claim,body)

    def test_refused_private_task_then_accepted_group_keep_their_own_answers(self):
        f=self.f
        post=self.group()
        source=f.ask("coordinator","Start the other check and confirm our private deadline.")
        private="The private deadline is Thursday."
        self.assertTrue(f.tick(task=dict(TASK,cents=101),report=CLAIM,other_answer=private,follow_up=HINT,
                               memory=CLAIM,team_lesson=CLAIM,messages=[scripted.mail("engineering",CLAIM)]))
        self.assertNotIn("group_request",f.sent[-1])
        self.assertFalse(f.rows("SELECT id FROM org_sessions"))
        self.assertFalse(f.rows("SELECT id FROM org_events WHERE instr(body,?) OR kind='handoff'",CLAIM))
        self.assertFalse(f.rows("SELECT id FROM org_notes WHERE instr(body,?)",CLAIM))
        self.assertTrue(f.tick(after=5,task=TASK,report="Internal plan.",group_reply=CLAIM,
                               other_answer=EXTRA,follow_up=HINT,
                               messages=[dict(action="group_message",group_id=1,body=CLAIM)]))
        f.restart()
        dm=self.answer("dm:coordinator",[source])
        self.assertIn("No task started.",dm)
        self.assertTrue(dm.endswith(private))
        self.assertNotIn(EXTRA,dm)
        self.assertEqual(self.answer("group:1",[post]),CLAIM+"\n\n"+EXTRA)
        self.assertEqual(f.one("SELECT count(*) FROM org_events WHERE kind='group'")[0],2)
        self.assertFalse(f.tick(after=5))

    def test_repeated_holds_do_not_fall_back_to_a_raw_claim(self):
        f=self.f
        for fields in ({},{"other_answer":""},{"other_answer":CLAIM},{"other_answer":"bad\x00text"},
                       {"other_answer":EXTRA}):
            ids=[f.ask("coordinator",q) for q in ("Start a review.","Check the date.")]
            self.assertTrue(f.tick(after=5,task=dict(TASK,cents=101),report=CLAIM,
                                   management=dict(for_owner=0),follow_up=HINT,**fields))
            body=self.answer("dm:coordinator",ids)
            self.assertNotIn(CLAIM,body)
            self.assertEqual(body.count(EXTRA),int(fields.get("other_answer")==EXTRA))
        self.assertFalse(f.rows("SELECT id FROM org_sessions"))

    def test_corrected_group_uses_only_receipt_and_explicit_answer(self):
        post=self.group()
        self.assertTrue(self.f.tick(task=dict(TASK,cents=101),report="Internal plan.",
                                    group_reply=CLAIM,other_answer=EXTRA,follow_up=HINT))
        body=self.answer("group:1",[post])
        self.assertIn("No task started.",body)
        self.assertTrue(body.endswith(EXTRA))
        self.assertNotIn("Internal",body)
        self.assertNotIn(CLAIM,body)
        self.assertFalse(self.f.rows("SELECT id FROM org_events WHERE kind!='group' AND instr(body,?)",EXTRA))

    def test_already_combined_answer_is_not_repeated(self):
        source=self.f.ask("coordinator","Start a review and confirm the date.")
        self.assertTrue(self.f.tick(task=TASK,report=CLAIM+" "+EXTRA,other_answer=EXTRA,follow_up=HINT))
        self.assertEqual(self.answer("dm:coordinator",[source]),CLAIM+" "+EXTRA)

    def test_short_answer_is_distinct_from_the_words_no_task_started(self):
        source=self.f.ask("coordinator","Start a review. Is the meeting today?")
        self.assertTrue(self.f.tick(task=dict(TASK,cents=101),report=CLAIM,other_answer="No"))
        self.assertTrue(self.answer("dm:coordinator",[source]).endswith("No task started.\n\nNo"))

    def test_no_execution_choice_does_not_amend_an_ordinary_reply(self):
        source=self.f.ask("coordinator","Is any work needed?")
        self.assertTrue(self.f.tick(task=dict(TASK,kind=""),report="Nothing else.",other_answer=EXTRA))
        self.assertEqual(self.answer("dm:coordinator",[source]),"Nothing else.")

    def test_queued_task_and_owner_approval_get_separate_receipts(self):
        f=self.f
        source=f.ask("engineering","Start a review, ask me about examples and confirm the date.")
        question="Should I use example A?"
        self.assertTrue(f.tick(signal="owner",report=question,task=TASK,other_answer=EXTRA))
        f.restart()
        self.assertEqual(self.answer("dm:engineering",[source]),"Task queued.\n\n"+EXTRA)
        self.assertEqual(f.one("SELECT body FROM org_events WHERE kind='owner' AND attention=1")[0],question)
        self.assertEqual(f.one("SELECT count(*) FROM org_sessions")[0],1)

    def test_private_answer_does_not_accompany_a_delegated_decision(self):
        from studio import org_decisions
        f=self.f
        with store.database(f.path,write=True) as db:
            org_decisions.configure(db,f.now,{"enabled":True})
        source=f.ask("engineering","Start a review. Ask Aster about examples. Confirm our private date.")
        question="Should I use example A?"
        self.assertTrue(f.tick(signal="delegate",report=question,task=TASK,other_answer=EXTRA))
        f.restart()
        self.assertEqual(self.answer("dm:engineering",[source]),"Task queued.\n\n"+question+"\n\n"+EXTRA)
        self.assertTrue(f.tick(after=5,team_decision=dict(action="resolve",body="Choose A.")))
        self.assertEqual(f.sent[-1]["you"]["id"],"coordinator")
        self.assertEqual(f.sent[-1]["decision_request"]["body"],question)
        self.assertNotIn(EXTRA,str(f.sent[-1]))

    def delegate_receipt(self,*parts,**fields):
        from studio import org_decisions
        f=self.f
        with store.database(f.path,write=True) as db:
            org_decisions.configure(db,f.now,{"enabled":True})
        source=f.ask("engineering","Handle the request, ask Aster about examples and confirm our private date.")
        question="Should I use example A?"
        title="Choice of example"
        self.assertTrue(f.tick(signal="delegate",title=title,report=question,other_answer=EXTRA,**fields))
        f.restart()
        text=self.answer("dm:engineering",[source])
        for part in (*parts,EXTRA):
            self.assertEqual(text.count(part),1,text)
        self.assertEqual(f.one("SELECT count(*) FROM org_sessions")[0],int(bool(fields.get("task",{}).get("kind"))))
        self.assertTrue(f.tick(after=5,team_decision=dict(action="resolve",body="Choose A.")))
        packet=f.sent[-1]
        self.assertEqual(packet["you"]["id"],"coordinator")
        request=packet["decision_request"]
        self.assertEqual((request["title"],request["body"]),(title,question))
        self.assertNotIn(EXTRA,str(packet))
        self.assertFalse(f.rows("SELECT 1 FROM org_chat_answers WHERE report=?",request["event_id"]))

    def test_delegated_question_is_separate_from_task_guide_and_skill_receipts(self):
        from tests import test_org_skills as skills
        self.delegate_receipt("Task queued","Shared team guide","Skill #1",task=TASK,guide=GUIDE,
                              skill=skills.action(**skills.PROPOSE))

    def test_independent_answer_survives_guide_with_no_task_and_failed_delivery(self):
        self.delegate_receipt("Shared team guide","couldn't deliver",task=dict(TASK,kind=""),guide=GUIDE,
                              messages=[scripted.mail("unknown")])

    def test_inbox_receipt_and_answer_stay_private_without_a_task(self):
        from studio import cloud_mail
        cloud_mail.configure(self.f.path,"botsinbox:auxpow",1,True,self.f.now)
        self.delegate_receipt("queued",task=dict(TASK,kind=""),inbox_for="auxpow")

    def test_meet_receipt_and_answer_stay_private_without_a_task(self):
        from studio import org_attendance
        from tests.test_org_attendance import event
        f=self.f
        invite=event("engineering",f.now)
        with store.database(f.path,write=True) as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                       VALUES('engineering','email','agentmail','engineering',?,'test',?)""",(invite.address,f.now))
            org_attendance.sync(db,{"engineering":invite},f.now)
        self.delegate_receipt("Meet status",task=dict(TASK,kind=""),meet_action="none",meet_status=True)

    def test_missing_attachment_holds_only_the_decision(self):
        from studio import org_decisions
        f=self.f
        with store.database(f.path,write=True) as db:
            org_decisions.configure(db,f.now,{"enabled":True})
        source=f.ask("engineering","Send the example to Aster and check the date.")
        self.assertTrue(f.tick(signal="delegate",decision_work=-1,report="Sent the example.",
                               task=TASK,guide=GUIDE,other_answer=EXTRA))
        f.restart()
        body=self.answer("dm:engineering",[source])
        self.assertNotIn("Sent the example.",body)
        for part in ("Task queued","Shared team guide","Save a deliverable",EXTRA):
            self.assertEqual(body.count(part),1)
        self.assertFalse(f.rows("SELECT 1 FROM org_decision_queue"))

    def staffing_receipt(self,*,permitted):
        from studio import org_decisions
        from tests.test_org_management import proposal
        f=self.f
        actor="engineering-team"
        f.update("UPDATE org_control SET staffing=1")
        f.update("UPDATE org_minds SET next_at=?",f.now+2*store.DAY)
        with store.database(f.path,write=True) as db:
            org_decisions.configure(db,f.now,{"enabled":True})
        if permitted:
            idle=dict(TASK,kind="")
            f.ask(actor,"Check in with RPC.")
            self.assertTrue(f.tick(task=idle,management=proposal("coach","rpc")))
            coach=f.one("SELECT id FROM org_events WHERE kind='coach'")[0]
            update=dict(scripted.mail(actor,"I need help testing."),check_in=coach)
            self.assertTrue(f.tick(after=5,task=idle,messages=[update]))
            self.assertTrue(f.tick(after=5,task=idle))
            f.now+=store.DAY+5
        source=f.ask(actor,"Replace RPC, check the examples and confirm the date.")
        claim="The RPC seat is now vacant."
        question="Which example should we check?"
        self.assertTrue(f.tick(after=5,management=proposal("replace","rpc"),task=TASK,guide=GUIDE,
                               title=claim,report=question,signal="delegate",other_answer=EXTRA,
                               memory=claim,team_lesson=claim))
        f.restart()
        text=self.answer("dm:"+actor,[source])
        self.assertEqual(bool(f.one("SELECT active FROM org_members WHERE id='rpc'")[0]),not permitted)
        self.assertEqual(f.one("SELECT count(*) FROM org_sessions")[0],int(permitted))
        self.assertFalse(f.rows("SELECT 1 FROM org_notes WHERE body=?",claim))
        self.assertFalse(f.rows("SELECT 1 FROM org_events WHERE title=? OR instr(body,?)",claim,claim))
        if not permitted:
            self.assertIn("team is unchanged",text)
            self.assertFalse(f.rows("SELECT 1 FROM org_decision_queue"))
            self.assertNotIn(EXTRA,text)
            return
        for part in ("took over from","Task queued","Shared team guide",EXTRA):
            self.assertEqual(text.count(part),1)
        self.assertTrue(f.tick(after=5,team_decision=dict(action="resolve",body="Choose A.")))
        request=f.sent[-1]["decision_request"]
        self.assertEqual(request["body"],question)
        self.assertIn("took over from",request["title"])
        self.assertNotIn(EXTRA,str(f.sent[-1]))

    def test_committed_succession_and_guide_stay_separate_from_the_question(self):
        self.staffing_receipt(permitted=True)

    def test_held_succession_does_not_delegate_or_stage_a_task(self):
        self.staffing_receipt(permitted=False)

    def test_existing_compute_corrects_the_claim_and_keeps_a_second_answer(self):
        from studio import org_compute, org_fleet
        f=self.f
        plan=dict(action="cpu",job=0,purpose="Public sample",program="print(4)")
        with store.database(f.path,write=True) as db:
            org_fleet.sample(db,"fixture",1,"Fixture CPU",f.now,{},offer=True)
            org_compute.install(db)
            who=store.member(db,"marketing")
            context={}
            org_compute.attach(db,who,f.now,context,dict(properties={},required=[]))
            self.assertIsNotNone(org_compute.stage(db,who,100,f.now,context,plan))
        source=f.ask("coordinator","Run the public sample and confirm the date.")
        self.assertTrue(f.tick(task=dict(TASK,kind=""),compute=plan,report=CLAIM,
                               other_answer=EXTRA,follow_up=HINT))
        body=self.answer("dm:coordinator",[source])
        self.assertIn("already underway",body)
        self.assertNotIn(CLAIM,body)
        self.assertTrue(body.endswith(EXTRA))
        self.assertEqual(f.one("SELECT count(*) FROM org_compute")[0],1)

    def failed_delivery(self,group):
        f=self.f
        source=self.group() if group else f.ask("coordinator","Ask Engineering, run the review and check the date.")
        self.assertTrue(f.tick(task=TASK,report=CLAIM,other_answer=EXTRA,follow_up=HINT,
            messages=[scripted.mail("engineering",text) for text in ("First.","Second.","Third.")],
            **(dict(group_reply=CLAIM) if group else {})))
        body=self.answer("group:1" if group else "dm:coordinator",[source])
        self.assertIn("couldn't deliver",body)
        self.assertEqual(body.count(EXTRA),1)
        self.assertNotIn(CLAIM,body)
        self.assertEqual("Two messages" in body,not group)
        self.assertFalse(f.rows("SELECT id FROM org_events WHERE kind='handoff' AND instr(body,?)",EXTRA))

    def test_private_delivery_failure(self):
        self.failed_delivery(False)

    def test_group_delivery_failure(self):
        self.failed_delivery(True)

    def test_reader_never_receives_execution_or_paired_execution_instructions(self):
        f=self.f
        test_org_readers.start_panel(f.path)
        f.ask("spanish-glossary","What did you notice?")
        def reply(name,model,context,schema,instructions,*,before_send,**kwargs):
            self.assertTrue(context["simulation"])
            self.assertFalse({"task","compute","steer"} & schema["properties"].keys())
            self.assertNotIn("With a task, compute or steering request",instructions)
            before_send()
            return test_org_readers.answer(),scripted.USAGE
        f.request.side_effect=reply
        self.assertTrue(f.tick())
        self.assertFalse(f.rows("SELECT id FROM org_sessions"))

class PairedSources(TestCase):
    def check_receipt(self,fragment,*,group=False,independent=False,**fields):
        from studio import org_decisions
        from tests import test_org_review_memory as review
        t=review.ReviewMemory()
        self.addCleanup(t.doCleanups)
        t.setUp()
        f=t.f
        job,source=t.result()
        with store.database(f.path,write=True) as db:
            org_decisions.configure(db,f.now,{"enabled":True})
            name=store.member(db,t.boss)["name"]
        ask="Which client passed the check? Also handle the editing request."
        if group:
            room=f.owner_action("create_group",title="Check",members=[t.boss,"marketing"])["group_id"]
            ident=f.owner_action("group_message",group_id=room,revision=1,body="@"+name+" "+ask)["event_id"]
            thread="group:"+str(room)
        else:
            ident=f.ask(t.boss,ask)
            thread="dm:"+t.boss
        answer=EXTRA if independent else review.FACT
        t.turn(t.boss,signal="delegate",quality=review.q.vote(job),report="Which example should we use?",
               other_answer=answer,**fields)
        self.assertEqual(f.one("SELECT status FROM org_quality WHERE job=?",job)[0],"met")
        with store.database(f.path) as db:
            item=org_chat.history(db,f.now,thread)["items"][-1]
            self.assertEqual(item["answers"],[ident])
            self.assertIn(fragment,item["body"])
            self.assertEqual(item["body"].count(answer),1)
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE kind='delegate' AND instr(body,?)",
                                        (answer,)).fetchone())
        t.withdraw(source)
        f.restart()
        with store.database(f.path) as db:
            item=org_chat.history(db,f.now+2,thread)["items"][-1]
            self.assertEqual(bool(item.get("held")),not independent)
            self.assertNotIn(review.FACT,item["body"])
            if independent:
                self.assertIn(EXTRA,item["body"])
            self.assertIsNone(org_decisions.pending(db,f.now+2))

    def test_refused_task_reply_keeps_the_approved_quote_bound(self):
        self.check_receipt("No task started",task=dict(TASK,cents=3000))

    def test_held_guide_reply_keeps_the_approved_quote_bound(self):
        self.check_receipt("Guide held",task=TASK,guide=dict(GUIDE,url="bad url"))

    def test_failed_message_keeps_the_private_quote_bound(self):
        self.check_receipt("couldn't deliver",task=TASK,messages=[scripted.mail("unknown")])

    def test_failed_group_keeps_its_quote_bound(self):
        self.check_receipt("couldn't deliver",group=True,task=TASK,guide=GUIDE,messages=[scripted.mail("unknown")])

    def test_independent_answer_survives_withdrawal_of_only_the_decision_source(self):
        self.check_receipt("Shared team guide",independent=True,task=TASK,guide=GUIDE)
