"""Owner-only Meet tags, signed personal seats and actual reader/connector logic. Offline."""
import asyncio
from datetime import datetime, timezone
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_arrival, cloud_calendar, cloud_invitation_reader as reader, cloud_meet, cloud_operator_live, cloud_voice
from studio import org_attendance, org_store as store, org_voice_access
from studio.agent import Agent
from tests import test_calendar_guests as verified, test_invitation_reader as source
from tests.test_agent_arrival import PROFILE
from tests.independent_fixtures import place


ACTOR="coordinator"
OWNER=dict(email=source.OWNER,self=True)
CODE="abc-defg-hij"


def event(tag, *, ident="0abcde1", start=None, **extra):
    if start is None:
        start=source.NOW
    base=source.event(start,start+3600,id=ident,iCalUID=ident+"@google.com",eventType="default",
                      creator=OWNER,organizer=OWNER,summary="Confidential meeting "+tag,
                      hangoutLink="https://meet.google.com/"+CODE,
                      conferenceData=dict(conferenceId=CODE,conferenceSolution=dict(key=dict(type="hangoutsMeet"))))
    del base["attendees"]
    return dict(base,**extra)


class CalendarTags(TestCase):
    poll=verified.CalendarGuests.poll
    verify=verified.CalendarGuests.verify

    def setUp(self):
        verified.CalendarGuests.setUp(self)
        t=self.team
        with t.service.pool.connection() as pg:
            t.now=pg.execute("SELECT floor(extract(epoch FROM clock_timestamp()))::bigint").fetchone()[0]
        self.enterContext(patch.object(source,"NOW",t.now))
        self.enterContext(patch.dict(os.environ,STUDIO_CALENDAR_TAGS="1",STUDIO_SHARED_VOICE="1",STUDIO_LIVE_OPERATOR="synthetic"))
        self.enterContext(patch.object(cloud_operator_live,"route",return_value="calendar-paired-operator"))
        self.enterContext(patch.object(cloud_operator_live,"operator",side_effect=lambda:agent_arrival.public_key(t.agent)))
        self.enterContext(patch("time.time",side_effect=lambda:t.now))
        t.service.vault.metadata=lambda:dict(revision=1,configured=True)
        t.service.swarm.org_index=SimpleNamespace(query=lambda q:None)
        t.service.swarm.org_deployment=t.service.config.deployment
        t.service.swarm.org_calendar=self.reader.member
        self.reader.session=Mock()
        self.api=Mock(side_effect=AssertionError("No actual participant service."))

    def messages(self, actor=ACTOR, *, page="", expected=200):
        headers={"X-Studio-Request":"1","Origin":self.team.service.config.origin}
        response=self.team.http.get("/api/studio?op=messages&member="+actor+page,headers=headers)
        self.assertEqual(response.status_code,expected,response.text)
        self.assertIn("no-store",response.headers["Cache-Control"])
        return response.json()

    def consent(self, enabled=True, agent=None):
        return agent_arrival.voice(agent or self.team.agent,self.team.send,enabled,approver=self.team.agent if agent else None)

    def ready(self):
        self.team.join(self.team.invite())
        self.assertTrue(self.consent()["enabled"])
        return self.messages()["calendar_tag"]

    def watch(self, *events, running=None):
        self.session.get.return_value=source.page(items=list(events))
        result=cloud_meet._poll(self.team.service,self.calendar,self.api,self.team.now,running or {})
        self.api.assert_not_called()
        return result

    def accept_watch(self, *events, actor=ACTOR):
        # An actual Calendar poll must first publish an offer; the test
        # explicitly chooses that actor's occurrence before admission.
        initial = self.watch(*events)
        self.assertNotIn(actor, initial)
        with self.team.db(True) as db:
            current = org_attendance.view(db, actor, self.team.now)
            self.assertIsNotNone(current)
            self.assertIn("join", current["actions"])
            self.assertTrue(org_attendance.request(db, actor, self.team.now,
                                                   current["reference"], "join")["accepted"])
        return self.watch(*events)

    def publish(self, events, previous=None):
        # Only Calendar transport is synthetic. Reopen the real claim window
        # without sleeping, and compare the previous committed receipt if supplied.
        t=self.team
        with t.service.pool.connection() as pg:
            if previous is not None:
                self.assertEqual(pg.execute("SELECT matches FROM studio_invitation_check WHERE binding=%s",
                                            (self.reader.binding,)).fetchone()[0],previous)
            pg.execute("UPDATE studio_invitation_check SET started=clock_timestamp()-interval '30 seconds' WHERE binding=%s",
                       (self.reader.binding,))
        self.reader.session.get.return_value=source.page(items=events)
        self.reader.tick(t.service)
        with t.service.pool.connection() as pg:
            state,payload,seen=pg.execute("""SELECT state,matches,floor(extract(epoch FROM seen))::bigint
                FROM studio_invitation_check WHERE binding=%s""",(self.reader.binding,)).fetchone()
        self.assertIn(state,("checked","limited"))
        self.assertIsNotNone(seen)
        t.now=max(t.now,seen)
        return payload

    def test_owner_profile_to_calendar_to_meet_and_removal_with_no_email(self):
        t=self.team
        tag=self.ready()
        self.assertRegex(tag,r"^\[Studio:Tala-[a-f0-9]{20}\]$")
        self.assertEqual(self.messages(page="&before=42")["calendar_tag"],tag)
        item=event(tag)
        snapshot=self.publish([item])
        member=self.messages()
        self.assertNotIn("email",member)
        self.assertEqual(member["calendar"]["invitations"][0]["title"],"Google Meet")
        invite=self.accept_watch(item)[ACTOR]
        self.verify(invite)
        for session in (self.session,self.reader.session):
            request=session.get.call_args
            self.assertIn("owner%2Btest%40example.org/events",request.args[0])
            fields=request.kwargs["params"]["fields"]
            for field in ("hangoutLink","creator","conferenceData","guestsCanModify","iCalUID","summary"):
                self.assertIn(field,fields)
            self.assertNotIn("description",fields)
        with t.db() as db:
            self.assertFalse(cloud_calendar.contacts(db))
            self.assertFalse(db.table_exists("org_accounts"))
            self.assertFalse(db.table_exists("org_invited"))
        cloud_voice.reserve(t.service,ACTOR,invite.ticket,room=invite.room,expiry=invite.end,invitation=invite)
        setup=cloud_voice.preflight(t.service,invite.ticket,address=invite.address,admitted=True)
        cloud_voice.mark_live(t.service,invite.ticket,"synthetic_only")
        for private in (tag,"Confidential meeting",item["hangoutLink"],invite.address):
            self.assertNotIn(private,str([setup,snapshot,member["calendar"]]))
        t.now+=20
        edited=dict(item,summary="Confidential meeting")
        self.assertFalse(self.watch(edited,running={invite.ticket:invite}))
        changed=self.publish([edited],snapshot)
        self.assertIn("no longer listed",str(changed))
        with t.db() as db:
            self.assertFalse(org_attendance.allowed(db,invite.ticket,t.now))
            self.assertFalse(db.table_exists("org_turns"))
        t.service.swarm.org_api_request.assert_not_called()
        t.smtp.assert_not_called()

    def assert_absent(self,*events):
        self.assertFalse(self.poll(*events))
        with self.team.db() as db:
            roster=reader._roster(db,self.config)
        snapshot=reader._matches(list(events),source.OWNER,roster,self.team.now,track=True)
        self.assertFalse(any(snapshot[key] for _,key in roster.values()))

    def test_opt_in_and_owner_only_projection(self):
        t=self.team
        t.join(t.invite())
        self.assertNotIn("calendar_tag",self.messages())
        self.consent()
        tag=self.messages()["calendar_tag"]
        with patch.dict(os.environ,STUDIO_CALENDAR_TAGS="true"):
            self.assertNotIn("calendar_tag",self.messages())
            self.assert_absent(event(tag))
            self.assertNotIn("iCalUID",self.session.get.call_args.kwargs["params"]["fields"])
        with patch.dict(os.environ,STUDIO_SHARED_VOICE="0"):
            self.assertNotIn("calendar_tag",self.messages())
            self.assert_absent(event(tag))
        with patch.object(t.user,"role","viewer"):
            self.assertNotIn(tag,str(self.messages(expected=403)))
        self.assertNotIn(tag,str(agent_arrival.call(t.agent,"status",{},t.send)))

    def test_unknown_or_imprecise_markers_never_invite(self):
        tag=self.ready()
        for text in ("Tala","@Tala","[Studio:Tala]",tag+" later",tag+" "+tag,
                     tag+" ",tag+".","Subject"+tag,"Subject  "+tag,tag.upper(),
                     tag[:-2]+"ZZ]",tag.replace("Tala","Another"),"See "+tag+" in notes"):
            with self.subTest(text=text):
                self.assert_absent(event(tag,summary=text,description=tag,location=tag))
        with self.team.db() as db:
            token=cloud_calendar.contacts(db,config=self.config)[ACTOR]
        self.assert_absent(event(tag,summary="A call",attendees=[dict(email=token,responseStatus="accepted")]))

    def test_foreign_imported_guest_editable_and_unconfirmed_events_are_ignored(self):
        tag=self.ready()
        forged=dict(OWNER,email="other@example.org",displayName=source.OWNER)
        for change in (dict(creator=forged),dict(organizer=forged),dict(creator={"email":source.OWNER}),
                       dict(organizer=dict(OWNER,self=False)),dict(creator=dict(OWNER,email="owner@example.org")),
                       dict(guestsCanModify=True),dict(guestsCanModify=0),dict(locked=True),dict(privateCopy=True),
                       dict(eventType="fromGmail"),dict(status="cancelled"),dict(status="tentative"),
                       dict(iCalUID="0abcde1@outside.invalid"),
                       dict(iCalUID="other@google.com"),dict(iCalUID=None),
                       dict(conferenceData={}),dict(hangoutLink="https://meet.google.com/xyz-uvwx-lmn"),
                       dict(hangoutLink="https://example.invalid/"+CODE),dict(hangoutLink=None),
                       dict(start={"date":"2026-02-14"})):
            with self.subTest(change=change):
                self.assert_absent(dict(event(tag),**change))
        with self.assertRaisesRegex(reader.ReaderError,"limited"):
            self.assert_absent(event(tag,attendeesOmitted=True))
        self.assert_absent(event(tag),event(tag,status="cancelled"))
        self.assert_absent(event(tag),event(tag))

    def test_renewed_consent_cannot_accept_an_old_event_or_receipt(self):
        tag=self.ready()
        item=event(tag)
        invite=self.poll(item)[ACTOR]
        self.publish([item])
        self.assertTrue(self.messages()["calendar"]["invitations"])
        self.consent(False)
        self.assertNotIn("calendar_tag",self.messages())
        self.assert_absent(item)
        self.consent()
        next_tag=self.messages()["calendar_tag"]
        self.assertNotEqual(tag,next_tag)
        self.assertEqual(self.messages()["calendar"]["state"],"unavailable")
        self.assert_absent(item)
        self.assertRaises(store.Conflict,self.verify,invite)
        self.assertIn(ACTOR,self.poll(event(next_tag)))
        with self.team.db(True) as db:
            row=store.member(db,ACTOR)
            for role in ("Temporary role",row["role"]):
                db.execute("UPDATE org_members SET role=%s WHERE id=%s",(role,ACTOR))
        self.assertNotIn("calendar_tag",self.messages())
        self.assert_absent(event(next_tag))

    def test_native_recurring_occurrence_and_scheduled_overlap(self):
        tag=self.ready()
        now=self.team.now
        clock=datetime.fromtimestamp(now,timezone.utc)
        series="12abcde"
        recurring=event(tag,ident=series+clock.strftime("_%Y%m%dT%H%M%SZ"),
                        recurringEventId=series,iCalUID=series+"@google.com",
                        originalStartTime={"dateTime":clock.isoformat()})
        self.assertIn(ACTOR,self.poll(recurring))
        self.assert_absent(dict(recurring,originalStartTime=source.event(now+1)["start"]))
        self.assert_absent(dict(recurring,recurringEventId="other"))
        self.assertFalse(self.poll(recurring,event(tag)))
        future=event(tag,start=now+3600)
        self.assertFalse(self.poll(future))
        self.publish([future])
        self.assertEqual(len(self.messages()["calendar"]["invitations"]),1)
        self.team.now+=3600
        self.assertIn(ACTOR,self.poll(future))

    def test_two_signed_people_with_same_first_name_and_a_departure(self):
        first=self.ready()
        t=self.team
        t.api(dict(action="access",goal="Review a draft",enabled=True,preview=t.api()["access"]["preview"]))
        code=t.api(dict(action="invite",batch=t.api()["batch"]))["invitation"]
        member=Agent.create(t.root/"other","Tala Field")
        agent_arrival.join(member,code,dict(PROFILE,name=member.name),t.send)
        preview=agent_arrival.call(t.agent,"placement",dict(action="preview"),t.send)["result"]
        row,=preview["packet"]["applications"]
        agent_arrival.call(t.agent,"placement",dict(action="apply",operation="place",grant=preview["grant"],
            stamp=preview["stamp"],plan=dict(placements=[place(row["application"])])),t.send)
        who=agent_arrival.call(member,"status",{},t.send)["member"]
        self.consent(agent=member)
        second=self.messages(who)["calendar_tag"]
        self.assertNotEqual(first,second)
        self.assertTrue(second.startswith("[Studio:Tala-"))
        self.assertEqual(set(self.poll(event(second))),{who})
        item=event(first+" "+second)
        self.assertEqual(set(self.poll(item)),{ACTOR,who})
        self.publish([item])
        with t.db() as db:
            self.assertEqual(self.reader.status(db,t.now)["matched"],2)
            contacts=cloud_calendar.contacts(db,config=self.config)
            self.assertEqual(set(contacts),{ACTOR,who})
            for actor,other in ((ACTOR,who),(who,ACTOR)):
                with patch.object(org_voice_access,"_grant",wraps=org_voice_access._grant) as checked:
                    cloud_calendar.verify(db,actor,contacts[actor],config=self.config)
                self.assertEqual([call.args[1] for call in checked.call_args_list],[actor])
                with self.assertRaises(store.Conflict):
                    cloud_calendar.verify(db,actor,contacts[other],config=self.config)
            with patch.object(org_voice_access,"_grant",wraps=org_voice_access._grant) as checked:
                with self.assertRaises(store.Conflict):
                    cloud_calendar.verify(db,"missing",contacts[ACTOR],config=self.config)
            checked.assert_not_called()
            self.assertEqual(cloud_calendar.contacts(db,config=self.config),contacts)
            before=self.reader.changes(db,t.now)
            for actor in (ACTOR,who,"missing"):
                with patch.object(org_voice_access,"_grant",wraps=org_voice_access._grant) as checked:
                    current=self.reader.member(db,actor,t.now)
                self.assertEqual([call.args[1] for call in checked.call_args_list],
                                 [] if actor=="missing" else [actor])
                if actor=="missing":
                    self.assertIsNone(current)
                else:
                    self.assertEqual(len(current["invitations"]),1)
                    self.assertEqual(current["invitations"][0]["title"],"Google Meet")
            self.assertEqual(self.reader.changes(db,t.now),before)
        agent_arrival.call(member,"leave",{},t.send)
        self.assertEqual(set(self.poll(item)),{ACTOR})
        with t.db() as db:
            self.assertIsNone(self.reader.member(db,who,t.now))
            self.assertEqual(len(self.reader.member(db,ACTOR,t.now)["invitations"]),1)
            self.assertEqual(self.reader.status(db,t.now)["matched"],1)
        t.smtp.assert_not_called()

    letter=verified.CalendarGuests.letter

    def test_verified_inbox_never_gets_a_second_selector(self):
        tag=self.ready()
        agent,actor=verified.CalendarGuests.applicant(self)
        self.consent(agent=agent)
        self.assertNotIn("calendar_tag",self.messages(actor))
        item=event(tag,attendees=[dict(email=verified.GUEST,responseStatus="accepted")])
        self.assertEqual(set(self.poll(item)),{ACTOR,actor})
        snapshot=self.publish([item])
        self.assertNotIn(tag,str(snapshot))
        self.assertNotIn("Confidential meeting",str(snapshot))
        self.assertEqual(self.messages(actor)["calendar"]["invitations"][0]["title"],"Invitation")
        with self.team.db(True) as db:
            # An overlapping current proved inbox makes this identity ambiguous.
            # Neither the prior cached invitation nor the previous tag can revive.
            db.execute("SAVEPOINT conflicting_mailbox")
            from tests.meet_fixtures import verified_guest
            verified_guest(db,self.team.service,ACTOR,verified.GUEST.upper(),expect=False)
            self.assertIsNone(self.reader.member(db,actor,self.team.now))
            self.assertIsNone(self.reader.member(db,ACTOR,self.team.now))
            self.assertEqual(self.reader.status(db,self.team.now)["matched"],0)
            db.execute("ROLLBACK TO conflicting_mailbox")
            db.execute("RELEASE conflicting_mailbox")
        self.team.now+=30
        item["attendees"][0]["responseStatus"]="declined"
        self.assertEqual(set(self.poll(item)),{ACTOR})
        self.publish([item])
        self.assertFalse(self.messages(actor)["calendar"]["invitations"])

    def test_conflicting_occurrence_never_admits_either_recipient(self):
        tag=self.ready()
        agent,actor=verified.CalendarGuests.applicant(self)
        self.consent(agent=agent)
        item=event(tag,attendees=[dict(email=verified.GUEST,responseStatus="accepted")])
        cancelled=dict(id=item["id"],status="cancelled")
        for rows in ([item,cancelled],[cancelled,item],[item,item]):
            self.assertFalse(self.poll(*rows))
            self.assertFalse(self.watch(*rows))
            self.publish(rows)
            for member in (ACTOR,actor):
                self.assertFalse(self.messages(member)["calendar"]["invitations"])
        self.assertEqual(set(self.poll(item,dict(cancelled,id="unrelated"))),{ACTOR,actor})

    def test_cancellation_reaches_owner_without_starting_a_turn(self):
        tag=self.ready()
        item=event(tag)
        first=self.publish([item])
        self.team.now+=30
        deleted=dict(id=item["id"],status="cancelled")
        receipt=self.publish([deleted],first)
        self.assertFalse(self.watch(deleted))
        account=self.messages()["calendar"]
        self.assertEqual(account["invitations"],[])
        self.assertEqual(account["recent_changes"][0]["change"],"cancelled")
        self.assertNotIn(tag,str(receipt))
        with self.team.db() as db:
            self.assertFalse(db.table_exists("org_turns"))
        self.team.service.swarm.org_api_request.assert_not_called()

    def test_signed_revocation_during_calendar_read_withholds_old_snapshot(self):
        item=event(self.ready())
        def revoke(*args,**kwargs):
            self.consent(False)
            return source.page(items=[item])
        self.reader.session.get.side_effect=revoke
        self.assertEqual(self.publish([item]),{})
        self.assertNotIn("calendar_tag",self.messages())
        self.assertFalse(self.watch(item))

    def test_actual_watcher_rechecks_a_corrected_title_before_continuing(self):
        tag=self.ready()
        item=event(tag)
        self.session.get.return_value=source.page(items=[item])
        # Real read offers this occurrence; explicit actor choice precedes
        # the watcher whose subsequent Calendar edit must stop the visit.
        self.accept_watch(item)
        seen=[]
        async def run():
            stopped=asyncio.Event()
            async def visit(service,api,lobby,invite,floor):
                seen.append(invite.actor)
                self.session.get.return_value=source.page(items=[dict(item,summary="Meeting")])
                try:
                    await asyncio.Future()
                finally:
                    stopped.set()
            async with asyncio.timeout(3):
                await cloud_meet.watch(self.team.service,self.calendar,self.api,None,stopped,
                                       interval=.01,attend=visit,observe=Mock())
        asyncio.run(run())
        self.assertEqual(seen,[ACTOR])
        self.assertGreaterEqual(self.session.get.call_count,2)
        self.api.assert_not_called()

    def test_operator_tag_does_not_depend_on_a_vault_key_or_a_hosted_model(self):
        from studio import cloud_operator_live as operator
        t=self.team
        self.config.model=""
        t.service.vault.metadata=lambda:dict(revision=1,configured=False)
        t.service.vault.read=Mock(side_effect=AssertionError("No hosted key"))
        self.enterContext(patch.dict(os.environ,STUDIO_LIVE_OPERATOR="synthetic"))
        route=self.enterContext(patch.object(operator,"route",return_value="operator-one"))
        t.join(t.invite())
        public=agent_arrival.public_key(t.agent,create=False)
        self.enterContext(patch.object(operator,"operator",return_value=public))
        self.consent()
        tag=self.messages()["calendar_tag"]
        invite=self.accept_watch(event(tag))[ACTOR]
        cloud_voice.reserve(t.service,ACTOR,invite.ticket,room=invite.room,expiry=invite.end,invitation=invite)
        identity=cloud_voice.credential(t.service,invite.ticket,address=invite.address)
        self.assertTrue(cloud_voice.operator_binding(identity))
        setup=cloud_voice.preflight(t.service,invite.ticket,address=invite.address,expected=identity,admitted=True)
        self.assertNotIn(tag,str(setup))
        self.assertNotIn(invite.address,str(setup))
        packet=dict(type="session.start",session=setup)
        operator._signed(identity,"nonce",packet)
        route.return_value="a-new-operator"
        self.assertNotIn("calendar_tag",self.messages())
        self.assert_absent(event(tag))
        self.assertRaises(store.Conflict,operator._signed,identity,"nonce",packet)
        t.service.vault.read.assert_not_called()
