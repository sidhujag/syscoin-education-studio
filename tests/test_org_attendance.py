"""Attendance decisions across real scheduler, DM, group, tool and restart boundaries."""
import json
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_calendar, cloud_voice, org_attendance as attendance, org_chat, org_store as store
from tests import test_org_runtime as scripted

ACTOR="spanish-examples"
PEER="engineering"


def event(actor, now):
    return cloud_calendar.Invitation(actor,"room","https://meet.google.com/abc-defg-hij",now-30,now+900,
                                     actor+"@example.invalid")


def tool(action,reference="here",name="meet_attendance"):
    return dict(name=name,call_id="request_"+action,arguments=json.dumps(
        dict(action=action,reference=reference) if name=="meet_attendance" else {}))


class Attendance(TestCase):
    def setUp(self):
        self.f=f=scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.update("UPDATE org_minds SET next_at=?",f.now+86400)
        self.enterContext(patch("time.time",side_effect=lambda:f.now))
        self.service=SimpleNamespace(swarm=f.swarm,vault=SimpleNamespace(metadata=lambda:dict(configured=True,revision=1)),
                                     config=SimpleNamespace(deployment="test",model="test"),presence=lambda:(f.now,True))
        self.events={a:event(a,f.now) for a in (ACTOR,PEER)}
        with self.db(True) as db:
            db.executemany("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
               VALUES(?,'email','agentmail',?,?,'test',?)""",[(a,a,i.address,f.now) for a,i in self.events.items()])
        self.sync()

    def db(self, write=False):
        return store.database(self.f.path,write=write)

    def sync(self):
        with self.db(True) as db:
            return attendance.sync(db,self.events,self.f.now)

    def view(self,actor=ACTOR):
        with self.db() as db:
            return attendance.view(db,actor,self.f.now)

    def action(self,action,actor=ACTOR,reference=None):
        return cloud_voice.route(self.service,dict(action="meet",member=actor,intent=action,
            reference=reference or self.view(actor)["reference"]))["meet"]

    def join(self,actor=ACTOR):
        i=self.sync()[actor]
        cloud_voice.reserve(self.service,actor,i.ticket,room=i.room,expiry=i.end,invitation=i)
        cloud_voice.mark_live(self.service,i.ticket,"test")
        return i.ticket

    def say(self,ticket,task,meeting=True):
        return cloud_voice.process(self.service,ticket,{"tools":[task]},meeting=meeting)

    def mixed_leave(self,*,split=False,group=False,replace=False,review=False):
        from tests.test_org_management import proposal
        f=self.f
        ticket=self.join(PEER)
        f.update("UPDATE org_control SET staffing=1")
        role,region=f.one("SELECT role,region FROM org_members WHERE parent_id=? AND active ORDER BY id LIMIT 1",PEER)
        change=(proposal("replace","engineering-team") if replace else
                proposal("hire",rank="staff",role=role,region=region))
        meeting="Please leave the call for privacy. When's the workshop?"
        staffing="Replace the lead." if replace else "Hire another "+role+"."
        fields=dict(meet_action="leave",meet_status=False,management=change,report="Handled both.",
                    other_answer="The workshop starts at 10.")
        if review:
            from studio import org_sessions
            f.swarm.org_cloud_engineering=True
            model=f.swarm.org_api_model
            with self.db(True) as db:
                org_sessions.configure(db,f.now,dict(revision=0,daily=100,model=model,key_revision=1,
                    confirm_spend=True),model=model,key_revision=1)
            staffing+=" Start a separate copy review as well."
            fields.update(signal="progress",task=dict(kind="review",title="Copy",brief="Review the two examples.",
                         helpers=0,cents=5,verify="",targets=[]))
        if group:
            room=f.owner_action("create_group",title="Pali",members=[ACTOR,PEER])["group_id"]
            leave=f.owner_action("group_message",group_id=room,revision=1,
                                 body="@Mika "+meeting+" "+staffing)["event_id"]
            thread="group:"+str(room)
        else:
            thread="dm:"+PEER
            leave=f.ask(PEER,meeting if split else meeting+" "+staffing)
            if split:
                target=f.ask(PEER,staffing)
                fields["meet_request"]=leave
                change["for_owner"]=target
        self.assertTrue(f.tick(after=5,**fields))
        self.assertEqual(f.sent[-1]["you"]["id"],PEER)
        self.assertIn("leave",f.sent[-1]["meet"]["actions"])
        f.restart()
        self.assertEqual(self.view(PEER)["state"],"leaving")
        with self.db() as db:
            items=org_chat.history(db,f.now,thread)["items"]
            answers=[i["body"] for i in items if leave in i["answers"]]
            self.assertEqual(len(answers),1)
            self.assertIn("stay out",answers[0])
            self.assertIn("workshop starts at 10",answers[0])
            if split:
                self.assertNotIn("team is unchanged",answers[0])
                other,=[i["body"] for i in items if target in i["answers"]]
                self.assertNotIn("workshop",other)
                self.assertIn("team is unchanged",other)
            else:
                self.assertIn("team is unchanged",answers[0])
                if review:
                    self.assertFalse(db.execute("SELECT 1 FROM org_sessions").fetchone())
                    if group:
                        private=org_chat.history(db,f.now,"dm:"+PEER)["items"]
                        notice,=[i["body"] for i in private if i["member_id"]==PEER]
                        self.assertIn("check-in",notice)
                        self.assertIn("not sent",notice)
                        self.assertNotIn("workshop",notice)
                        self.assertNotIn("not sent",answers[0])
                    else:
                        self.assertIn("not sent",answers[0])
            if group:
                self.assertNotIn("check-in",answers[0])
        cloud_voice.end(self.service,ticket,departed=True,disrupted=True)
        f.restart()
        self.assertNotIn(PEER,self.sync())
        self.assertEqual(self.view(PEER)["state"],"staying out")
        self.assertFalse(f.tick(after=5))

    def test_duplicate_hire_cannot_roll_back_a_private_departure(self):
        self.mixed_leave()

    def test_held_replacement_cannot_roll_back_a_private_departure(self):
        self.mixed_leave(replace=True)

    def test_split_owner_requests_get_separate_receipts_in_one_turn(self):
        self.mixed_leave(split=True)

    def test_status_with_zero_change_id_answers_the_other_dm_once(self):
        from tests.test_org_management import proposal
        f=self.f
        f.update("UPDATE org_control SET staffing=1")
        question=f.ask(PEER,"Are you in Meet? When is the workshop?")
        target=f.ask(PEER,"Replace the team lead.")
        extra="Workshop at 3:20."
        self.assertTrue(f.tick(meet_action="none",meet_status=True,meet_request=0,other_answer=extra,
                               management=proposal("replace","engineering-team",for_owner=target)))
        f.restart()
        with self.db() as db:
            posts=org_chat.history(db,f.now,"dm:"+PEER)["items"]
            first,=[i["body"] for i in posts if i["answers"]==[question]]
            second,=[i["body"] for i in posts if i["answers"]==[target]]
            self.assertEqual(first.count(extra),1)
            self.assertIn("Meet status",first)
            self.assertNotIn("team is unchanged",first)
            self.assertIn("team is unchanged",second)
            self.assertNotIn("Meet status",second)
            self.assertNotIn(extra,second)
        self.assertFalse(f.tick(after=5))

    def test_unmatched_status_with_multiple_questions_defers_instead_of_guessing(self):
        from tests.test_org_management import proposal
        f=self.f
        target=f.ask(PEER,"Replace the team lead.")
        first=f.ask(PEER,"Are you attending Meet?")
        second=f.ask(PEER,"When is the workshop?")
        self.assertTrue(f.tick(meet_action="none",meet_status=True,meet_request=0,other_answer="Workshop at 3:20.",
                               management=proposal("replace","engineering-team",for_owner=target)))
        f.restart()
        with self.db() as db:
            posts=org_chat.history(db,f.now,"dm:"+PEER)["items"]
            self.assertEqual([i["answers"] for i in posts if i["answers"]],[[target]])
            self.assertEqual({i["id"] for i in posts if i["unread"]},{first,second})
            self.assertNotIn("Meet status",posts[-1]["body"])
            self.assertNotIn("3:20",posts[-1]["body"])
        self.assertTrue(f.tick(after=5,meet_action="none",meet_status=True,meet_request=first,
                               management=dict(for_owner=0),other_answer="Workshop at 3:20."))
        self.assertFalse(f.tick(after=5))

    def offer_reviews(self):
        from studio import org_sessions
        f=self.f
        f.swarm.org_cloud_engineering=True
        model=f.swarm.org_api_model
        with self.db(True) as db:
            org_sessions.configure(db,f.now,dict(revision=0,daily=100,model=model,key_revision=1,
                confirm_spend=True),model=model,key_revision=1)

    def test_refused_task_after_succession_stays_off_separate_status_reply(self):
        from tests.test_org_management import proposal
        from tests.test_org_paired_answers import TASK
        f=self.f
        f.update("UPDATE org_control SET staffing=1")
        f.update("UPDATE org_minds SET next_at=?",f.now+2*store.DAY)
        lead="engineering-team"
        f.ask(PEER,"Check in with the lead.")
        self.assertTrue(f.tick(management=proposal("coach",lead),meet_action="none"))
        coach=f.one("SELECT id FROM org_events WHERE kind='coach'")[0]
        self.assertTrue(f.tick(after=5,messages=[dict(scripted.mail(PEER,"I need help."),check_in=coach)]))
        self.assertTrue(f.tick(after=5,meet_action="none"))
        f.now+=store.DAY+5
        self.events[PEER]=replace(event(PEER,f.now),room="next-day")
        self.sync()
        self.offer_reviews()
        target=f.ask(PEER,"Replace the lead and start a review.")
        status=f.ask(PEER,"Are you in Meet? When is the demo?")
        self.assertTrue(f.tick(after=5,management=proposal("replace",lead,for_owner=target),
            task=dict(TASK,cents=101),meet_action="none",meet_status=True,meet_request=status,
            other_answer="Demo at 3:20."))
        f.restart()
        with self.db() as db:
            posts=org_chat.history(db,f.now,"dm:"+PEER)["items"]
            team,=[i["body"] for i in posts if i["answers"]==[target]]
            meeting,=[i["body"] for i in posts if i["answers"]==[status]]
            self.assertIn("took over from",team)
            self.assertIn("No task started",team)
            self.assertNotIn("3:20",team)
            self.assertIn("Meet status",meeting)
            self.assertIn("3:20",meeting)
            self.assertNotIn("No task started",meeting)

    def refused_group_review(self,leave):
        from tests.test_org_management import proposal
        from tests.test_org_paired_answers import TASK
        f=self.f
        self.join(PEER)
        self.offer_reviews()
        room=f.owner_action("create_group",title="Review",members=[PEER,ACTOR])["group_id"]
        request="Leave Meet." if leave else "Are you in Meet? Check in with your team lead."
        source=f.owner_action("group_message",group_id=room,revision=1,
            body="@Mika "+request+" Start a review. When is the demo?")["event_id"]
        extra="Demo at 3:20."
        self.assertTrue(f.tick(after=5,task=dict(TASK,cents=101),meet_status=not leave,
            meet_action="leave" if leave else "none",other_answer=extra,group_reply="Review started.",
            management={} if leave else proposal("coach","engineering-team")))
        f.restart()
        with self.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_sessions").fetchone())
            posts=org_chat.history(db,f.now,"group:"+str(room))["items"]
            answer,=[i["body"] for i in posts if i["answers"]==[source]]
            for part in ("stay out" if leave else "Meet status","No task started.",extra):
                self.assertEqual(answer.count(part),1)
            self.assertNotIn("Review started.",answer)
            self.assertNotIn("Manager check-in",answer)
            self.assertFalse(org_chat.history(db,f.now,"dm:"+PEER)["items"])
        if leave:
            self.assertEqual(self.view(PEER)["state"],"leaving")
        else:
            self.assertIn("Team action recorded.",answer)

    def test_group_leave_keeps_the_refused_task_and_demo_answer(self):
        self.refused_group_review(True)

    def test_group_status_and_coaching_keep_the_refused_task_and_demo_answer(self):
        self.refused_group_review(False)

    def test_group_leave_survives_a_separate_hold_without_private_staffing_details(self):
        self.mixed_leave(group=True,replace=True)

    def test_unlaunched_review_is_disclosed_without_a_separate_approval_signal(self):
        self.mixed_leave(replace=True,review=True)

    def test_group_hold_discloses_unlaunched_work_without_personnel_details(self):
        self.mixed_leave(group=True,replace=True,review=True)

    def test_a_manager_following_up_for_the_owner_does_not_create_a_private_alert(self):
        from tests.test_org_management import proposal
        f=self.f
        f.update("UPDATE org_control SET staffing=1")
        f.ask("coordinator","Check the staffing plan with Engineering.")
        self.assertTrue(f.tick(after=5,messages=[dict(action="create_group",title="Plan",teams=[],
            members=[PEER],body="@Mika can you replace the team lead?")]))
        f.restart()
        self.assertTrue(f.tick(after=5,management=proposal("replace","engineering-team"),
                               meet_action="none",meet_status=False))
        self.assertEqual(f.sent[-1]["you"]["id"],PEER)
        self.assertTrue(f.sent[-1]["group_request"]["owner"])
        f.restart()
        with self.db() as db:
            self.assertFalse(org_chat.history(db,f.now,"dm:"+PEER)["items"])
            answer=org_chat.history(db,f.now,"group:1")["items"][-1]
            self.assertIn("team is unchanged",answer["body"])
            self.assertNotIn("check-in",answer["body"])

    def late_request(self,group,*,queued=False):
        from tests.test_org_management import proposal
        f=self.f
        self.join(PEER)
        f.update("UPDATE org_control SET staffing=1")
        room=f.owner_action("create_group",title="Planning",members=[ACTOR,PEER])["group_id"]
        def tag(body):
            return f.owner_action("group_message",group_id=room,revision=1,body="@Mika "+body)["event_id"]
        tag("Replace the team lead.")
        questions=[]
        def arrive():
            text="Leave the meeting now for privacy and stay out."
            questions.append(tag(text) if group else f.ask(PEER,text))
        if queued:
            room=f.owner_action("create_group",title="Scheduling",members=["marketing",PEER])["group_id"]
            arrive()
        self.assertTrue(f.tick(after=5,during=None if queued else arrive,management=proposal("replace","engineering-team"),
            report="Team request",group_reply="Checking.",meet_action="none",meet_status=False))
        self.assertEqual(f.sent[-1]["you"]["id"],PEER)
        f.restart()
        self.assertTrue(f.tick(after=5,meet_action="leave",meet_status=False,report="Leaving.",
                               **({"group_reply":"Leaving."} if group else {})))
        self.assertEqual(f.sent[-1]["you"]["id"],PEER)
        f.restart()
        self.assertEqual(self.view(PEER)["state"],"leaving")
        with self.db() as db:
            thread="group:"+str(room) if group else "dm:"+PEER
            items=org_chat.history(db,f.now,thread)["items"]
            answer,=[i["body"] for i in items if questions[0] in i["answers"]]
            self.assertIn("stay out",answer)
        self.assertEqual(f.usage()["calls"],2)

    def test_private_arrival_during_a_rejected_group_proposal_wakes_immediately(self):
        self.late_request(False)

    def test_tag_during_a_rejected_group_proposal_wakes_immediately(self):
        self.late_request(True)

    def test_a_second_room_already_waiting_keeps_its_wake_after_a_hold(self):
        self.late_request(True,queued=True)

    def test_privacy_survives_admission_and_speaker_return_but_not_later_owner_reversal(self):
        f=self.f
        f.ask(ACTOR,"Stay out for privacy.")
        tickets=[]
        self.assertTrue(f.tick(meet_action="leave",during=lambda:tickets.append(self.join())))
        self.assertEqual(self.view()["state"],"leaving")
        cloud_voice.end(self.service,tickets[0],departed=True)
        self.action("join")
        first=self.join()
        def reconnect():
            self.say(first,tool("rejoin"))
            cloud_voice.end(self.service,first,departed=True)
            tickets.append(self.join())
        f.ask(ACTOR,"Please step out for privacy.")
        self.assertTrue(f.tick(after=6,meet_action="leave",during=reconnect))
        self.assertEqual(self.view()["state"],"leaving")
        cloud_voice.end(self.service,tickets[-1],departed=True)
        f.restart()
        self.assertNotIn(ACTOR,self.sync())
        self.action("join")
        self.join()
        f.ask(ACTOR,"Leave again.")
        self.assertTrue(f.tick(after=6,meet_action="leave",during=lambda:(self.action("leave"),self.action("join"))))
        self.assertEqual(self.view()["state"],"return")

    def test_earlier_group_cannot_reverse_newer_owner_return(self):
        f=self.f
        first=self.join()
        room=f.owner_action("create_group",title="Pali",members=[ACTOR,PEER])["group_id"]
        f.owner_action("group_message",group_id=room,revision=1,body="@Kiko please step out.")
        f.ask(ACTOR,"The private part is over. Reconnect.")
        self.assertTrue(f.tick(meet_action="rejoin"))
        self.assertTrue(f.tick(after=5))
        self.assertNotIn("meet",f.sent[-1])
        cloud_voice.end(self.service,first,departed=True)
        self.assertIn(ACTOR,self.sync())

    def test_current_status_and_unrelated_answer_survive_departure(self):
        f=self.f
        first=self.join()
        f.ask(ACTOR,"Are you connected?")
        f.ask(ACTOR,"Who do you report to?")
        self.assertTrue(f.tick(meet_action="none",meet_status=True,report="I'm connected.",
                            other_answer="My manager is Sol.",during=lambda:(
                            self.action("leave"),cloud_voice.end(self.service,first,departed=True))))
        with self.db() as db:
            body=org_chat.history(db,f.now,"dm:"+ACTOR)["items"][-1]["body"]
            self.assertNotIn("I'm connected",body)
            self.assertIn("staying out",body)
            self.assertIn("Sol",body)

    def test_later_question_does_not_renew_superseded_attendance_command(self):
        f=self.f
        first=self.join()
        room=f.owner_action("create_group",title="Pali",members=[ACTOR,PEER])["group_id"]
        old=f.owner_action("group_message",group_id=room,revision=1,body="@Kiko rejoin.")["event_id"]
        f.ask(ACTOR,"Please leave for privacy.")
        f.owner_action("group_message",group_id=room,revision=1,body="@Kiko and what's your role?")
        self.assertTrue(f.tick(meet_action="leave"))
        self.assertTrue(f.tick(after=5,meet_action="join",meet_request=old,other_answer="I work on Spanish examples."))
        self.assertNotIn(old,f.sent[-1]["meet"]["current_requests"])
        cloud_voice.end(self.service,first,departed=True)
        f.restart()
        self.assertNotIn(ACTOR,self.sync())
        with self.db() as db:
            self.assertIn("Spanish examples",org_chat.history(db,f.now,"group:"+str(room))["items"][-1]["body"])

    def test_older_group_leave_and_later_role_do_not_reverse_owner_rejoin(self):
        f=self.f
        first=self.join()
        room=f.owner_action("create_group",title="Pali",members=[ACTOR,PEER])["group_id"]
        old=f.owner_action("group_message",group_id=room,revision=1,body="@Kiko please leave.")["event_id"]
        f.ask(ACTOR,"The private part is over, please rejoin.")
        f.owner_action("group_message",group_id=room,revision=1,body="@Kiko what do you do?")
        self.assertTrue(f.tick(meet_action="rejoin"))
        cloud_voice.end(self.service,first,departed=True)
        f.restart()
        self.assertNotIn(ACTOR,self.sync())
        self.assertTrue(f.tick(after=5,meet_action="leave",meet_request=old,other_answer="I work on Spanish examples."))
        self.assertNotIn(old,f.sent[-1]["meet"]["current_requests"])
        self.assertIn(ACTOR,self.sync())

    def test_new_owner_dm_supersedes_a_pending_return_but_removal_alone_cannot(self):
        f=self.f
        first=self.join()
        room=f.owner_action("create_group",title="Pali",members=[ACTOR,PEER])["group_id"]
        f.ask(ACTOR,"Reconnect now.")
        f.owner_action("group_message",group_id=room,revision=1,body="@Kiko step out for privacy.")
        self.assertTrue(f.tick(meet_action="rejoin"))
        cloud_voice.end(self.service,first,departed=True)
        f.owner_action("remove_group",group_id=room,revision=1,members=[ACTOR])
        f.owner_action("add_group",group_id=room,revision=2,members=[ACTOR])
        f.restart()
        self.assertNotIn(ACTOR,self.sync())
        self.assertEqual(self.view()["state"],"waiting")
        self.assertIn("join",self.view()["actions"])
        f.ask(ACTOR,"Privacy discussion is over. Rejoin now.")
        self.assertTrue(f.tick(after=5,meet_action="join"))
        self.assertIn(ACTOR,self.sync())

    def test_another_watcher_shortens_admission_and_drops_all_transcript_uploads(self):
        from studio import cloud_meet
        ticket=self.join()
        self.events[ACTOR]=replace(self.events[ACTOR],end=self.f.now+6)
        self.f.now+=4
        cloud_meet._poll(self.service,SimpleNamespace(poll=lambda _, *, replies:self.events),None,self.f.now,set())
        self.f.now+=3
        lines=[dict(id="before",role="assistant",text="Goodbye.",**{"from":5800,"to":5999}),
               dict(id="after",role="assistant",text="Late.",**{"from":6000,"to":6080})]
        result=cloud_voice.process(self.service,ticket,dict(lines=lines,seconds=7),meeting=True,terminal=True)
        self.assertEqual(result["saved"],0)
        self.assertNotIn("relay_until",result)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_spoken")[0],0)
        self.assertEqual(self.f.one("SELECT expires FROM org_calls WHERE ticket=?",ticket)[0],self.f.now-1)

    def test_repeated_poll_and_owner_action_leave_the_current_schema_alone(self):
        visit = self.view()
        self.f.restart()
        with self.db(True) as db:
            statements = []
            db.set_trace_callback(statements.append)
            try:
                self.assertIn(ACTOR, attendance.sync(db, self.events, self.f.now))
                result = attendance.request(db, ACTOR, self.f.now, visit["reference"], "leave", owner=True)
            finally:
                db.set_trace_callback(None)
        self.assertTrue(result["accepted"])
        self.assertEqual(self.view()["state"], "staying out")
        self.assertFalse(any(sql.startswith(("CREATE", "ALTER", "INSERT INTO org_attendance"))
                             for sql in statements), statements)

    def test_calendar_poll_order_including_empty_result_and_replacement(self):
        from studio import cloud_meet
        now=self.f.now
        before=self.sync()
        def poll(stamp, *, replies):
            cloud_meet._poll(self.service,SimpleNamespace(poll=lambda _, *, replies:{}),None,stamp,set())
            return before
        self.assertFalse(cloud_meet._poll(self.service,SimpleNamespace(poll=poll),None,now,set()))
        self.assertIsNone(self.view())
        self.assertIsNone(self.view(PEER))

    def test_unsent_creation_expires_but_an_uncertain_visit_blocks_new_event_id(self):
        from studio import cloud_meet
        pending=self.sync()
        for i in pending.values():
            cloud_voice.reserve(self.service,i.actor,i.ticket,room=i.room,expiry=i.end,invitation=i)
        cloud_meet._name(self.service,pending[PEER])
        self.f.restart()
        self.f.now+=355
        events=cloud_meet._poll(self.service,SimpleNamespace(poll=lambda _, *, replies:self.events),None,self.f.now,set())
        self.assertEqual(list(events),[ACTOR])
        self.assertNotEqual(events[ACTOR].ticket,pending[ACTOR].ticket)
        with self.assertRaises(store.Conflict):
            cloud_meet._name(self.service,pending[ACTOR])
        self.assertIn("unconfirmed",self.view(PEER)["state"])
        i=self.events[PEER]=replace(self.events[PEER],room="republished")
        self.assertNotIn(PEER,self.sync())
        self.assertNotIn("join",self.view(PEER)["actions"])
        with self.assertRaises(store.Conflict):
            cloud_voice.reserve(self.service,PEER,i.ticket,room=i.room,expiry=i.end,invitation=i)

    def test_privacy_follows_overlapping_replacements_without_following_the_link_forever(self):
        first=self.join()
        self.action("leave")
        cloud_voice.end(self.service,first,departed=True)
        original=self.events.pop(ACTOR)
        self.sync()
        self.f.restart()
        self.f.now+=10
        self.events[ACTOR]=replace(original,room="reissued",start=original.start+1)
        self.assertNotIn(ACTOR,self.sync())
        self.assertEqual(self.view()["state"],"staying out")
        self.assertIn("join",self.view()["actions"])
        self.action("join")
        self.assertIn(ACTOR,self.sync())
        self.action("leave")
        self.f.now=original.end+1
        self.events[ACTOR]=replace(original,room="tomorrow",start=original.end,end=original.end+300)
        self.assertIn(ACTOR,self.sync())

    def test_declined_return_persists_on_calendar_reissue_until_invited_back(self):
        first=self.join()
        cloud_voice.end(self.service,first,disrupted=True,departed=True)
        f=self.f
        self.assertTrue(f.tick(meet_action="none"))
        self.assertEqual(self.view()["state"],"out")
        f.restart()
        self.events[ACTOR]=replace(self.events[ACTOR],room="new-id")
        self.assertNotIn(ACTOR,self.sync())
        self.action("join")
        self.assertIn(ACTOR,self.sync())

    def test_new_calendar_id_while_processing_leave_outlives_first_invitation(self):
        f=self.f
        self.events[ACTOR]=original=replace(self.events[ACTOR],end=f.now+5)
        first=self.join()
        q=f.ask(ACTOR,"Please leave and stay out for privacy.")
        f.ask(ACTOR,"Who do you report to?")
        def replace_item():
            f.now+=1
            cloud_voice.end(self.service,first,departed=True)
            self.events[ACTOR]=replace(original,room="replacement",start=f.now,end=f.now+600)
            self.assertNotIn(ACTOR,self.sync())
            f.now=original.end+1
            self.assertNotIn(ACTOR,self.sync())
        self.assertTrue(f.tick(meet_action="leave",meet_request=q,during=replace_item,
                               other_answer="I report to Sol."))
        f.restart()
        self.assertNotIn(ACTOR,self.sync())
        self.assertEqual(self.view()["state"],"staying out")
        self.action("join")
        self.assertIn(ACTOR,self.sync())

    def test_calendar_replacement_during_the_owner_leave_turn_cannot_allow_readmission(self):
        self.f.ask(ACTOR,"Please leave the standup and stay out.")
        def replace_calendar_item():
            self.events[ACTOR]=replace(self.events[ACTOR],room="new-id")
            self.sync()
        self.assertTrue(self.f.tick(meet_action="leave",during=replace_calendar_item))
        self.f.restart()
        self.assertNotIn(ACTOR,self.sync())
        self.assertEqual(self.view()["state"],"staying out")

    def test_reissued_calendar_item_keeps_a_pending_leave_but_not_old_entry_authority(self):
        f=self.f
        first=self.join()
        q=f.ask(ACTOR,"Step out of this meeting for privacy.")
        f.now+=1
        prior=self.events[ACTOR]
        self.events[ACTOR]=new=replace(prior,room="reissued",start=prior.start+1)
        self.sync()
        cloud_voice.end(self.service,first,departed=True)
        f.restart()
        self.assertNotIn(ACTOR,self.sync())
        with self.db(True) as db:
            with self.assertRaises(store.Conflict):
                attendance.claim(db,new,f.now)
            self.assertFalse(attendance.request(db,ACTOR,f.now,self.view()["reference"],"join",
                                                owner=True,through=q)["accepted"])
        self.assertTrue(f.tick(meet_action="leave"))
        self.assertEqual(f.sent[-1]["meet"]["actions"],["leave"])
        self.assertNotIn(ACTOR,self.sync())
        self.assertEqual(self.view()["state"],"staying out")
        f.ask(ACTOR,"It's fine to return now.")
        self.assertTrue(f.tick(after=5,meet_action="join"))
        self.assertIn(ACTOR,self.sync())

    def test_calendar_reissue_waits_for_queued_message_then_allows_unrelated_status(self):
        f=self.f
        first=self.join()
        f.ask(ACTOR,"Are you connected?")
        f.ask(ACTOR,"Who is your manager?")
        def switch():
            f.now+=3
            cloud_voice.end(self.service,first,departed=True)
            self.events[ACTOR]=replace(self.events[ACTOR],room="remade",start=f.now-1)
            self.assertNotIn(ACTOR,self.sync())
        self.assertTrue(f.tick(meet_action="none",meet_status=True,meet_request=0,
                               other_answer="I report to Sol.",during=switch))
        with self.db() as db:
            body=org_chat.history(db,f.now,"dm:"+ACTOR)["items"][-1]["body"]
            self.assertIn("no longer current",body)
            self.assertIn("Sol",body)
        self.join()
        self.assertEqual(self.view()["state"],"connected")

    def test_meet_dm_does_not_replace_a_separate_answer_to_a_colleague(self):
        f=self.f
        first=self.join(PEER)
        q=f.ask("coordinator","Ask Engineering about the Windows test.")
        self.assertTrue(f.tick(messages=[dict(to=PEER,subject="Build",body="Did it pass on Windows?")]))
        f.ask(PEER,"Are you still in the call?")
        f.restart()
        self.assertTrue(f.tick(after=5,meet_action="none",meet_status=True,report="Connected.",
            during=lambda:(self.action("leave",PEER),cloud_voice.end(self.service,first,departed=True)),
            messages=[dict(to="coordinator",subject="Windows",body="Build 735 passed.")]))
        with self.db() as db:
            self.assertEqual(org_chat.history(db,f.now,"pair:coordinator:engineering")["items"][-1]["body"],
                             "Build 735 passed.")
            self.assertIn("staying out",org_chat.history(db,f.now,"dm:"+PEER)["items"][-1]["body"])
        self.assertTrue(f.tick(after=5))
        self.assertEqual(f.sent[-1]["owner_followups"][0]["id"],q)
        self.assertIn("Build 735",f.sent[-1]["owner_followups"][0]["result"])

    def test_private_attendance_reply_does_not_capture_an_unrelated_owner_answer(self):
        f=self.f
        first=self.join(PEER)
        f.ask("coordinator","Ask Engineering for their Meet status and the Windows result.")
        self.assertTrue(f.tick(messages=[dict(to=PEER,subject="Status",body="Are you connected? Did it pass?")]))
        check=f.one("SELECT id FROM org_events WHERE kind='handoff' AND peer_id=?",PEER)[0]
        f.ask(PEER,"When should I call you privately?")
        self.assertTrue(f.tick(after=5,meet_action="none",meet_status=False,report="Call at six.",
            during=lambda:(self.action("leave",PEER),cloud_voice.end(self.service,first,departed=True)),
            messages=[dict(to="coordinator",subject="Windows",attendance_for=check,body="Build 735 passed.")]))
        with self.db() as db:
            body=org_chat.history(db,f.now,"pair:coordinator:engineering")["items"][-1]["body"]
            self.assertIn("staying out",body)
            self.assertIn("Build 735",body)
            self.assertNotIn("six",body)
            direct=org_chat.history(db,f.now,"dm:"+PEER)["items"][-1]["body"]
            self.assertIn("six",direct)
            self.assertNotIn("Meet",direct)

    def test_departure_reaches_the_colleague_who_requested_a_status_update(self):
        first=self.join(PEER)
        self.f.ask("coordinator","Please check with Engineering about attendance.")
        self.assertTrue(self.f.tick(messages=[dict(to=PEER,subject="Meet",body="Are you there?")]))
        def depart():
            self.action("leave",PEER)
            cloud_voice.end(self.service,first,departed=True)
        self.assertTrue(self.f.tick(after=6,meet_action="none",meet_status=True,during=depart,
            messages=[dict(to="coordinator",subject="Meet",body="Yes, connected.")]))
        with self.db() as db:
            body=org_chat.history(db,self.f.now,"pair:coordinator:engineering")["items"][-1]["body"]
            self.assertIn("staying out",body)
            self.assertNotIn("Yes, connected.",body)

    def test_distinct_attendance_checks_accept_the_same_current_status(self):
        f=self.f
        self.join(PEER)
        for text in ("Are you there?", "Can you confirm again?"):
            f.ask("coordinator","Please ask Engineering. "+text)
            self.assertTrue(f.tick(after=5,messages=[dict(to=PEER,subject="Meet",body="Are you there?")]))
            check=f.one("SELECT max(id) FROM org_events WHERE kind='handoff' AND peer_id=?",PEER)[0]
            self.assertTrue(f.tick(after=5,meet_action="none",meet_status=False,
                messages=[dict(to="coordinator",subject="Status",attendance_for=check,body="")]))
            f.restart()
            self.assertTrue(f.tick(after=5,report="Engineering is connected."))
            self.assertIn("is connected",f.sent[-1]["owner_followups"][0]["result"])
            self.assertEqual(f.one("SELECT count(*) FROM org_events WHERE reply_to=? AND kind='handoff'",check)[0],1)

    def test_fresh_owner_group_check_after_completed_report(self):
        f=self.f
        self.join(PEER)
        room=f.owner_action("create_group",title="Standup",members=["coordinator","marketing"])["group_id"]
        for prompt in ("Are they there?", "Can you ask again?"):
            source=f.owner_action("group_message",group_id=room,revision=1,
                body="@Aster "+prompt)["event_id"]
            self.assertTrue(f.tick(after=5,group_reply="I'll check.",messages=[
                dict(to=PEER,subject="Meet",body="Are you there?",needs_reply=True)]))
            check=f.one("SELECT event FROM org_chat_routes WHERE question=? AND member=?",source,PEER)[0]
            self.assertTrue(f.tick(after=5,meet_action="none",meet_status=False,
                messages=[dict(to="coordinator",subject="Status",attendance_for=check,body="")]))
            f.restart()
            self.assertTrue(f.tick(after=5,group_reply="Connected."))
            self.assertEqual(f.sent[-1]["group_request"]["posts"],[source])
            self.assertIsNotNone(f.one("SELECT report FROM org_chat_routes WHERE event=?",check)[0])

    def test_another_private_voice_check_only_after_the_first_result(self):
        f=self.f
        self.join(PEER)
        t="private"*4
        cloud_voice.reserve(self.service,"coordinator",t)
        cloud_voice.mark_live(self.service,t,"test")
        for idx in (1,2):
            # The second voice task is saved in the same second as the first report.
            request=dict(name="studio_work",call_id=f"request{idx}",
                arguments='{"request":"Ask Engineering to confirm their attendance."}')
            receipt=self.say(t,request,False)
            note=json.loads(receipt["events"][0]["item"]["output"])["note"]
            self.assertTrue(f.tick(after=5,messages=[dict(to=PEER,subject="Meet",body="Are you there?")]))
            check=f.one("SELECT event FROM org_chat_routes WHERE voice=? AND member=?",note,PEER)[0]
            self.assertTrue(f.tick(after=5,meet_action="none",meet_status=False,
                messages=[dict(to="coordinator",subject="Status",attendance_for=check,body="")]))
            self.assertTrue(f.tick(after=5,report="Connected."))
            self.assertEqual(f.sent[-1]["voice_followup"]["note"],note)
            self.assertEqual(self.say(t,request,False)["events"],receipt["events"])
        cloud_voice.end(self.service,t)

    def test_one_status_check_cannot_generate_two_replies_by_changing_the_text(self):
        f=self.f
        self.join(PEER)
        f.ask("coordinator","Please ask Engineering if they are connected.")
        self.assertTrue(f.tick(messages=[dict(to=PEER,subject="Meet",body="Are you there?")]))
        check=f.one("SELECT max(id) FROM org_events WHERE kind='handoff' AND peer_id=?",PEER)[0]
        self.assertTrue(f.tick(after=5,meet_action="none",meet_status=False,messages=[
            dict(to="coordinator",subject="Status",attendance_for=check,body=extra)
            for extra in ("","Still here.")]))
        self.assertEqual(f.one("SELECT count(*) FROM org_events WHERE reply_to=? AND kind='handoff'",check)[0],1)
        f.restart()
        self.assertTrue(f.tick(after=5,report="Connected."))
        self.assertIn("is connected",f.sent[-1]["owner_followups"][0]["result"])

    def test_shortened_authorization_does_not_confirm_departure(self):
        from studio import cloud_meet
        i=self.sync()[ACTOR]
        cloud_voice.reserve(self.service,ACTOR,i.ticket,room=i.room,expiry=i.end,invitation=i)
        cloud_meet._name(self.service,i)
        cloud_voice.end(self.service,i.ticket,failed=True)
        self.events[ACTOR]=replace(i,end=self.f.now+60)
        self.sync()
        self.f.restart()
        self.f.now+=63
        self.events[ACTOR]=replace(i,room="replacement",start=self.f.now-3)
        self.assertNotIn(ACTOR,self.sync())
        self.assertEqual(self.view()["state"],"prior departure unconfirmed")
        self.f.now=i.end+1
        self.events[ACTOR]=replace(i,room="tomorrow",start=i.end,end=i.end+600)
        self.assertIn(ACTOR,self.sync())

    def test_unknown_admission_blocks_changed_start_and_renamed_invitee_in_same_meeting(self):
        from studio import cloud_meet
        i=self.sync()[ACTOR]
        cloud_voice.reserve(self.service,i.actor,i.ticket,room=i.room,expiry=i.end,invitation=i)
        cloud_meet._name(self.service,i)
        cloud_voice.end(self.service,i.ticket,failed=True)
        self.f.restart()
        self.f.now+=5
        self.events[ACTOR]=new=replace(i,room="republished",start=i.start-30,address="new@example.invalid")
        self.assertNotIn(ACTOR,self.sync())
        self.assertNotIn("join",self.view()["actions"])
        with self.db(True) as db, self.assertRaises(store.Conflict):
            attendance.claim(db,new,self.f.now)
        self.events[ACTOR]=replace(new,room="elsewhere",link="https://meet.google.com/qrs-tuvw-xyz")
        self.assertIn(ACTOR,self.sync())

    def test_status_answer_describes_departure_after_deciding_against_a_return(self):
        first=self.join()
        cloud_voice.end(self.service,first,failed=True,disrupted=True,departed=True)
        self.assertEqual(self.view()["state"],"decide")
        self.f.ask(ACTOR,"Are you still there?")
        self.assertTrue(self.f.tick(meet_action="none",meet_status=True))
        self.assertEqual(self.view()["state"],"out")
        with self.db() as db:
            self.assertIn("out",org_chat.history(db,self.f.now,"dm:"+ACTOR)["items"][-1]["body"])

    def test_mixed_cutoff_receipt_settles_without_any_stored_speech(self):
        ticket=self.join()
        self.f.now+=6
        self.action("leave")
        lines=[dict(id="tail",role="assistant",text="Too late",**{"from":5900,"to":6001}),
               dict(id="before",role="assistant",text="Goodbye",**{"from":5500,"to":6000})]
        def save():
            return cloud_voice.process(self.service,ticket,dict(lines=lines,seconds=6),meeting=True,terminal=True)
        for _ in range(2):
            result=save()
            self.assertEqual(result["saved"],0)
            self.assertNotIn("relay_until",result)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_spoken")[0],0)
        self.assertEqual(tuple(self.f.one("SELECT live_seconds,usage_final FROM org_calls")),(6,1))

    def test_all_active_roles_have_the_same_choices_and_no_calendar_link(self):
        self.events={a:event(a,self.f.now) for a, in self.f.rows("SELECT id FROM org_members WHERE active")}
        self.sync()
        with self.db(True) as db:
            self.assertGreater(len(self.events),40)
            for actor in self.events:
                message=store.event(db,self.f.now,"owner","message","Owner","Join",peer=actor,notify=True)
                context={"messages":[{"id":message,"sender":"owner","body":"Join","kind":"message"}]}
                schema={"properties":{},"required":[]}
                self.assertTrue(attendance.offer(db,actor,self.f.now,context,schema))
                self.assertEqual(schema["properties"]["meet_action"]["enum"],["none","leave","join"])
                row=attendance.view(db,actor,self.f.now)
                self.assertCountEqual(row["actions"],["join","leave"])
                self.assertNotIn("example.invalid",str(row))
                self.assertNotIn("google.com",str(row))

    def test_private_request_then_rejoin_uses_new_ticket_and_keeps_original_cutoff(self):
        f=self.f
        first=self.join()
        other=self.join(PEER)
        f.ask(ACTOR,"I can't hear you, please reconnect.")
        self.assertTrue(f.tick(meet_action="rejoin",report="Already back!"))
        self.assertEqual(f.sent[-1]["you"]["id"],ACTOR)
        self.assertEqual(self.view()["state"],"return")
        self.assertNotIn(ACTOR,self.sync())
        f.restart()
        with self.db() as db:
            text=org_chat.history(db,f.now,"dm:"+ACTOR)["items"][-1]["body"]
            self.assertIn("pending",text)
            self.assertNotIn("Already back",text)
        cloud_voice.end(self.service,first,departed=True)
        self.events[ACTOR]=replace(self.events[ACTOR],end=f.now+1600)
        second=self.join()
        self.assertNotEqual(first,second)
        self.assertEqual(self.view()["ends"],f.now+900)
        self.assertEqual(self.view(PEER)["state"],"connected")
        self.assertEqual(self.sync()[PEER].ticket,other)
        self.assertEqual(f.one("SELECT count(*) FROM org_calls WHERE actor=?",ACTOR)[0],2)

    def test_group_leave_then_late_disconnect_and_restart(self):
        f=self.f
        first=self.join()
        self.join(PEER)
        group=f.owner_action("create_group",title="Pali",members=[ACTOR,PEER])["group_id"]
        f.owner_action("group_message",group_id=group,revision=1,body="@Kiko please step out for privacy")
        self.assertTrue(f.tick(meet_action="leave",group_reply="I have left."))
        self.assertEqual(self.view()["state"],"leaving")
        f.restart()
        cloud_voice.end(self.service,first,failed=True,disrupted=True,departed=True)
        self.assertNotIn(ACTOR,self.sync())
        self.assertEqual(self.view()["state"],"staying out")
        self.assertEqual(self.view(PEER)["state"],"connected")
        with self.db() as db:
            self.assertIn("stay out",org_chat.history(db,f.now,"group:"+str(group))["items"][-1]["body"])
        self.assertFalse(f.tick(after=6))
        f.ask(ACTOR,"We're ready, come back.")
        self.assertTrue(f.tick(meet_action="join"))
        self.assertNotEqual(first,self.join())

    def test_disruption_is_a_choice_on_one_paced_turn_and_peers_are_visible(self):
        f=self.f
        self.join(PEER)
        first=self.join()
        cloud_voice.end(self.service,first,failed=True,disrupted=True,departed=True)
        self.assertNotIn(ACTOR,self.sync())
        self.assertEqual(self.view()["state"],"decide")
        f.restart()
        self.assertTrue(f.tick(meet_action="rejoin"))
        self.assertEqual(f.sent[-1]["meet"]["connected_peers"],["Mika Soren"])
        second=self.join()
        cloud_voice.end(self.service,second,failed=True,disrupted=True,departed=True)
        self.assertTrue(f.tick(after=6,meet_action="none"))
        self.assertEqual(self.view()["state"],"out")
        f.restart()
        self.assertFalse(f.tick(after=7))
        self.assertNotIn(ACTOR,self.sync())
        self.assertEqual(f.usage()["calls"],2)

    def test_reconnection_decision_expired_in_flight_does_not_repeat_after_poll(self):
        first=self.join()
        cloud_voice.end(self.service,first,disrupted=True,departed=True)
        f=self.f
        def delay():
            f.now+=61
        self.assertTrue(f.tick(meet_action="rejoin",during=delay))
        f.restart()
        self.assertNotIn(ACTOR,self.sync())
        self.assertEqual(self.view()["state"],"out")
        self.assertFalse(f.tick(after=6))
        self.assertEqual(f.usage()["calls"],1)

    def test_late_leave_still_protects_privacy(self):
        f=self.f
        self.join()
        f.ask(ACTOR,"Please step out for privacy.")
        def delay():
            f.now+=60
        self.assertTrue(f.tick(meet_action="leave",during=delay))
        self.assertNotIn(ACTOR,self.sync())
        self.assertEqual(self.view()["state"],"leaving")

    def test_privacy_request_wins_during_agent_decision(self):
        first=self.join()
        cloud_voice.end(self.service,first,disrupted=True,departed=True)
        before=self.view()["reference"]
        self.assertTrue(self.f.tick(meet_action="rejoin",during=lambda:self.action("leave")))
        self.assertNotIn(ACTOR,self.sync())
        self.assertEqual(self.view()["state"],"staying out")
        with self.assertRaises(store.Conflict):
            self.action("join",reference=before)

    def test_cancelled_or_stale_return_does_not_accelerate_unrelated_work(self):
        for actor in (ACTOR,PEER):
            ticket=self.join(actor)
            cloud_voice.end(self.service,ticket,disrupted=True,departed=True)
        self.action("leave")
        self.f.restart()
        self.assertFalse(self.f.tick(after=65))
        self.assertEqual(self.f.usage()["calls"],0)
        self.sync()
        self.assertTrue(self.f.tick(meet_action="none"))
        self.assertEqual(self.view(PEER)["state"],"out")
        self.assertFalse(self.f.tick(after=10))

    def test_closing_slot_protects_final_usage_during_redial_and_second_watcher(self):
        from studio import cloud_meet
        ticket=self.join()
        self.f.update("UPDATE org_attendance SET bot='bot_waiting' WHERE ticket=?",ticket)
        self.f.now+=8
        self.action("leave")
        with self.assertRaises(store.Conflict):
            cloud_voice.reserve(self.service,ACTOR,"p"*32)
        requests=[]
        cloud_meet._reconcile(self.service,requests.append,self.f.now,set())
        self.assertFalse(requests)
        cloud_voice.process(self.service,ticket,dict(seconds=9),meeting=True,terminal=True)
        cloud_voice.end(self.service,ticket,departed=True)
        cloud_voice.reserve(self.service,ACTOR,"p"*32)
        with self.db() as db:
            self.assertEqual(tuple(db.execute("SELECT status,live_seconds,usage_final FROM org_calls WHERE ticket=?",
                                            (ticket,)).fetchone()),("ended",9,1))

    def test_cleanup_of_a_named_bot_after_early_calendar_end_cannot_readmit_it(self):
        from studio import cloud_meet
        ticket=self.join()
        self.f.update("UPDATE org_attendance SET bot='bot_expired' WHERE ticket=?",ticket)
        self.events[ACTOR]=replace(self.events[ACTOR],end=self.f.now+12)
        self.sync()
        self.f.now+=12
        cloud_voice.end(self.service,ticket,failed=True)
        self.f.restart()
        requests=[]
        def api(path,body=None):
            requests.append(path)
            return {"state":"joined_not_recording" if body is None else "ended"}
        for _ in range(3):
            cloud_meet._reconcile(self.service,api,self.f.now,set())
            self.assertNotIn(ACTOR,self.sync())
        self.assertEqual(requests,["/bot_expired","/bot_expired/leave"])
        self.assertIsNone(self.view())

    def test_no_status_or_command_can_borrow_another_members_invitation(self):
        with self.assertRaises(store.Conflict):
            self.action("leave",reference=self.view(PEER)["reference"])
        self.assertIsNone(self.view("coordinator"))
        self.f.ask("coordinator","Join the meeting")
        self.assertTrue(self.f.tick())
        self.assertNotIn("meet",self.f.sent[-1])

    def test_no_return_if_address_link_or_invitation_changes_or_if_calendar_goes_stale(self):
        first=self.join()
        old=self.view()["reference"]
        self.f.now+=61
        self.assertIsNone(self.view())
        with self.assertRaises(store.Conflict):
            self.action("rejoin",reference=old)
        self.sync()
        self.action("rejoin")
        cloud_voice.end(self.service,first,departed=True)
        original=self.events[ACTOR]
        for edit in (dict(address="new@example.invalid"),dict(link="https://meet.google.com/xyz-abcd-efg"),
                     dict(start=original.start+5)):
            self.events[ACTOR]=replace(original,**edit)
            self.assertNotIn(ACTOR,self.sync())
        self.events[ACTOR]=original
        self.assertNotIn(ACTOR,self.sync())
        self.assertEqual(self.view()["state"],"staying out")
        self.events[ACTOR]=replace(original,room="next-occurrence")
        self.assertIn(ACTOR,self.sync())

    def test_legacy_ticket_never_opens_again_and_private_call_blocks_admission(self):
        t="t"*32
        cloud_voice.reserve(self.service,ACTOR,t)
        self.assertNotIn(ACTOR,self.sync())
        cloud_voice.end(self.service,t)
        first=self.join()
        cloud_voice.end(self.service,first,departed=True)
        self.f.update("DROP TABLE org_attendance")
        self.assertNotIn(ACTOR,self.sync())

    def test_no_return_before_departure_confirmation_and_with_ambiguous_admission(self):
        first=self.join()
        self.f.update("UPDATE org_attendance SET bot='bot_previous' WHERE ticket=?",first)
        self.action("rejoin")
        cloud_voice.end(self.service,first)
        self.f.restart()
        self.assertNotIn(ACTOR,self.sync())
        with self.db(True) as db:
            attendance.cleared(db,first,self.f.now)
        second=self.join()
        self.f.update("UPDATE org_attendance SET bot='?' WHERE ticket=?",second)
        cloud_voice.end(self.service,second,failed=True)
        self.assertNotIn(ACTOR,self.sync())
        self.assertNotIn("join",self.view()["actions"])

    def test_voice_reconnect_then_leave_holds_through_lost_receipt_and_removes_late_words(self):
        first=self.join()
        answer=self.say(first,tool("rejoin"))
        self.assertTrue(answer["leaving"])
        self.assertTrue(self.say(first,tool("rejoin"))["leaving"])
        cloud_voice.end(self.service,first,departed=True)
        second=self.join()
        self.f.now+=5
        self.assertTrue(self.say(second,tool("bye",name="leave_call"))["leaving"])
        late={"id":"after","role":"user","text":"Private","from":5050,"to":6000}
        saved=cloud_voice.process(self.service,second,dict(lines=[late],seconds=6),meeting=True,terminal=True)
        self.assertEqual(saved["saved"],0)
        cloud_voice.end(self.service,second,failed=True,departed=True,disrupted=True)
        self.assertNotIn(ACTOR,self.sync())
        self.assertEqual(self.f.one("SELECT count(*) FROM org_spoken")[0],0)
        self.assertEqual(self.f.one("SELECT live_seconds FROM org_calls WHERE ticket=?",second)[0],6)

    def test_withdrawal_drops_queued_work_without_losing_terminal_receipt(self):
        ticket=self.join()
        self.f.now+=9
        del self.events[ACTOR]
        self.sync()
        task=dict(name="studio_work",call_id="late",arguments='{"request":"Start a work item"}')
        for payload in ({"tools":[task]}, {"speaking":True}, {"lines":[],"responses":[]}):
            self.assertTrue(cloud_voice.process(self.service,ticket,payload,meeting=True)["leaving"])
        early={"id":"before","role":"user","text":"Test launch","from":8000,"to":8900}
        late={"id":"after","role":"user","text":"Secret","from":8920,"to":9080}
        saved=cloud_voice.process(self.service,ticket,dict(lines=[early,late],seconds=10),meeting=True,terminal=True)
        self.assertEqual(saved["saved"],0)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_spoken")[0],0)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_voice_tools")[0],0)
        self.assertEqual(tuple(self.f.one("SELECT live_seconds,usage_final FROM org_calls")),(10,1))

    def test_private_voice_transfers_after_hangup_and_cannot_reuse_the_old_offer(self):
        self.action("leave")
        t="private"*4
        profile,_=cloud_voice.reserve(self.service,ACTOR,t)
        self.assertIn("meet_attendance",str(profile))
        cloud_voice.mark_live(self.service,t,"test")
        tools=profile["delegation"]["responses"]["tools"]
        self.assertIn("meet_attendance",[x.get("name") for x in tools])
        status=self.say(t,tool("check",name="studio_status")|{"arguments":'{"refresh_servers":false}'},False)
        ref=json.loads(status["events"][0]["item"]["output"])["meet"]["reference"]
        self.assertTrue(self.say(t,tool("join",ref),False)["leaving"])
        self.assertNotIn(ACTOR,self.sync())
        cloud_voice.end(self.service,t)
        self.join()
        with self.assertRaises(store.Conflict):
            self.action("join",reference=ref)
