"""Signed calendar observations never create a visit until the actor decides."""
from dataclasses import replace
from unittest import TestCase
from uuid import uuid4

from studio import agent_arrival, agent_messages, cloud_meet, cloud_voice, org_attendance, org_store as store
from tests.meet_fixtures import event
from tests.signed_service_fixture import SignedServiceHistory
from tests.test_app_meet_worker import connect, admit


class VoluntaryMeet(TestCase):
    def setUp(self):
        self.f = f = SignedServiceHistory(self, worker=True)
        self.actor = f.peer
        self.agent = f.team.agent
        self.client = connect(f.team, f.team.exchange)
        self.app, = self.client.catalog()["items"]
        self.invite = event(self.actor, f.now)
        with self.db(True) as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                       VALUES(%s,'email','agentmail',%s,%s,'test',%s)""",
                       (self.actor,self.actor,self.invite.address,f.now))

    def db(self, write=False):
        return store.database(self.f.path,write=write)

    def sync(self, events):
        with self.db(True) as db:
            return org_attendance.sync(db,events,self.f.now,deployment=self.f.service.config.deployment)

    def call(self, name, request=None, **arguments):
        tool = next(t for t in self.client.tools(self.app)["items"] if t["name"] == name)
        return self.client.call(self.app,tool,arguments,request_id=request or uuid4().hex)["data"]

    def observations(self, after=0):
        return [e for e in agent_messages.events(self.agent,self.f.team.exchange,after=after)["events"]
                if e.get("coordination",{}).get("type","").startswith("meet.")]

    def test_start_while_working_and_later_voluntary_join(self):
        f = self.f
        upcoming = replace(self.invite,start=f.now+20,end=f.now+900)
        # Existing private work remains pending through the ordinary observation.
        goal = self.agent.goal("Finish the current task")
        with self.agent.store() as db:
            before = tuple(db.execute("SELECT * FROM goals WHERE id=?",(goal,)).fetchone())
        self.assertFalse(self.sync({}))
        self.assertFalse(self.observations())
        f.now = upcoming.start
        self.assertFalse(self.sync({self.actor:upcoming}))
        started, = self.observations()
        self.assertEqual(started["coordination"]["type"],"meet.started")
        self.assertEqual(started["coordination"]["facts"],{"starts":upcoming.start})
        pending = self.call("my_visit")["meet"]
        self.assertEqual(pending["state"],"offered")
        self.assertEqual(started["coordination"]["object"],"meet:"+pending["reference"])
        f.restart()
        self.assertEqual(self.call("my_visit")["meet"],pending)
        self.assertEqual(self.observations(),[started])
        with self.assertRaises(store.Conflict):
            cloud_voice.reserve(f.service,self.actor,upcoming.ticket,room=upcoming.room,
                                expiry=upcoming.end,invitation=upcoming)
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_calls").fetchone()[0],0)
        f.now += 10
        self.assertFalse(self.sync({self.actor:upcoming}))
        with self.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT * FROM goals WHERE id=?",(goal,)).fetchone()),before)
        self.assertEqual(self.call("my_visit")["meet"],pending)
        decision_id = uuid4().hex
        chosen = self.call("attend",request=decision_id,reference=pending["reference"],intent="join")
        self.assertTrue(chosen["accepted"])
        self.assertEqual(chosen["status"],"I’ve requested to join this Meet. Admission is pending.")
        saved=self.client.receipt(self.app,decision_id)
        self.assertEqual((saved["state"],saved["effect"],saved["summary"]),
                         ("succeeded","change","My Meet attendance"))
        self.assertNotIn("data",saved)
        tool=next(t for t in self.client.tools(self.app)["items"] if t["name"]=="attend")
        self.assertEqual(self.client.call(self.app,tool,dict(reference=pending["reference"],intent="join"),
                                         request_id=decision_id),saved)
        ready = self.sync({self.actor:upcoming})[self.actor]
        admit(f.service,ready)
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_calls").fetchone()[0],1)
        self.assertNotIn(started,self.observations())

    def test_current_offer_acquires_grant_and_renews_once_between_calendar_polls(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from studio.agent_store import digest
        f=self.f
        def consent(enabled):
            return agent_arrival.voice(self.agent,f.team.exchange,enabled=enabled,worker=True,meet=True)
        self.assertFalse(consent(False)["enabled"])
        # A verified source can retain an unanswered current invitation
        # before the current signer has approved Meet. No grant, no event.
        self.assertFalse(self.sync({self.actor:self.invite}))
        self.assertEqual(self.observations(),[])
        with self.db() as db:
            row=org_attendance._row(db,self.invite.ticket)
            self.assertEqual(row["state"],"offered")
            self.assertIsNone(row["start_event"])
        api=Mock(side_effect=AssertionError("No participant service call before the actor chooses"))
        calendar=SimpleNamespace(poll=lambda now,**kw:{self.actor:self.invite})
        def poll():
            self.assertFalse(cloud_meet._poll(f.service,calendar,api,f.now,{}))
            api.assert_not_called()
            with self.db() as db:
                self.assertFalse(db.execute("SELECT 1 FROM org_calls").fetchone())
        def current_event():
            event,=self.observations()
            with self.db() as db:
                row=org_attendance._row(db,self.invite.ticket)
                self.assertEqual((row["state"],row["start_event"]),("offered",event["id"]))
                applicant,revision=db.execute("""SELECT a.id,g.revision FROM org_arrivals a
                    JOIN org_voice_grants g ON g.applicant=a.id WHERE a.member=%s AND a.state='placed'
                    AND g.seat!=''""",(self.actor,)).fetchone()
                self.assertEqual(tuple(db.execute("SELECT applicant,pin FROM org_coord_audience WHERE event=%s",
                    (event["id"],)).fetchone()),(applicant,digest([applicant,revision])))
                self.assertEqual(event["coordination"]["object"],"meet:"+org_attendance._reference(row))
                self.assertEqual(event["coordination"]["expires"],row["expires"])
                count=db.execute("SELECT count(*) FROM org_coord_events").fetchone()[0]
            return event,count
        first_grant=consent(True)
        self.assertTrue(first_grant["enabled"])
        poll();first,count=current_event()
        for _ in range(3):
            f.now+=2;poll();self.assertEqual(current_event(),(first,count))
        # The two real signed grant changes happen between Calendar reads.
        # The unchanged appointment never got an explicit decision to enter.
        self.assertFalse(consent(False)["enabled"])
        self.assertFalse(self.observations())
        renewed=consent(True)
        self.assertTrue(renewed["enabled"])
        self.assertGreater(renewed["revision"],first_grant["revision"])
        f.now+=2;poll();second,after=current_event()
        self.assertGreater(second["id"],first["id"])
        self.assertEqual(after,count+1)
        self.assertNotEqual(second["coordination"]["object"],first["coordination"]["object"])
        for _ in range(3):
            f.now+=2;poll();self.assertEqual(current_event(),(second,after))
        # A real earlier end retires the prior source and publishes only
        # the shortened exact offer, not an extra unchanged reminder.
        self.invite=replace(self.invite,end=f.now+300)
        poll();shortened,short_count=current_event()
        self.assertGreater(shortened["id"],second["id"])
        self.assertEqual(shortened["coordination"]["expires"],self.invite.end)
        self.assertEqual(short_count,after+1)
        self.assertNotEqual(shortened["coordination"]["object"],second["coordination"]["object"])
        after=short_count
        f.now+=2;poll();self.assertEqual(current_event(),(shortened,after))
        offer=self.call("my_visit")["meet"]
        self.assertEqual(offer["state"],"offered")
        self.assertEqual(offer["ends"],self.invite.end)
        self.assertTrue(self.call("attend",reference=offer["reference"],intent="leave")["accepted"])
        self.assertFalse(consent(False)["enabled"])
        self.assertTrue(consent(True)["enabled"])
        poll()
        self.assertFalse(self.observations())
        self.assertEqual(self.call("my_visit")["meet"]["state"],"staying out")
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_coord_events").fetchone()[0],after)
        # An explicit later withdrawal still invalidates the old reference.
        self.assertFalse(self.sync({}))
        self.assertFalse(self.observations())

    def test_decline_current_offer_then_explicit_return_or_withdrawal(self):
        f=self.f
        self.assertFalse(self.sync({self.actor:self.invite}))
        offer=self.call("my_visit")["meet"]
        self.assertTrue(self.call("attend",reference=offer["reference"],intent="leave")["accepted"])
        f.now+=5
        self.assertFalse(self.sync({self.actor:self.invite}))
        out=self.call("my_visit")["meet"]
        self.assertEqual(out["state"],"staying out")
        self.assertTrue(self.call("attend",reference=out["reference"],intent="join")["accepted"])
        accepted=self.sync({self.actor:self.invite})[self.actor]
        self.assertEqual(accepted.attempt,0)
        self.assertFalse(self.sync({}))
        with self.db(True) as db:
            result=org_attendance.request(db,self.actor,f.now,offer["reference"],"join")
            self.assertFalse(result["accepted"])
            self.assertEqual(db.execute("SELECT count(*) FROM org_calls").fetchone()[0],0)
        self.assertFalse(any(e["coordination"]["type"]=="meet.started" for e in self.observations()))


class PrivateTagObservation(TestCase):
    def test_verified_tag_gets_same_current_offer_without_automatic_admission(self):
        from tests.test_calendar_tags import CalendarTags,event
        f=CalendarTags()
        self.addCleanup(f.doCleanups)
        f.setUp()
        tag=f.ready()
        t=f.team
        scheduled=event(tag,start=t.now+20)
        self.assertFalse(f.watch(scheduled))
        t.now+=20
        self.assertFalse(f.watch(scheduled))
        observations=[e for e in agent_messages.events(t.agent,t.send)["events"]
                      if e.get("coordination",{}).get("type")=="meet.started"]
        started,=observations
        with t.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_calls").fetchone()[0],0)
        self.assertFalse(f.watch(scheduled))
        self.assertEqual([e for e in agent_messages.events(t.agent,t.send)["events"]
                          if e.get("coordination",{}).get("type")=="meet.started"],[started])
        self.assertFalse(f.watch({"id":scheduled["id"],"status":"cancelled"}))
        self.assertFalse(any(e.get("coordination",{}).get("type")=="meet.started"
                             for e in agent_messages.events(t.agent,t.send)["events"]))
