"""Attendance decisions across real scheduler, DM, group, tool and restart boundaries."""
import json
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_calendar, cloud_voice, org_attendance as attendance, org_chat, org_store as store
from tests.signed_service_fixture import SignedServiceHistory
from tests.native_signed_checks import measured

from tests.meet_fixtures import event


def tool(action,reference="here",name="meet_attendance"):
    return dict(name=name,call_id="request_"+action,arguments=json.dumps(
        dict(action=action,reference=reference) if name=="meet_attendance" else {}))


class Attendance(TestCase):
    def setUp(self):
        self.f=f=SignedServiceHistory(self,worker=True)
        self.actor,self.peer=f.actor,f.peer
        self.service=f.service
        self.events={a:event(a,f.now) for a in (self.actor,self.peer)}
        with self.db(True) as db:
            from tests.meet_fixtures import verified_invitation
            self.events={a:verified_invitation(db,self.service,i) for a,i in self.events.items()}
        self.sync()

    def db(self, write=False):
        return store.database(self.f.path,write=write)

    def sync(self):
        with self.db(True) as db:
            return attendance.sync(db,self.events,self.f.now)

    def view(self,actor=None):
        with self.db() as db:
            return attendance.view(db,actor or self.actor,self.f.now)

    def action(self,action,actor=None,reference=None):
        actor=actor or self.actor
        # This fixture exercises the actor's attendance domain after an exact
        # choice; signed Apps admission is independently covered end to end.
        with self.db(True) as db:
            current=attendance.view(db,actor,self.f.now)
            result=attendance.request(db,actor,self.f.now,reference or current["reference"],action)
            if not result["accepted"]:
                raise store.Conflict(result["status"])
            return attendance.view(db,actor,self.f.now)

    def join(self,actor=None):
        actor=actor or self.actor
        eligible=self.sync()
        if actor not in eligible:
            row=self.view(actor)
            self.assertIsNotNone(row)
            self.assertIn("join",row["actions"])
            self.action("join",actor)
            eligible=self.sync()
        i=eligible[actor]
        cloud_voice.reserve(self.service,actor,i.ticket,room=i.room,expiry=i.end,invitation=i)
        cloud_voice.mark_live(self.service,i.ticket,"test")
        return i.ticket

    def say(self,ticket,task,meeting=True):
        return cloud_voice.process(self.service,ticket,{"tools":[task]},meeting=meeting)


    def test_another_watcher_shortens_admission_and_drops_all_transcript_uploads(self):
        from studio import cloud_meet
        ticket=self.join()
        self.events[self.actor]=replace(self.events[self.actor],end=self.f.now+6)
        self.f.now+=4
        cloud_meet._poll(self.service,SimpleNamespace(poll=lambda _:self.events),None,self.f.now,set())
        self.f.now+=3
        lines=[dict(id="before",role="assistant",text="Goodbye.",**{"from":5800,"to":5999}),
               dict(id="after",role="assistant",text="Late.",**{"from":6000,"to":6080})]
        result=cloud_voice.process(self.service,ticket,dict(lines=lines,seconds=7),meeting=True,terminal=True)
        self.assertEqual(result["saved"],0)
        self.assertNotIn("relay_until",result)
        self.assertIsNone(self.f.one("SELECT to_regclass('org_spoken')")[0])
        self.assertEqual(self.f.one("SELECT expires FROM org_calls WHERE ticket=%s",ticket)[0],self.f.now-1)


    def test_repeated_poll_and_actor_action_leave_the_current_schema_alone(self):
        visit = self.view()
        self.f.restart()
        with self.db(True) as db:
            statements = []
            with measured(db,sql=statements):
                self.assertNotIn(self.actor, attendance.sync(db, self.events, self.f.now))
                result = attendance.request(db, self.actor, self.f.now, visit["reference"], "leave")
        self.assertTrue(result["accepted"])
        self.assertEqual(self.view()["state"], "staying out")
        self.assertFalse(any(sql.startswith(("CREATE", "ALTER", "INSERT INTO org_attendance"))
                             for sql in statements), statements)


    def test_calendar_poll_order_including_empty_result_and_replacement(self):
        from studio import cloud_meet
        now=self.f.now
        before=self.sync()
        def poll(stamp):
            cloud_meet._poll(self.service,SimpleNamespace(poll=lambda _:{}),None,stamp,set())
            return before
        self.assertFalse(cloud_meet._poll(self.service,SimpleNamespace(poll=poll),None,now,set()))
        self.assertIsNone(self.view())
        self.assertIsNone(self.view(self.peer))


    def test_unsent_creation_expires_but_an_uncertain_visit_blocks_new_event_id(self):
        from studio import cloud_meet
        for actor in self.events:
            self.action("join",actor)
        pending=self.sync()
        for i in pending.values():
            cloud_voice.reserve(self.service,i.actor,i.ticket,room=i.room,expiry=i.end,invitation=i)
        cloud_meet._name(self.service,pending[self.peer])
        self.f.restart()
        self.f.now+=355
        events=cloud_meet._poll(self.service,SimpleNamespace(poll=lambda _:self.events),None,self.f.now,set())
        self.assertEqual(list(events),[self.actor])
        self.assertNotEqual(events[self.actor].ticket,pending[self.actor].ticket)
        with self.assertRaises(store.Conflict):
            cloud_meet._name(self.service,pending[self.actor])
        self.assertIn("unconfirmed",self.view(self.peer)["state"])
        i=self.events[self.peer]=replace(self.events[self.peer],room="republished")
        self.assertNotIn(self.peer,self.sync())
        self.assertNotIn("join",self.view(self.peer)["actions"])
        with self.assertRaises(store.Conflict):
            cloud_voice.reserve(self.service,self.peer,i.ticket,room=i.room,expiry=i.end,invitation=i)


    def test_privacy_follows_overlapping_replacements_without_following_the_link_forever(self):
        first=self.join()
        self.action("leave")
        cloud_voice.end(self.service,first,departed=True)
        original=self.events.pop(self.actor)
        self.sync()
        self.f.restart()
        self.f.now+=10
        self.events[self.actor]=replace(original,room="reissued",start=original.start+1)
        self.assertNotIn(self.actor,self.sync())
        self.assertEqual(self.view()["state"],"staying out")
        self.assertIn("join",self.view()["actions"])
        self.action("join")
        self.assertIn(self.actor,self.sync())
        self.action("leave")
        self.f.now=original.end+1
        self.events[self.actor]=replace(original,room="tomorrow",start=original.end,end=original.end+300)
        self.assertNotIn(self.actor,self.sync())
        self.assertIn("join",self.view()["actions"])
        self.action("join")
        self.assertIn(self.actor,self.sync())


    def test_shortened_authorization_does_not_confirm_departure(self):
        from studio import cloud_meet
        self.action("join")
        i=self.sync()[self.actor]
        cloud_voice.reserve(self.service,self.actor,i.ticket,room=i.room,expiry=i.end,invitation=i)
        cloud_meet._name(self.service,i)
        cloud_voice.end(self.service,i.ticket,failed=True)
        self.events[self.actor]=replace(i,end=self.f.now+60)
        self.sync()
        self.f.restart()
        self.f.now+=63
        self.events[self.actor]=replace(i,room="replacement",start=self.f.now-3)
        self.assertNotIn(self.actor,self.sync())
        self.assertEqual(self.view()["state"],"prior departure unconfirmed")
        self.f.now=i.end+1
        self.events[self.actor]=replace(i,room="tomorrow",start=i.end,end=i.end+600)
        self.assertNotIn(self.actor,self.sync())
        self.assertIn("join",self.view()["actions"])
        self.action("join")
        self.assertIn(self.actor,self.sync())


    def test_unknown_admission_blocks_changed_start_and_renamed_invitee_in_same_meeting(self):
        from studio import cloud_meet
        self.action("join")
        i=self.sync()[self.actor]
        cloud_voice.reserve(self.service,i.actor,i.ticket,room=i.room,expiry=i.end,invitation=i)
        cloud_meet._name(self.service,i)
        cloud_voice.end(self.service,i.ticket,failed=True)
        self.f.restart()
        self.f.now+=5
        self.events[self.actor]=new=replace(i,room="republished",start=i.start-30,address="new@example.invalid")
        self.assertNotIn(self.actor,self.sync())
        self.assertNotIn("join",self.view()["actions"])
        with self.db(True) as db, self.assertRaises(store.Conflict):
            attendance.claim(db,new,self.f.now)
        self.events[self.actor]=replace(new,room="elsewhere",link="https://meet.google.com/qrs-tuvw-xyz")
        self.assertNotIn(self.actor,self.sync())
        self.action("join")
        self.assertIn(self.actor,self.sync())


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
        self.assertIsNone(self.f.one("SELECT to_regclass('org_spoken')")[0])
        self.assertEqual(tuple(self.f.one("SELECT live_seconds,usage_final FROM org_calls")),(6,1))


    def test_all_active_roles_have_the_same_choices_and_no_calendar_link(self):
        with self.db() as db:
            contacts=cloud_calendar.contacts(db,config=self.service.config)
            self.events={a:replace(event(a,self.f.now),address=contacts[a])
                         for a, in db.execute("SELECT id FROM org_members WHERE active=1")}
        self.sync()
        with self.db(True) as db:
            self.assertEqual(set(self.events),{self.actor,self.peer})
            self.assertNotEqual(store.member(db,self.actor)["rank"],store.member(db,self.peer)["rank"])
            for actor in self.events:
                row=attendance.view(db,actor,self.f.now)
                self.assertCountEqual(row["actions"],["join","leave"])
                self.assertNotIn("example.invalid",str(row))
                self.assertNotIn("google.com",str(row))


    def test_closing_slot_protects_final_usage_during_redial_and_second_watcher(self):
        from studio import cloud_meet
        ticket=self.join()
        self.f.update("UPDATE org_attendance SET bot='bot_waiting' WHERE ticket=%s",ticket)
        self.f.now+=8
        self.action("leave")
        with self.assertRaises(store.Conflict):
            cloud_voice.reserve(self.service,self.actor,"p"*32)
        requests=[]
        cloud_meet._reconcile(self.service,requests.append,self.f.now,set())
        self.assertFalse(requests)
        cloud_voice.process(self.service,ticket,dict(seconds=9),meeting=True,terminal=True)
        cloud_voice.end(self.service,ticket,departed=True)
        cloud_voice.reserve(self.service,self.actor,"p"*32)
        with self.db() as db:
            self.assertEqual(tuple(db.execute("SELECT status,live_seconds,usage_final FROM org_calls WHERE ticket=%s",
                                            (ticket,)).fetchone()),("ended",9,1))


    def test_cleanup_of_a_named_bot_after_early_calendar_end_cannot_readmit_it(self):
        from studio import cloud_meet
        ticket=self.join()
        self.f.update("UPDATE org_attendance SET bot='bot_expired' WHERE ticket=%s",ticket)
        self.events[self.actor]=replace(self.events[self.actor],end=self.f.now+12)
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
            self.assertNotIn(self.actor,self.sync())
        self.assertEqual(requests,["/bot_expired","/bot_expired/leave"])
        self.assertIsNone(self.view())


    def test_no_status_or_command_can_borrow_another_members_invitation(self):
        with self.assertRaises(store.Conflict):
            self.action("leave",reference=self.view(self.peer)["reference"])
        self.assertIsNone(self.view("missing-member"))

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
        original=self.events[self.actor]
        for edit in (dict(address="new@example.invalid"),dict(link="https://meet.google.com/xyz-abcd-efg"),
                     dict(start=original.start+5)):
            self.events[self.actor]=replace(original,**edit)
            self.assertNotIn(self.actor,self.sync())
        self.events[self.actor]=original
        self.assertNotIn(self.actor,self.sync())
        self.assertEqual(self.view()["state"],"offered")
        self.assertIn("join",self.view()["actions"])
        self.events[self.actor]=replace(original,room="next-occurrence")
        self.assertNotIn(self.actor,self.sync())
        self.action("join")
        self.assertIn(self.actor,self.sync())


    def test_legacy_ticket_never_opens_again_and_private_call_blocks_admission(self):
        t="t"*32
        cloud_voice.reserve(self.service,self.actor,t)
        self.action("join")
        self.assertNotIn(self.actor,self.sync())
        cloud_voice.end(self.service,t)
        first=self.join()
        cloud_voice.end(self.service,first,departed=True)
        self.assertNotIn(self.actor,self.sync())
        # A retained terminal ticket independently fences admission, even
        # without its original attendance row. Keep the current eager schema
        # installed rather than recreating a retired missing-table image.
        self.f.update("DELETE FROM org_attendance WHERE ticket=%s",first)
        self.f.restart()
        with self.db(True) as db:
            self.assertTrue(attendance.installed(db))
            self.assertIsNone(attendance._row(db,first))
            prior=tuple(db.execute("SELECT * FROM org_calls WHERE ticket=%s",(first,)).fetchone())
            statements=[]
            with measured(db,sql=statements):
                self.assertNotIn(self.actor,attendance.sync(db,self.events,self.f.now))
            self.assertFalse(any(q.lstrip().upper().startswith(("CREATE","ALTER","DROP")) for q in statements))
            self.assertIsNone(attendance._row(db,first))
            self.assertEqual(tuple(db.execute("SELECT * FROM org_calls WHERE ticket=%s",(first,)).fetchone()),prior)
            self.assertEqual(db.execute("SELECT status FROM org_calls WHERE ticket=%s",(first,)).fetchone()[0],"ended")


    def test_no_return_before_departure_confirmation_and_with_ambiguous_admission(self):
        first=self.join()
        self.f.update("UPDATE org_attendance SET bot='bot_previous' WHERE ticket=%s",first)
        self.action("rejoin")
        cloud_voice.end(self.service,first)
        self.f.restart()
        self.assertNotIn(self.actor,self.sync())
        with self.db(True) as db:
            attendance.cleared(db,first,self.f.now)
        second=self.join()
        self.f.update("UPDATE org_attendance SET bot='?' WHERE ticket=%s",second)
        cloud_voice.end(self.service,second,failed=True)
        self.assertNotIn(self.actor,self.sync())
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
        self.assertNotIn(self.actor,self.sync())
        self.assertIsNone(self.f.one("SELECT to_regclass('org_spoken')")[0])
        self.assertEqual(self.f.one("SELECT live_seconds FROM org_calls WHERE ticket=%s",second)[0],6)


    def test_withdrawal_drops_queued_work_without_losing_terminal_receipt(self):
        ticket=self.join()
        self.f.now+=9
        del self.events[self.actor]
        self.sync()
        task=dict(name="studio_work",call_id="late",arguments='{"request":"Start a work item"}')
        for payload in ({"tools":[task]}, {"speaking":True}, {"lines":[],"responses":[]}):
            self.assertTrue(cloud_voice.process(self.service,ticket,payload,meeting=True)["leaving"])
        early={"id":"before","role":"user","text":"Test launch","from":8000,"to":8900}
        late={"id":"after","role":"user","text":"Secret","from":8920,"to":9080}
        saved=cloud_voice.process(self.service,ticket,dict(lines=[early,late],seconds=10),meeting=True,terminal=True)
        self.assertEqual(saved["saved"],0)
        self.assertIsNone(self.f.one("SELECT to_regclass('org_spoken')")[0])
        self.assertEqual(self.f.one("SELECT count(*) FROM org_voice_tools")[0],0)
        self.assertEqual(tuple(self.f.one("SELECT live_seconds,usage_final FROM org_calls")),(10,1))


    def test_private_voice_transfers_after_hangup_and_cannot_reuse_the_old_offer(self):
        self.action("leave")
        t="private"*4
        profile,_=cloud_voice.reserve(self.service,self.actor,t)
        self.assertIn("meet_attendance",str(profile))
        cloud_voice.mark_live(self.service,t,"test")
        tools=profile["delegation"]["responses"]["tools"]
        self.assertIn("meet_attendance",[x.get("name") for x in tools])
        status=self.say(t,tool("check",name="studio_status")|{"arguments":'{"refresh_servers":false}'},False)
        ref=json.loads(status["events"][0]["item"]["output"])["meet"]["reference"]
        self.assertTrue(self.say(t,tool("join",ref),False)["leaving"])
        self.assertNotIn(self.actor,self.sync())
        cloud_voice.end(self.service,t)
        self.join()
        with self.assertRaises(store.Conflict):
            self.action("join",reference=ref)
