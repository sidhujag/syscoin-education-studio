"""Private owner decisions and coaching use the real scheduler and a scripted transport."""

from concurrent.futures import ThreadPoolExecutor
import json
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_briefing, cloud_view, org_chat, org_coordination, org_decisions
from studio import org_store as store, org_work, organization
from tests import test_org_runtime as scripted
from tests.test_org_management import decide, proposal


QUESTION="Should our build stay in internal review or move to public release?"
RECOMMEND="Keep it in internal review. Should the team wait for the next build?"
DIRECTION="Keep this version internal."


class Decisions(TestCase):
    def setUp(self):
        self.f=f=scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.update("UPDATE org_minds SET next_at=?,review_at=0",f.now+store.DAY)
        with store.database(f.path,write=True) as db:
            org_decisions.configure(db,f.now,{"enabled":True})

    def inbox(self):
        with store.database(self.f.path) as db:
            db.execute("PRAGMA query_only=ON")
            return org_chat.inbox(db,self.f.now)

    def work(self):
        return [i for i in cloud_briefing.read(self.f.swarm,self.f.now)["items"] if i["category"]=="Decision"]

    def request(self,actor="engineering",*,draft=False):
        f=self.f
        f.update("UPDATE org_minds SET next_at=? WHERE id=?",f.now,actor)
        self.assertTrue(f.tick(after=5,signal="delegate",title="Build decision",report=QUESTION,
                               decision_work=-1 if draft else 0,
                               deliverable=scripted.BRIEF if draft else {}))
        self.assertEqual(f.sent[-1]["you"]["id"],actor)
        return f.one("SELECT max(id) FROM org_events WHERE kind='delegate'")[0]

    def escalate(self,actor="engineering",**options):
        event=self.request(actor,**options)
        f=self.f
        self.assertTrue(f.tick(after=5,team_decision=dict(action="escalate",body=RECOMMEND),
                               signal="owner",title="Pending",report="Waiting on the owner."))
        self.assertEqual(f.sent[-1]["you"]["id"],"coordinator")
        self.assertEqual(f.sent[-1]["decision_request"]["event_id"],event)
        return next(i for i in self.work() if i["id"]==event)

    def test_decisions_follow_the_current_coordinator(self):
        f = self.f
        former = f.one("SELECT name FROM org_members WHERE id='coordinator'")[0].split()[0]
        f.update("UPDATE org_members SET name=? WHERE id='coordinator'", "Ty Neri")
        with store.database(f.path) as db:
            manager = store.member(db, "engineering")
            schema = {"properties":{"signal":{"enum":[]}}}
            guide = org_decisions.attach(db, manager, {}, schema, f.now)
        self.assertNotIn(former, guide)
        self.assertNotIn(former, store.DEFAULT_GOAL)
        self.assertIn("coordinator", guide)
        self.escalate()
        self.assertEqual(f.sent[-1]["you"]["name"], "Ty Neri")

    def payload(self,item):
        return dict(action="decision",request_id="owner."+str(item["id"]),event_id=item["id"],
            member_id=item["lead_id"],work_id=item["work_id"],work_version=item["work_version"],
            revision=item["revision"],version=self.f.one("SELECT version FROM org_control")[0],body=DIRECTION)

    def answer(self,payload):
        return organization.act(self.f.swarm,payload,now=self.f.now)

    def separate_receipt(self,receipt,**result):
        f=self.f
        private="Our meeting is on Friday."
        source=f.ask("engineering","Handle the request, ask Aster about examples and confirm our date.")
        self.assertTrue(f.tick(signal="delegate",title="Build decision",report=QUESTION,other_answer=private,**result))
        f.restart()
        with store.database(f.path) as db:
            item=org_chat.history(db,f.now,"dm:engineering")["items"][-1]
        self.assertEqual(item["answers"],[source])
        self.assertIn(receipt,item["body"])
        self.assertEqual(item["body"].count(private),1)
        self.assertTrue(f.tick(after=5,team_decision=dict(action="resolve",body="Choose A.")))
        packet=f.sent[-1]
        request=packet["decision_request"]
        self.assertEqual((request["title"],request["body"]),("Build decision",QUESTION))
        self.assertNotIn(private,str(packet))
        self.assertFalse(f.rows("SELECT 1 FROM org_chat_answers WHERE report=?",request["event_id"]))

    def test_permission_question_reaches_the_owner_alongside_an_independent_receipt(self):
        from studio import cloud_mail
        f=self.f
        cloud_mail.configure(f.path,"botsinbox:auxpow",1,True,f.now)
        key=f.ask("engineering","Ask before publishing. Request a mailbox for Bina. Is the date set?")
        self.assertTrue(f.tick(signal="owner",title="Approval to publish",report=QUESTION,
                    inbox_for="auxpow",inbox_question=key,other_answer="Workshop is on Friday."))
        f.restart()
        with store.database(f.path) as db:
            history=org_chat.history(db,f.now,"dm:engineering")["items"]
            attention=db.execute("SELECT title,body FROM org_events WHERE attention=1 AND member_id='engineering'")
            self.assertEqual([tuple(row) for row in attention],[("Approval to publish",QUESTION)])
        self.assertEqual(sum(i["body"]==QUESTION for i in history),1)
        reply,=[r["body"] for r in history if key in r["answers"]]
        self.assertIn("queued",reply)
        self.assertIn("Workshop is on Friday.",reply)
        self.assertNotIn(QUESTION,reply)

    def test_inbox_receipt_does_not_replace_the_question_or_relay_the_private_answer(self):
        from studio import cloud_mail
        cloud_mail.configure(self.f.path,"botsinbox:auxpow",1,True,self.f.now)
        self.separate_receipt("queued",inbox_for="auxpow")

    def test_meet_status_stays_separate_from_a_delegated_question(self):
        from studio import org_attendance
        from tests.test_org_attendance import event
        f=self.f
        invite=event("engineering",f.now)
        with store.database(f.path,write=True) as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                       VALUES('engineering','email','agentmail','engineering',?,'test',?)""",(invite.address,f.now))
            org_attendance.sync(db,{"engineering":invite},f.now)
        self.separate_receipt("Meet status",meet_action="none",meet_status=True)

    def test_reopen_read_without_answering_then_return_one_private_direction(self):
        f=self.f
        item=self.escalate()
        f.restart()
        self.assertEqual(self.inbox(),cloud_view.snapshot(f.swarm,f.now,owner=True)["inbox"])
        self.assertNotIn("inbox",cloud_view.snapshot(f.swarm,f.now))
        self.assertNotIn(QUESTION,json.dumps(cloud_view.snapshot(f.swarm,f.now)))
        inbox=self.inbox()
        self.assertEqual(inbox["unread"],1)
        entry,=inbox["latest"]
        self.assertEqual((entry["kind"],entry["id"],entry["sender"]),("decision",item["revision"],"engineering"))
        self.assertEqual(cloud_briefing.details(f.swarm,entry["thread"],f.now),item)
        self.assertEqual((item["question"],item["recommendation"]),(QUESTION,RECOMMEND))
        self.assertEqual(self.inbox(),inbox)
        self.assertEqual(f.usage()["calls"],2)
        self.assertFalse(f.tick(after=5))
        saved=self.payload(item)
        response=self.answer(saved)
        f.restart()
        self.assertEqual(response,self.answer(saved))
        with self.assertRaises(store.Conflict):
            self.answer(dict(saved,body="Different answer."))
        with self.assertRaises(store.Conflict):
            self.answer(dict(saved,request_id="duplicate"))
        self.assertEqual(self.inbox()["unread"],0)
        self.assertFalse(self.work())
        with self.assertRaises(store.Conflict):
            cloud_briefing.details(f.swarm,entry["thread"],f.now)
        with store.database(f.path) as db:
            history=org_chat.history(db,f.now,"dm:engineering")["items"]
            self.assertEqual(org_chat.unseen(db),0)
            self.assertEqual(org_chat.index(db,f.now)["items"][0]["unread"],0)
            self.assertEqual(history[-1]["reply"]["id"],item["id"])
            self.assertEqual(history[-1]["body"],DIRECTION)
        self.assertTrue(f.tick(after=5,report="Still internal."))
        self.assertEqual(f.sent[-1]["you"]["id"],"engineering")
        answer,=f.sent[-1]["messages"]
        self.assertEqual((answer["sender"],answer["kind"],answer["body"]),("owner","decision",DIRECTION))
        self.assertEqual((answer["answers"]["id"],answer["answers"]["body"]),(item["id"],QUESTION))
        self.assertEqual(f.one("SELECT count(*) FROM org_events WHERE kind='decision' AND member_id='owner'")[0],1)
        self.assertFalse(f.tick(after=5))

    def test_unrouted_legacy_recommendation_is_available_on_first_stopped_read(self):
        f=self.f
        item=self.escalate(draft=True)
        f.update("UPDATE org_events SET peer_id=NULL,work_id=NULL WHERE id=?",item["revision"])
        f.stop()
        for _ in range(2):
            self.assertEqual(self.inbox()["unread"],1)
            self.assertEqual(self.work(),[item])
            f.restart()
        result=self.answer(self.payload(item))
        self.assertEqual(f.one("SELECT work_id FROM org_events WHERE id=?",result["event_id"])[0],item["work_id"])
        self.assertFalse(f.tick(after=5))
        self.assertEqual(f.usage()["calls"],2)

    def test_same_title_decisions_are_independent_even_if_one_dm_is_read(self):
        f=self.f
        f.ask("engineering","Please ask about the build.")
        first=self.escalate()
        second=self.escalate()
        with store.database(f.path,write=True) as db:
            org_chat.seen(db,dict(thread="dm:engineering",through=first["id"]))
        self.assertEqual([r["id"] for r in self.inbox()["latest"]],[second["revision"],first["revision"]])
        with self.assertRaises(store.Conflict):
            self.answer(dict(self.payload(first),revision=second["revision"]))
        self.answer(self.payload(second))
        self.assertEqual(self.work(),[first])
        self.assertEqual(self.inbox()["unread"],1)

    def test_lost_private_delivery_rolls_back_and_racing_tabs_commit_only_once(self):
        f=self.f
        item=self.escalate()
        payload=self.payload(item)
        with patch.object(store,"event",side_effect=RuntimeError("offline fault")),self.assertRaises(RuntimeError):
            self.answer(payload)
        self.assertEqual(self.work(),[item])
        self.assertEqual(f.one("SELECT count(*) FROM org_chat_log")[0],0)
        def send(index):
            try:
                return self.answer(dict(payload,request_id=f"tab{index}"))["event_id"]
            except store.Conflict:
                return None
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(len(list(filter(None,pool.map(send,range(4))))),1)
        self.assertEqual(f.one("SELECT count(*) FROM org_events WHERE member_id='owner' AND kind='decision'")[0],1)

    def test_the_attached_work_only_is_delivered_and_its_private_source_stays_out_of_work(self):
        f=self.f
        item=self.escalate(draft=True)
        payload=self.payload(item)
        work=cloud_briefing.details(f.swarm,"decision:"+str(item["id"]),f.now)["work"]
        self.assertEqual(work,dict(body=scripted.BRIEF["body"],title=scripted.BRIEF["title"]))
        for edits in (dict(work_id=0),dict(work_version=0),dict(member_id="marketing"),dict(revision=item["id"])):
            with self.assertRaises(store.Conflict):
                self.answer(dict(payload,**edits))
        self.answer(dict(payload,body="Keep the build internal. Do not include Work #888."))
        self.assertTrue(f.tick(after=5))
        answer,=f.sent[-1]["messages"]
        self.assertNotIn("work_unavailable",answer)
        self.assertEqual(answer["work_id"],item["work_id"])
        self.assertEqual(f.sent[-1]["my_work"]["inspect"]["id"],item["work_id"])

    def test_decision_can_select_an_earlier_draft_without_attaching_unrelated_new_work(self):
        f=self.f
        with store.database(f.path,write=True) as db:
            author=store.member(db,"engineering")
            work=org_work.save(db,f.now,author,org_work.prepare(dict(scripted.BRIEF,revision_of=0),{}),[])
        f.update("UPDATE org_minds SET next_at=? WHERE id='engineering'",f.now)
        self.assertTrue(f.tick(after=5,signal="delegate",title="Build decision",report=QUESTION,decision_work=work,
                               deliverable=dict(kind="brief",title="A different task",body="Unrelated notes.")))
        self.assertTrue(f.tick(after=5,team_decision=dict(action="escalate",body=RECOMMEND)))
        item,=self.work()
        self.assertEqual(item["work_id"],work)
        self.assertEqual(f.sent[-1]["my_work"]["inspect"]["id"],work)
        self.assertNotIn("Unrelated notes.",json.dumps(f.sent[-1]))
        self.assertEqual(cloud_briefing.details(f.swarm,"decision:"+str(item["id"]),f.now)["work"]["title"],
                         scripted.BRIEF["title"])

    def test_unselected_work_is_not_an_implicit_decision_attachment(self):
        f=self.f
        f.update("UPDATE org_minds SET next_at=? WHERE id='engineering'",f.now)
        self.assertTrue(f.tick(after=5,signal="delegate",title="Build decision",report=QUESTION,
                               decision_work=0,deliverable=scripted.BRIEF))
        self.assertTrue(f.tick(after=5,team_decision=dict(action="escalate",body=RECOMMEND)))
        self.assertNotIn("inspect",f.sent[-1]["my_work"])
        self.assertEqual(self.work()[0]["work_id"],0)

    def test_a_new_revision_cannot_be_answered_from_the_old_card(self):
        f=self.f
        item=self.escalate(draft=True)
        with store.database(f.path,write=True) as db:
            next_work=org_work.prepare(dict(scripted.BRIEF,revision_of=item["work_id"]),{})
            org_work.save(db,f.now,store.member(db,"engineering"),next_work,[])
        f.restart()
        self.assertFalse(self.work())
        self.assertEqual(self.inbox()["unread"],0)
        with self.assertRaises(store.Conflict):
            self.answer(self.payload(item))

    def test_answer_follows_the_asker_across_a_manager_change(self):
        f=self.f
        item=self.escalate("protocol")
        old=self.payload(item)
        with store.database(f.path,write=True) as db:
            successor=store.retire(db,f.now,store.member(db,"engineering"),"Change lead.",True)
        with self.assertRaises(store.Conflict):
            self.answer(old)
        self.assertEqual(self.work(),[item])
        result=self.answer(self.payload(item))
        recipient=f.one("SELECT peer_id FROM org_events WHERE id=?",result["event_id"])[0]
        self.assertEqual(recipient,"protocol")
        self.assertNotEqual(recipient,successor)

    def test_replacing_the_asker_does_not_transfer_the_private_question(self):
        f=self.f
        item=self.escalate()
        with store.database(f.path,write=True) as db:
            successor=store.retire(db,f.now,store.member(db,"engineering"),"Change lead.",True)
        self.assertFalse(self.work())
        self.assertFalse(self.inbox()["latest"])
        for target in (successor,item["lead_id"]):
            with self.assertRaises(store.Conflict):
                self.answer(dict(self.payload(item),member_id=target))

    def test_archived_source_on_question_work_or_recommendation_is_withheld(self):
        f=self.f
        item=self.escalate(draft=True)
        with store.database(f.path,write=True) as db:
            project=org_coordination.create(db,f.now,dict(track="engineering",title="Release",body="Check."))["project_id"]
            rev=org_coordination.brief(db,project)["revision"]
            org_coordination.owner_review(db,f.now,dict(project_id=project,revision=rev,decision="archive"))
        for family,ref in (("event",item["id"]),("work",item["work_id"]),("event",item["revision"])):
            f.update("INSERT INTO org_brief_links VALUES(?,?,?)",family,ref,project)
            self.assertEqual(self.inbox()["unread"],0)
            self.assertFalse(self.work())
            with self.assertRaises(store.Conflict):
                cloud_briefing.details(f.swarm,"decision:"+str(item["id"]),f.now)
            with self.assertRaises(store.Conflict):
                self.answer(self.payload(item))
            f.update("DELETE FROM org_brief_links WHERE family=? AND ref=?",family,ref)
        self.assertEqual(self.work(),[item])

    def test_escalation_replay_cannot_create_a_second_owner_item(self):
        f=self.f
        item=self.escalate()
        with store.database(f.path,write=True) as db,self.assertRaises(store.Conflict):
            org_decisions.answer(db,f.now,f.sent[-1],dict(team_decision=dict(action="escalate",body="Retry.")))
        self.assertEqual(self.work(),[item])
        self.assertEqual(f.one("SELECT count(*) FROM org_events WHERE kind='decision'")[0],1)

    def check_project_wake(self,*,follow_up):
        f=self.f
        with store.database(f.path,write=True) as db:
            project=org_coordination.create(db,f.now,
                dict(track="marketing",title="Example",body="Review the wording."),direct_marketing=True)["project_id"]
        item=self.escalate("marketing",draft=True)
        def due():
            return f.one("SELECT next_at FROM org_minds WHERE id='marketing'")[0]
        prior=due()
        self.answer(self.payload(item))
        self.assertLess(due(),prior)
        if follow_up:
            message=f.owner_action("message",member_id="marketing",body="Review tomorrow's agenda.")["event_id"]
        with store.database(f.path,write=True) as db:
            org_coordination.owner_review(db,f.now,dict(project_id=project,decision="archive",
                                         revision=org_coordination.brief(db,project)["revision"]))
        f.restart()
        if follow_up:
            self.assertTrue(f.tick(after=5))
            self.assertEqual([m["id"] for m in f.sent[-1]["messages"]],[message])
        else:
            self.assertEqual(due(),prior)
            self.assertFalse(f.tick(after=5))

    def test_archived_owner_direction_does_not_buy_an_empty_turn(self):
        self.check_project_wake(follow_up=False)

    def test_new_dm_keeps_its_wake_after_archive(self):
        self.check_project_wake(follow_up=True)

    def test_a_returned_brief_supersedes_the_question_without_forging_an_owner_answer(self):
        f=self.f
        first=self.escalate()
        second=self.escalate()
        third=self.escalate(draft=True)
        with store.database(f.path,write=True) as db:
            project=org_coordination.create(db,f.now,dict(track="engineering",title="Release",body="Check."))["project_id"]
            db.executemany("INSERT INTO org_brief_links VALUES(?,?,?)",
                [("event",first["id"],project),("event",second["revision"],project),("work",third["work_id"],project)])
            org_coordination.owner_review(db,f.now,dict(project_id=project,decision="return",body="Change the scope.",
                                          revision=org_coordination.brief(db,project)["revision"]))
        self.assertFalse(self.work())
        self.assertFalse(self.inbox()["unread"])
        for item in (first,second,third):
            with self.assertRaises(store.Conflict):
                self.answer(self.payload(item))
        self.assertFalse(f.rows("SELECT id FROM org_events WHERE member_id='owner' AND kind='decision'"))

    def test_changed_work_while_aster_is_thinking_cannot_commit_an_escalation(self):
        f=self.f
        event=self.request(draft=True)
        original=f.one("SELECT work_id FROM org_events WHERE id=?",event)[0]
        def revise():
            with store.database(f.path,write=True) as db:
                spec=org_work.prepare(dict(scripted.BRIEF,revision_of=original),{})
                org_work.save(db,f.now,store.member(db,"engineering"),spec,[])
        self.assertTrue(f.tick(after=5,during=revise,team_decision=dict(action="escalate",body=RECOMMEND)))
        self.assertEqual(f.one("SELECT status FROM org_turns WHERE member_id='coordinator'")[0],"interrupted")
        self.assertFalse(self.work())
        self.assertFalse(self.inbox()["unread"])
        self.assertFalse(f.rows("SELECT id FROM org_events WHERE kind='decision'"))

    def test_an_internal_direction_never_appears_as_an_owner_decision(self):
        f=self.f
        self.request()
        self.assertTrue(f.tick(after=5,team_decision=dict(action="resolve",body="Stay internal.")))
        self.assertFalse(self.work())
        self.assertFalse(self.inbox()["unread"])
        self.assertEqual(f.one("SELECT peer_id FROM org_events WHERE kind='handoff'")[0],"engineering")

    def check_failed_message(self,*,duplicate=False):
        f=self.f
        mail=scripted.mail("marketing","Review the release notes.")
        if duplicate:
            f.ask("engineering","Ask Marketing to check the draft.")
            self.assertTrue(f.tick(messages=[mail]))
            self.assertTrue(f.tick(after=5,report="Review started."))
        unread=self.inbox()["latest"]
        source=f.ask("engineering","Check the draft and ask Aster for a release decision.")
        self.assertTrue(f.tick(after=5,signal="delegate",title="Build decision",report=QUESTION,
            decision_work=-1 if duplicate else 0,deliverable=scripted.BRIEF if duplicate else {},
            messages=[mail if duplicate else dict(mail,attach_work=-1)],follow_up="Did Marketing respond?"))
        ident,title,body,work=f.one("SELECT id,title,body,work_id FROM org_events WHERE kind='delegate'")
        self.assertEqual((title,body),("Build decision",QUESTION))
        self.assertEqual(bool(work),duplicate)
        failure="Already sent" if duplicate else "Message held"
        self.assertEqual(f.one("SELECT reply_to FROM org_events WHERE kind='returned' AND title=?",failure)[0],ident)
        self.assertEqual(f.one("SELECT count(*) FROM org_events WHERE kind='handoff'")[0],int(duplicate))
        self.assertEqual(f.one("SELECT message FROM org_chat_answers WHERE report=?",ident)[0],source)
        self.assertEqual(f.one("SELECT result FROM org_turns ORDER BY id DESC LIMIT 1")[0],"Message delivery incomplete")
        f.restart()
        self.assertTrue(f.tick(after=5,team_decision=dict(action="escalate",body=RECOMMEND)))
        request=f.sent[-1]["decision_request"]
        self.assertEqual((request["event_id"],request["title"],request["body"],request["work_id"]),
                         (ident,title,QUESTION,work))
        f.restart()
        card,=self.work()
        self.assertEqual((card["id"],card["title"],card["question"],card["recommendation"],card["work_id"]),
                         (ident,title,QUESTION,RECOMMEND,work or 0))
        # A prior unread DM remains a separate receipt. Only the new question
        # changes from private mail to one actionable owner decision.
        inbox=self.inbox()
        self.assertEqual(inbox["unread"],1+len(unread))
        self.assertEqual(inbox["latest"][0]["id"],card["revision"])
        self.assertEqual(inbox["latest"][1:],unread)
        payload=self.payload(card)
        saved=self.answer(payload)
        f.restart()
        self.assertEqual(self.answer(payload),saved)
        self.assertEqual(self.inbox()["latest"],unread)

    def test_invalid_mail_attachment_does_not_replace_the_decision_question(self):
        self.check_failed_message()

    def test_duplicate_message_keeps_draft_and_prior_unread_dm_separate(self):
        self.check_failed_message(duplicate=True)

    def test_held_owner_staffing_direction_has_one_final_answer_and_no_retry(self):
        f=self.f
        actor="engineering-team"
        f.update("UPDATE org_control SET staffing=1")
        item=self.escalate(actor)
        payload=dict(self.payload(item),body="Replace the RPC engineer.")
        receipt=self.answer(payload)
        target=receipt["event_id"]
        before=f.usage()["calls"]
        attempt=proposal("replace","rpc")
        self.assertTrue(f.tick(after=5,management=attempt,report="I replaced the engineer."))
        for delay in (5,305,305):
            f.restart()
            self.assertEqual(self.answer(payload),receipt)
            self.assertFalse(f.tick(after=delay,management=attempt))
        self.assertEqual(f.usage()["calls"],before+1)
        self.assertEqual(f.one("SELECT unread FROM org_events WHERE id=?",target)[0],0)
        self.assertEqual(f.one("SELECT active FROM org_members WHERE id='rpc'")[0],1)
        entry=f.one("""SELECT status,charged,input_tokens,output_tokens FROM org_turns
                       WHERE member_id=? AND result='Staffing request held'""",actor)
        self.assertEqual(tuple(entry),("completed",1,*scripted.USAGE))
        with store.database(f.path) as db:
            result=org_chat.history(db,f.now,"dm:"+actor)["items"][-1]
        self.assertEqual(result["answers"],[target])
        self.assertIn("Hold a check-in",result["body"])
        self.assertNotIn("I replaced",result["body"])
        self.assertFalse(self.work())

    def test_a_new_dm_during_the_held_turn_still_wakes_its_own_answer(self):
        f=self.f
        actor="engineering-team"
        f.update("UPDATE org_control SET staffing=1")
        target=self.answer(dict(self.payload(self.escalate(actor)),body="Replace the RPC engineer."))["event_id"]
        side=[]
        self.assertTrue(f.tick(after=5,management=proposal("replace","rpc"),
                               during=lambda:side.append(f.ask(actor,"Who covers the release?"))))
        f.restart()
        self.assertTrue(f.tick(after=5,report="I do."))
        self.assertEqual([m["id"] for m in f.sent[-1]["messages"]],side)
        with store.database(f.path) as db:
            history=org_chat.history(db,f.now,"dm:"+actor)["items"]
        self.assertEqual([m["answers"] for m in history if m["answers"]],[[target],side])

    def check_mixed_hold(self,other,*,independent=False):
        from studio import cloud_provider, model
        from tests.test_cloud_provider import reply, response
        f=self.f
        actor="engineering-team"
        f.update("UPDATE org_control SET staffing=1")
        card=self.escalate(actor)
        if other=="decision":
            side=self.answer(self.payload(self.escalate(actor)))["event_id"]
        if other=="first":
            side=f.ask(actor,"What is your role?")
        target=self.answer(dict(self.payload(card),body="Replace the RPC engineer."))["event_id"]
        if other=="last":
            side=f.ask(actor,"What is your role?")
        f.restart()
        def strict(*args,**kwargs):
            result,usage=f.provider(*args,**kwargs)
            with patch.object(cloud_provider,"HTTPSConnection") as transport:
                http=transport.return_value
                http.getresponse.return_value=reply(response(result))
                provider=cloud_provider.Provider(lambda:"fixture")
                checked,_=provider(*args,output_tokens=3400,timeout=10,before_send=lambda:True)
                wire=json.loads(http.request.call_args.kwargs["body"])["text"]["format"]["schema"]
            choices=wire["properties"]["management"]
            self.assertCountEqual(choices["properties"]["for_owner"]["enum"],[0,target,side])
            self.assertIn("for_owner",choices["required"])
            self.assertTrue(model._matches(checked["management"],choices))
            self.assertFalse(model._matches(proposal("replace","rpc"),choices))
            self.assertFalse(model._matches(proposal("replace","rpc",for_owner=card["id"]),choices))
            return result,usage
        f.request.side_effect=strict
        change=proposal("replace","rpc",for_owner=0 if independent else target)
        self.assertTrue(f.tick(after=5,management=change))
        f.request.side_effect=f.provider
        waiting=[side] if not independent else sorted((target,side))
        self.assertEqual([m[0] for m in f.rows("SELECT id FROM org_events WHERE unread AND peer_id=? ORDER BY id",actor)],
                         waiting)
        hold=f.one("SELECT id FROM org_events WHERE kind='waiting' AND title='Staffing request held'")[0]
        self.assertEqual([m[0] for m in f.rows("SELECT message FROM org_chat_answers WHERE report=?",hold)],
                         [] if independent else [target])
        f.restart()
        self.assertTrue(f.tick(after=5,report="I lead this team."))
        self.assertEqual([m["id"] for m in f.sent[-1]["messages"]],waiting)
        if not independent:
            offered=f.request.call_args.args[3]["properties"]["management"]["properties"]
            self.assertEqual(offered["for_owner"],{"type":"integer"})
        self.assertFalse(f.tick(after=305))

    def check_single_hold(self,requested):
        f=self.f
        actor="engineering-team"
        f.update("UPDATE org_control SET staffing=1")
        question=f.ask(actor,"Hire another RPC engineer." if requested else "Who do you report to?")
        answer="I report to Mika Soren."
        change=proposal("hire",rank="staff",role="RPC engineer",region="Global",
                        for_owner=question if requested else 0)
        self.assertTrue(f.tick(after=5,management=change,report=answer))
        offered=f.request.call_args.args[3]["properties"]["management"]["properties"]
        self.assertEqual(offered["for_owner"],{"type":"integer"})
        f.restart()
        self.assertEqual(f.one("SELECT unread FROM org_events WHERE id=?",question)[0],int(not requested))
        if not requested:
            self.assertTrue(f.tick(after=5,report=answer))
        reply,=f.rows("""SELECT e.body FROM org_chat_answers a JOIN org_events e ON e.id=a.report
            WHERE a.message=?""",question)
        if requested:
            self.assertIn("already has that role",reply[0])
        else:
            self.assertEqual(reply[0],answer)

    def test_single_owner_question_survives_an_independent_failed_hire(self):
        self.check_single_hold(False)

    def test_single_requested_hire_gets_the_refusal_on_the_question(self):
        self.check_single_hold(True)

    def test_unknown_target_cannot_authorize_or_consume_a_single_question(self):
        f=self.f
        actor="engineering-team"
        f.update("UPDATE org_control SET staffing=1")
        question=f.ask(actor,"Who do you report to?")
        change=proposal("hire",rank="staff",role="RPC reliability engineer",region="Global",
                        for_owner=question+42)
        self.assertTrue(f.tick(after=5,management=change))
        f.restart()
        self.assertFalse(f.rows("SELECT id FROM org_members WHERE role='RPC reliability engineer'"))
        self.assertTrue(f.one("SELECT unread FROM org_events WHERE id=?",question)[0])
        self.assertTrue(f.tick(after=5,report="I report to Mika Soren."))
        self.assertEqual(len(f.rows("SELECT report FROM org_chat_answers WHERE message=?",question)),1)

    def test_held_decision_keeps_earlier_unrelated_dm_unread(self):
        self.check_mixed_hold("first")

    def test_held_decision_keeps_later_unrelated_dm_unread(self):
        self.check_mixed_hold("last")

    def test_held_decision_keeps_another_decision_unread(self):
        self.check_mixed_hold("decision")

    def test_independent_hold_cannot_claim_either_owner_input(self):
        self.check_mixed_hold("first",independent=True)

    def test_successful_hire_receipt_survives_a_failed_handoff(self):
        f=self.f
        f.update("UPDATE org_control SET staffing=1")
        key=f.ask("engineering","Hire a Glossary specialist. Send Marketing the example.")
        missing=dict(scripted.mail("marketing"),attach_work=-1)
        self.assertTrue(f.tick(after=5,management=scripted.HIRE,messages=[missing]))
        f.restart()
        with store.database(f.path) as db:
            items=org_chat.history(db,f.now,"dm:engineering")["items"]
            name=db.execute("SELECT name FROM org_members WHERE active AND role='Glossary specialist'").fetchone()[0]
        receipt,=[i["body"] for i in items if key in i["answers"]]
        self.assertIn(name+" joined",receipt)
        self.assertIn("couldn't deliver",receipt)

    def test_delegated_question_survives_a_verified_succession(self):
        f=self.f
        actor="engineering-team"
        f.update("UPDATE org_control SET staffing=1")
        f.update("UPDATE org_minds SET next_at=?,review_at=0",f.now+2*store.DAY)
        f.ask(actor,"Check in with RPC.")
        self.assertTrue(f.tick(after=5,management=proposal("coach","rpc")))
        coach=f.one("SELECT id FROM org_events WHERE kind='coach'")[0]
        self.assertTrue(f.tick(after=5,messages=[dict(scripted.mail(actor,"I need help testing."),check_in=coach)]))
        self.assertTrue(f.tick(after=5))
        f.now+=store.DAY+5
        source=f.ask(actor,"Replace RPC and ask Aster about the release.")
        self.assertTrue(f.tick(after=5,management=proposal("replace","rpc"),signal="delegate",
                        title="The seat is vacant",report=QUESTION))
        f.restart()
        with store.database(f.path) as db:
            answer,=[m for m in org_chat.history(db,f.now,"dm:"+actor)["items"] if source in m["answers"]]
        self.assertIn("took over from",answer["body"])
        self.assertNotIn(QUESTION,answer["body"])
        self.assertTrue(f.tick(after=5,team_decision=dict(action="resolve",body="Keep it internal.")))
        request=f.sent[-1]["decision_request"]
        self.assertEqual(request["body"],QUESTION)
        self.assertIn("took over from",request["title"])

    def staffing_replies(self,action,*,permitted=False,decision=False,independent=False):
        f=self.f
        actor="engineering-team"
        f.update("UPDATE org_control SET staffing=1")
        f.update("UPDATE org_minds SET next_at=?,review_at=0",f.now+2*store.DAY)
        if permitted:
            f.ask(actor,"Check in with RPC.")
            self.assertTrue(f.tick(after=5,management=proposal("coach","rpc")))
            coach=f.one("SELECT id FROM org_events WHERE kind='coach'")[0]
            f.restart()
            self.assertTrue(f.tick(after=5,messages=[dict(scripted.mail(actor,"I need a package runner."),
                                                       check_in=coach)]))
            self.assertTrue(f.tick(after=5,report="I'll check on the runner."))
            self.assertEqual(f.sent[-1]["messages"][0]["reply_to"],coach)
            f.now+=store.DAY+5
            f.restart()
        if decision:
            f.ask(actor,"Ask Aster to check my staffing decision.")
            card=self.escalate(actor)
        first=f.ask(actor,"What is your role?")
        instruction="Who owns packaging?" if independent else action.title()+" the RPC engineer."
        target=(self.answer(dict(self.payload(card),body=instruction))["event_id"]
                if decision else f.ask(actor,instruction))
        last=f.ask(actor,"Which team is yours?")
        f.restart()
        change=proposal(action,"rpc",for_owner=0 if independent else target)
        self.assertTrue(f.tick(after=5,management=change,report="I lead Engineering."))
        choices=f.request.call_args.args[3]["properties"]["management"]["properties"]["for_owner"]
        self.assertCountEqual(choices["enum"],[0,first,target,last])
        self.assertEqual(f.one("SELECT active FROM org_members WHERE id='rpc'")[0],int(not permitted))
        waiting=[first,target,last] if independent else [first,last]
        self.assertEqual([r[0] for r in f.rows("""SELECT id FROM org_events WHERE member_id='owner'
                         AND peer_id=? AND unread ORDER BY id""",actor)],waiting)
        receipt=f.one("""SELECT id,body FROM org_events WHERE member_id=? AND kind IN ('progress','waiting')
                         AND title IN ('Team change','Staffing request held')""",actor)
        expected=("took over" if action=="replace" else "left the team") if permitted else "check-in"
        self.assertIn(expected,receipt["body"])
        self.assertNotIn("I lead Engineering.",receipt["body"])
        self.assertEqual([r[0] for r in f.rows("SELECT message FROM org_chat_answers WHERE report=?",
                                             receipt["id"])],[] if independent else [target])
        f.restart()
        report="I manage Engineering, including packaging." if independent else "I manage the Engineering team."
        self.assertTrue(f.tick(after=5,report=report))
        self.assertEqual([m["id"] for m in f.sent[-1]["messages"] if m["sender"]=="owner"],waiting)
        f.restart()
        with store.database(f.path) as db:
            history=org_chat.history(db,f.now,"dm:"+actor)["items"]
        answer,=[r for r in history if first in r["answers"] or last in r["answers"]]
        self.assertCountEqual(answer["answers"],waiting)
        self.assertEqual(answer["body"],report)
        self.assertEqual(len([r for r in history if target in r["answers"]]),1)

    def test_held_staffing_between_two_dms_leaves_the_other_questions_open(self):
        self.staffing_replies("replace")

    def test_replacement_answers_only_the_selected_dm(self):
        self.staffing_replies("replace",permitted=True)

    def test_retirement_answers_only_the_selected_decision(self):
        self.staffing_replies("retire",permitted=True,decision=True)

    def test_independent_replacement_cannot_claim_any_dm(self):
        self.staffing_replies("replace",permitted=True,independent=True)

    def test_saved_reply_without_a_target_cannot_claim_a_pair_of_dms(self):
        f=self.f
        actor="engineering-team"
        pending=[f.ask(actor,"Which team is yours?"),f.ask(actor,"Do you manage RPC?")]
        self.assertTrue(f.tick(after=5,management=proposal("replace","rpc")))
        held=f.one("SELECT id FROM org_events WHERE title='Staffing request held' AND kind='waiting'")[0]
        self.assertFalse(f.rows("SELECT message FROM org_chat_answers WHERE report=?",held))
        f.restart()
        self.assertTrue(f.tick(after=5,report="I manage Engineering, including RPC."))
        self.assertEqual([m["id"] for m in f.sent[-1]["messages"]],pending)

    def test_coaching_keeps_the_combined_owner_reply(self):
        f=self.f
        actor="engineering-team"
        first=f.ask(actor,"Check in with RPC.")
        second=f.ask(actor,"Which team is yours?")
        self.assertTrue(f.tick(after=5,management=proposal("coach","rpc",for_owner=first),
                               report="I manage the Engineering team."))
        f.restart()
        with store.database(f.path) as db:
            answer=org_chat.history(db,f.now,"dm:"+actor)["items"][-1]
        self.assertCountEqual(answer["answers"],[first,second])
        self.assertIn("Manager check-in",answer["body"])
        self.assertIn("I manage the Engineering team.",answer["body"])

    def test_rejected_change_preserves_the_existing_reminder(self):
        f=self.f
        actor="engineering-team"
        f.update("UPDATE org_control SET staffing=1")
        self.answer(dict(self.payload(self.escalate(actor)),body="Replace the RPC engineer."))
        due=f.now+180
        f.update("INSERT INTO org_agenda(member_id,title,due_at,repeat_minutes) VALUES(?,?,?,0)",actor,"Weekly check",due)
        edit=dict(action="clear",id=f.one("SELECT id FROM org_agenda")[0],title="",minutes=0,repeat_minutes=0)
        self.assertTrue(f.tick(after=5,management=proposal("replace","rpc"),revisit_minutes=edit))
        f.restart()
        self.assertEqual(f.one("SELECT next_at FROM org_minds WHERE id=?",actor)[0],due)
        self.assertEqual(f.one("SELECT due_at FROM org_agenda")[0],due)
        self.assertTrue(f.tick(after=175))
        self.assertFalse(f.sent[-1]["messages"])
        self.assertEqual(f.sent[-1]["agenda"][0]["title"],"Weekly check")

    def check_decision_return(self,*,other=None,pinned=False,defer=False):
        f=self.f
        actor="engineering-team"
        card=self.escalate(actor,draft=pinned)
        if other=="first":
            f.ask(actor,"Who covers our platform team?")
        target=self.answer(dict(self.payload(card),body="Ask RPC whether the Windows tests passed."))["event_id"]
        if other=="last":
            f.ask(actor,"Who covers our platform team?")
        f.restart()
        mail=scripted.mail("rpc","Did Windows pass?")
        if other:
            mail["for_owner"]=target
        self.assertTrue(f.tick(after=5,report="I asked RPC.",messages=[mail]))
        self.assertEqual(len(f.sent[-1]["messages"]),2 if other else 1)
        handoff=f.one("SELECT event FROM org_chat_routes WHERE question=? AND member='rpc'",target)[0]
        if defer:
            side=f.ask("rpc","What is your role?")
            self.assertTrue(f.tick(after=5,report="I work on RPC."))
            self.assertEqual(f.one("SELECT unread FROM org_events WHERE id=?",side)[0],0)
            self.assertEqual(f.one("SELECT unread FROM org_events WHERE id=?",handoff)[0],1)
        f.restart()
        result="Windows passed in run 735."
        self.assertTrue(f.tick(after=5,messages=[scripted.mail(actor,result)]))
        self.assertEqual([m["id"] for m in f.sent[-1]["messages"]],[handoff])
        f.restart()
        self.assertTrue(f.tick(after=5,report=result))
        follow,=f.sent[-1]["owner_followups"]
        self.assertEqual((follow["id"],follow["event"],follow["result"]),(target,handoff,result))
        with store.database(f.path) as db:
            answer=org_chat.history(db,f.now,"dm:"+actor)["items"][-1]
        self.assertEqual((answer["body"],answer["answers"],answer["reply"]["id"]),(result,[target],target))
        self.assertFalse(f.tick(after=5))

    def test_return_to_owner_decision_after_recipient_interruption(self):
        self.check_decision_return(defer=True)

    def test_return_to_owner_decision_with_work(self):
        self.check_decision_return(pinned=True)

    def test_return_to_decision_before_unrelated_dm(self):
        self.check_decision_return(other="last")

    def test_return_to_decision_after_unrelated_dm(self):
        self.check_decision_return(other="first")

    def test_delegated_inbox_verification_returns_once_to_the_original_owner_decision(self):
        from studio import cloud_mail, org_mailbox
        f=self.f
        target=self.answer(dict(self.payload(self.escalate()),body="Have Protocol arrange Bina's inbox."))["event_id"]
        cloud_mail.configure(f.path,"agentmail:auxpow",1,True,f.now)
        self.assertTrue(f.tick(after=5,messages=[scripted.mail("protocol","Set up Bina's inbox and confirm.")]))
        handoff=f.one("SELECT event FROM org_chat_routes WHERE question=?",target)[0]
        f.restart()
        self.assertTrue(f.tick(after=5,inbox_for="auxpow",inbox_question=handoff,
                               messages=[scripted.mail("engineering","Waiting for verification.")]))
        f.restart()
        self.assertTrue(f.tick(after=5,report="Pending."))
        f.restart()
        address="verified@example.invalid"
        with store.database(f.path,write=True) as db:
            for offset in (1,2):
                org_mailbox.receipt(db,"auxpow",f.now+offset,address=address)
            history=org_chat.history(db,f.now+3,"dm:engineering")["items"]
            self.assertEqual([(m["reply_to"],m["answers"]) for m in history if address in m["body"]],
                             [(target,[target])])
            self.assertNotIn(address,str(org_chat.history(db,f.now+3,"dm:protocol")))


class Coaching(TestCase):
    def setUp(self):
        self.f=f=scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.update("UPDATE org_minds SET next_at=?,review_at=0",f.now+store.DAY)
        f.ask("engineering-team","Ask RPC to confirm release versions.")
        self.assertTrue(f.tick(messages=[scripted.mail("rpc","Confirm release versions?")]))
        self.assertTrue(f.tick(after=5,report="Checking the version."))
        self.check=f.sent[-1]["messages"][0]["id"]
        f.ask("engineering-team","Ask RPC for any roadblocks.")
        self.assertTrue(f.tick(after=10,management=proposal("coach","rpc")))
        self.coach=f.one("SELECT id FROM org_events WHERE kind='coach'")[0]

    def mail(self,body="I need help with release packages.",**fields):
        return {**scripted.mail("engineering-team",body),"answering":[],**fields}

    def staff(self,expected):
        with store.database(self.f.path,write=True) as db:
            def change():
                decide(db,"engineering-team",proposal("replace","rpc"),self.f.now+store.DAY+60)
            if expected:
                change()
                self.assertFalse(store.member(db,"rpc",active=False)["active"])
            else:
                with self.assertRaisesRegex(ValueError,"check-in"):
                    change()

    def test_ordinary_coaching_reply_is_not_lost_to_the_empty_open_check_list(self):
        f=self.f
        reply=self.mail()
        self.assertTrue(f.tick(after=5,messages=[reply]))
        packet=f.sent[-1]
        self.assertEqual(packet["coaching_request"]["id"],self.coach)
        self.assertEqual([r["id"] for r in packet["open_checks"]],[self.check])
        self.assertEqual(f.one("SELECT reply_to FROM org_events WHERE body=?",reply["body"])[0],self.coach)
        self.staff(False)  # Delivered to the manager but still unread.
        f.restart()
        self.assertTrue(f.tick(after=5))
        self.assertEqual(f.sent[-1]["you"]["id"],"engineering-team")
        self.assertEqual(f.sent[-1]["messages"][0]["answers"]["id"],self.coach)
        self.assertEqual(tuple(f.one("SELECT event,answer FROM org_chat_routes")),(self.check,None))
        self.staff(True)

    def test_answering_the_other_check_does_not_count_even_when_read(self):
        f=self.f
        self.assertTrue(f.tick(after=5,messages=[self.mail("Version confirmed.",answering=[self.check])]))
        self.assertTrue(f.tick(after=5))
        reply=f.one("SELECT unread,reply_to FROM org_events WHERE body='Version confirmed.'")
        self.assertEqual(tuple(reply),(0,self.check))
        self.staff(False)
        f.restart()
        f.ask("rpc","What is your role?")
        self.assertTrue(f.tick(after=5,messages=[dict(scripted.mail("engineering-team"),check_in=self.coach)]))
        self.assertEqual(f.sent[-1]["coaching_request"]["id"],self.coach)
        self.assertTrue(f.tick(after=5))
        self.assertEqual(f.one("SELECT count(*) FROM org_chat_routes")[0],1)
        self.staff(True)

    def test_same_recipient_can_get_separate_private_check_and_coaching_replies(self):
        f=self.f
        self.assertTrue(f.tick(after=5,messages=[self.mail("Confirmed.",check_in=0,answering=[self.check]),
                                                 self.mail("Waiting for access.",check_in=self.coach)]))
        sent=f.rows("SELECT id,reply_to FROM org_events WHERE member_id='rpc' AND kind='handoff' ORDER BY id")
        self.assertEqual([row["reply_to"] for row in sent],[self.check,self.coach])
        self.assertEqual(f.one("SELECT answer FROM org_chat_routes")[0],sent[0]["id"])
        self.assertTrue(f.tick(after=5))
        self.staff(True)

    def test_matching_text_does_not_merge_two_different_answers_or_repeat_one(self):
        f=self.f
        same="I need help with the release packages."
        self.assertTrue(f.tick(after=5,messages=[self.mail(same,check_in=0,answering=[self.check]),
                        self.mail(same,check_in=self.coach),self.mail(same,check_in=self.coach)]))
        answers=f.rows("SELECT id,reply_to FROM org_events WHERE member_id='rpc' AND kind='handoff' ORDER BY id")
        self.assertEqual([a["reply_to"] for a in answers],[self.check,self.coach])
        self.assertEqual(f.one("SELECT answer FROM org_chat_routes")[0],answers[0]["id"])
        self.assertTrue(f.tick(after=5))
        self.staff(True)

    def test_archiving_an_unread_reply_is_not_a_manager_read(self):
        f=self.f
        self.assertTrue(f.tick(after=5,messages=[self.mail(check_in=self.coach)]))
        reply=f.one("SELECT id FROM org_events WHERE member_id='rpc' AND kind='handoff'")[0]
        f.update("UPDATE org_chat_log SET thread='trash:'||thread WHERE event_id=?",reply)
        f.update("UPDATE org_events SET unread=0 WHERE id=?",reply)
        self.staff(False)
        f.update("UPDATE org_chat_log SET thread=substr(thread,7) WHERE event_id=?",reply)
        self.staff(False)  # Restore is not a read either.
        f.update("UPDATE org_events SET unread=1 WHERE id=?",reply)
        self.assertTrue(f.tick(after=5))
        self.staff(True)

    def test_simultaneous_new_check_and_coach_have_separate_ids_and_a_strict_wire_contract(self):
        from studio import cloud_provider
        from tests.test_cloud_provider import reply, response
        f=self.f
        f.update("UPDATE org_events SET unread=1 WHERE id=?",self.check)
        self.assertTrue(f.tick(after=5,messages=[self.mail(check_in=self.coach)]))
        self.assertEqual([r["id"] for r in f.sent[-1]["open_checks"]],[self.check])
        self.assertIsNone(f.one("SELECT answer FROM org_chat_routes")[0])
        args=f.request.call_args.args
        provider=cloud_provider.Provider(lambda:"fixture")
        with patch.object(cloud_provider,"HTTPSConnection") as transport:
            http=transport.return_value
            http.getresponse.return_value=reply(response(dict(title="Not a valid turn")))
            with self.assertRaises(cloud_provider.StepError):
                provider(*args,output_tokens=3400,timeout=10,before_send=lambda:True)
            schema=json.loads(http.request.call_args.kwargs["body"])["text"]["format"]["schema"]
        messages=schema["properties"]["messages"]["items"]
        private=next(i for i in messages.get("anyOf",[messages]) if "to" in i["properties"])
        self.assertIn("check_in",private["required"])
        self.assertIn("answering",private["required"])
        self.assertEqual(private["properties"]["check_in"]["enum"],[0,self.coach])

    def test_explicit_independent_mail_and_a_mixed_claim_cannot_count(self):
        f=self.f
        self.assertTrue(f.tick(after=5,messages=[self.mail("FYI only.",check_in=0),
                         self.mail("Mixed.",check_in=self.coach,answering=[self.check])]))
        self.assertTrue(f.tick(after=5))
        self.assertEqual(tuple(f.one("SELECT unread,reply_to FROM org_events WHERE body='FYI only.'")),(0,None))
        self.assertFalse(f.rows("SELECT id FROM org_events WHERE body='Mixed.'"))
        self.assertIsNone(f.one("SELECT answer FROM org_chat_routes")[0])
        self.staff(False)

    def test_a_new_check_in_during_the_turn_needs_its_own_response(self):
        f=self.f
        def coach_again():
            with store.database(f.path,write=True) as db:
                decide(db,"engineering-team",proposal("coach","rpc"),f.now)
        self.assertTrue(f.tick(after=5,during=coach_again,messages=[self.mail(check_in=self.coach)]))
        self.assertEqual(f.one("SELECT reply_to FROM org_events WHERE member_id='rpc' AND kind='handoff'")[0],self.coach)
        self.assertTrue(f.tick(after=5))
        self.staff(False)

    def test_a_held_reply_is_not_a_read_receipt(self):
        f=self.f
        self.assertTrue(f.tick(after=5,messages=[self.mail(check_in=self.coach)]))
        reply=f.one("SELECT id FROM org_events WHERE member_id='rpc' AND kind='handoff'")[0]
        with store.database(f.path,write=True) as db:
            project=org_coordination.create(db,f.now,dict(track="engineering",title="Release",body="Check."))["project_id"]
            org_coordination.owner_review(db,f.now,dict(project_id=project,decision="archive",
                                          revision=org_coordination.brief(db,project)["revision"]))
            db.execute("INSERT INTO org_brief_links VALUES('event',?,?)",(reply,project))
        self.assertTrue(f.tick(after=5))
        self.assertTrue(f.sent[-1]["messages"][0]["held_event"])
        self.staff(False)
