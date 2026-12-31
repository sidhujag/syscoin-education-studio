"""Clock, roster, and real local call lifecycles. No Google or model accounts."""
import asyncio
from dataclasses import replace
from datetime import datetime, timezone
import time
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from studio import cloud_calendar as calendar, cloud_meet as meet, cloud_operator_live, cloud_voice
from studio import org_attendance as attendance, org_store as store
from studio.cloud_meet_presence import Attendance
from tests import test_meet_receipts as fixtures
from tests.test_meet_organizer import edge, NAME


class Owner(TestCase):
    def setUp(self):
        self.events = {}
        self.owner = Attendance()

    def report(self, *rows, organizer=NAME):
        for row in rows:
            self.events[row["participant_uuid"], row["timestamp_ms"], row["event_type"]] = row
        self.owner.update(self.events, organizer)
        return self.owner.confirmed, self.owner.left

    def test_name_alone_never_grants_overtime_and_someone_else_can_leave(self):
        self.assertEqual(self.report(edge("other"), edge("chair", "Other",host=True)), (False, False))
        self.assertEqual(self.report(edge("owner","Rene\u0301e Stone",at=1200,host=True)), (True, False))
        self.assertEqual(self.report(edge("other",kind="leave",at=1400)), (True, False))
        self.assertEqual(self.report(edge("owner",kind="leave",at=2100)), (False, True))
        self.assertEqual(self.report(edge("owner",at=2400,host=True)), (False, True))

    def test_a_late_organizer_resolves_the_provisional_chair_only_once(self):
        self.assertEqual(self.report(edge("early","Chair",host=True),organizer=""), (True,False))
        self.assertEqual(self.report(edge("owner",at=1120,host=True)), (True,False))
        self.assertEqual(self.report(edge("early",kind="leave",at=1200)), (True,False))
        self.assertEqual(self.report(edge("other","Chair",at=1300,host=True),
                                     edge("owner",kind="leave",at=1320),organizer="Chair"), (False,True))

    def test_updated_invitation_can_resolve_a_never_matched_owner(self):
        host = dict(edge("lead",host=True),participant_user_uuid="alice")
        self.assertEqual(self.report(host, edge("guest","Visitor"),organizer="Short name"), (False,False))
        self.assertEqual(self.report(organizer="Different label"), (False,False))
        self.assertEqual(self.report(), (True,False))
        self.assertEqual(self.report(edge("guest","Visitor",kind="update",at=1210,host=True),
                                     edge("lead",kind="leave",at=1220), organizer="Visitor"), (False,True))

    def test_new_organizer_can_resolve_an_ambiguous_name_but_departure_alone_cannot(self):
        self.assertEqual(self.report(edge("p",host=True), edge("q",host=True),
                                     edge("r","Chair",host=True)), (False,False))
        self.assertEqual(self.report(edge("q",kind="leave",at=1120)), (False,False))
        self.assertEqual(self.report(organizer="Chair"), (True,False))
        self.assertEqual(self.report(edge("r",kind="leave",at=1130)), (False,True))

    def test_a_corrected_name_can_confirm_a_departure_already_in_the_roster(self):
        self.assertEqual(self.report(edge("lead",host=True), edge("guest","Observer"),
                                     organizer="Unmatched"), (False,False))
        self.assertEqual(self.report(edge("lead",kind="leave",at=1400),
                                     organizer="Unmatched"), (False,False))
        self.assertEqual(self.report(), (False,True))

    def test_same_person_changes_device_and_different_person_retains_name(self):
        phone=dict(edge("p",host=True),participant_user_uuid="host")
        self.assertEqual(self.report(phone), (True, False))
        laptop=dict(edge("b","Different label",at=1120,host=True),participant_user_uuid="host")
        self.assertEqual(self.report(edge("p",kind="leave",at=1100),laptop), (True, False))
        self.assertEqual(self.report(edge("b",kind="leave",at=1400),
                         dict(edge("c",at=1400,host=True),participant_user_uuid="other")), (False, True))

    def test_multiple_devices_cannot_be_resolved_by_display_name(self):
        self.assertEqual(self.report(edge("one",host=True),edge("two",host=True)),(False,False))
        self.assertEqual(self.report(edge("two",kind="leave",at=1100)),(False,False))

    def test_host_left_during_initial_roster_read(self):
        self.assertEqual(self.report(edge("person",kind="leave"),edge("person",host=True)),(False,True))

    def test_host_role_is_required_even_when_calendar_has_no_display_name(self):
        self.assertEqual(self.report(edge("a"),organizer=""), (False,False))
        self.assertEqual(self.report(edge("b",at=1100,host=True),organizer=""), (True,False))
        self.assertEqual(self.report(edge("b",kind="update",at=1200),organizer=""), (False,False))
        self.assertEqual(self.report(edge("b",kind="leave",at=1300),organizer=""), (False,True))


def stamp(t):
    return dict(dateTime=datetime.fromtimestamp(t,timezone.utc).isoformat())


class QuietVisit(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = f = fixtures.ReturnWatch()
        f.addCleanup = self.addCleanup
        f.enterContext = self.enterContext
        await f.asyncSetUp()
        self.path = f.path
        self.owner = "owner@example.invalid"
        self.contacts = {f.actor:f.invite.address}
        self.event = dict(id="quiet", start=stamp(f.now-1810), end=stamp(f.now+25),
            organizer=dict(email=self.owner,displayName=NAME), status="confirmed",
            attendees=[dict(email=f.invite.address,responseStatus="accepted")], hangoutLink=f.invite.link)
        self.invite = self.poll(f.now)[f.actor]
        self.ticket = self.invite.ticket
        f.calendar.poll=self.poll
        f.invite=self.invite

    def poll(self, now, *, replies=None, following=None):
        return calendar.invitations([self.event],self.owner,self.contacts,now,
                                    replies=replies,following=following)

    def join(self):
        f=self.f
        from tests.meet_fixtures import choose_join
        choose_join(f.service,self.invite)
        cloud_voice.reserve(f.service,f.actor,self.ticket,room=self.invite.room,
                            invitation=self.invite,expiry=self.invite.start+cloud_voice.LENGTH)
        cloud_voice.mark_live(f.service,self.ticket,"one")

    def observe(self, db, now):
        attendance.observe_host(db,self.ticket,now)
        return attendance.following(db,now)

    def test_current_continuation_only_reads_its_exact_host(self):
        from tests.native_pg_metrics import measure_reads
        f=self.f
        self.join()
        with store.database(self.path,write=True) as db:
            permits=self.observe(db,f.now)
            original=self.poll(f.now,following=permits)
            self.assertEqual(set(original),{f.actor})
            with measure_reads() as work:
                active=attendance.sync(db,original,f.now)
            self.assertEqual(active,original)
            self.assertEqual(active[f.actor].ticket,self.ticket)
            selected=[q for q in work.statements if "JOIN org_meet_hosts h ON h.ticket=a.ticket" in q]
            self.assertEqual(len(selected),1)
            self.assertIn("AND a.ticket=%s",selected[0],"Continuation reopened every current host permit")
            self.assertEqual(attendance.following(db,f.now,ticket=self.ticket),
                             {k:v for k,v in attendance.following(db,f.now).items() if k[0]==f.actor})
            self.assertFalse(attendance.following(db,f.now,ticket="not-current"))
            self.assertTrue(attendance.allowed(db,self.ticket,f.now))

    def test_event_end_is_not_a_fresh_invitation(self):
        f=self.f
        self.join()
        with store.database(self.path,write=True) as db:
            for delta in (0,20,40,60,80,100):
                now=f.now+delta
                if delta:
                    self.observe(db,now-10)
                permits=self.observe(db,now)
                invitations=self.poll(now,following=permits)
                self.assertTrue(attendance.allowed(db,self.ticket,now))
                if now>=self.invite.end:
                    self.assertFalse(self.poll(now))
                    self.assertNotIn(f.actor,self.poll(now,following={}))
                active=attendance.sync(db,invitations,now)[f.actor]
                self.assertEqual((active.scheduled,active.end),(self.invite.end,now+attendance.FRESH))
                self.assertEqual(active.ticket,self.ticket)
                with self.assertRaises(store.Conflict):
                    attendance.claim(db,invitations[f.actor],now)
            self.assertFalse(attendance.following(db,now+16))
            self.assertFalse(attendance.allowed(db,self.ticket,now+16))
            self.assertEqual(db.execute("SELECT count(*) FROM org_calls").fetchone()[0],1)

    def test_a_late_roster_read_cannot_revive_a_call_or_extend_its_recording_window(self):
        self.join()
        with store.database(self.path,write=True) as db:
            start=self.f.now
            permits=self.observe(db,start)
            attendance.sync(db,self.poll(start,following=permits),start)
            end=self.invite.end
            self.assertTrue(attendance.allowed(db,self.ticket,end-1))
            self.assertEqual(attendance.window(db,self.ticket,end),(False,end))
            self.assertFalse(self.observe(db,end+1))
            self.assertFalse(attendance.allowed(db,self.ticket,end+1))

    def test_losing_the_roster_match_withdraws_only_extra_time(self):
        self.join()
        f=self.f
        with store.database(self.path,write=True) as db:
            now=f.now+19
            permits=self.observe(db,now)
            self.assertTrue(permits)
            attendance.sync(db,self.poll(now,following=permits),now)
            end=self.invite.end
            self.assertTrue(attendance.allowed(db,self.ticket,end))
            attendance.observe_host(db,self.ticket,None)
            self.assertTrue(attendance.allowed(db,self.ticket,end-1))
            self.assertEqual(attendance.window(db,self.ticket,end),(False,end))
            self.assertFalse(attendance.following(db,now))
            self.assertTrue(self.observe(db,end-1))
            self.assertTrue(attendance.allowed(db,self.ticket,end))

    def test_separate_caption_and_participant_cursors(self):
        from studio.cloud_captions import Captions
        events=[edge("lead",host=True)]
        requests=[]
        def api(path,body=None,*,timeout=None):
            requests.append(path)
            if "/participant_events" in path:
                return dict(results=list(events))
            if len(requests)==3:
                raise TimeoutError()
            return []
        api.supports_roster=True
        captions=Captions(api,"bot_1",0)
        chair=Attendance()
        captions.ingest(*captions.fetch(30000))
        chair.update(captions.events,NAME)
        self.assertTrue(chair.confirmed)
        events.append(edge("lead",kind="leave",at=31000))
        captions.ingest(*captions.fetch(48000))
        chair.update(captions.events,NAME)
        self.assertTrue(chair.left)
        self.assertEqual(captions.transcript_watermark,30000)
        self.assertEqual(captions.watermark,48000)
        captions.ingest(*captions.fetch(50000))
        self.assertEqual(captions.transcript_watermark,50000)
        self.assertEqual(requests[2],requests[4])
        self.assertNotEqual(requests[3],requests[5])

    def test_revocation_cannot_be_undone_by_a_stale_snapshot(self):
        f=self.f
        self.join()
        with store.database(self.path,write=True) as db:
            permits=self.observe(db,f.now)
            original=self.poll(f.now,following=permits)
            self.assertTrue(original)
            self.event["attendees"][0]["responseStatus"]="declined"
            self.assertFalse(attendance.sync(db,self.poll(f.now,following=permits),f.now))
            self.assertFalse(self.observe(db,f.now+1))
            self.assertFalse(attendance.sync(db,original,f.now+1))
            self.assertFalse(attendance.allowed(db,self.ticket,f.now+1))

    def test_lost_overrun_can_be_reverified_only_while_still_admitted(self):
        f=self.f
        self.join()
        with store.database(self.path,write=True) as db:
            end=self.invite.end
            def renew(now):
                return attendance.sync(db,self.poll(now,following=self.observe(db,now)),now)[f.actor]
            self.assertGreater(renew(f.now).end,end)
            attendance.observe_host(db,self.ticket,None)
            current=attendance.sync(db,self.poll(end-10),end-10)[f.actor]
            self.assertEqual(current.end,end)
            self.assertEqual(attendance.window(db,self.ticket,end-10),(True,end))
            extension=renew(end-5)
            self.assertEqual(extension.ticket,self.ticket)
            self.assertGreater(extension.end,end)
            self.assertTrue(attendance.allowed(db,self.ticket,end))
            attendance.observe_host(db,self.ticket,None)
            self.assertFalse(self.observe(db,end+1))
            self.assertFalse(attendance.allowed(db,self.ticket,end+1))

    def test_shorter_meeting_and_different_link_cannot_be_extended(self):
        f=self.f
        self.join()
        with store.database(self.path,write=True) as db:
            permits=self.observe(db,f.now)
            self.event["end"]=stamp(f.now+10)
            shortened=attendance.sync(db,self.poll(f.now,following=permits),f.now)[f.actor]
            self.assertEqual(shortened.end,f.now+10)
            self.assertFalse(self.observe(db,f.now+1))
            self.event["hangoutLink"]="https://meet.google.com/xyz-efgh-hij"
            self.assertFalse(attendance.sync(db,self.poll(f.now+2,following=permits),f.now+2))
            self.assertFalse(attendance.allowed(db,self.ticket,f.now+2))

    async def test_live_quiet_meeting_stops_on_the_owner_departure(self):
        f=self.f
        events=[edge("guest"),edge("lead",host=True)]
        def api(path,body=None,*,timeout=None):
            if "/participant_events" in path:
                return dict(results=list(events))
            if "/transcript" in path:
                raise TimeoutError("No captions available")
            return f.api(path,body)
        api.supports_roster=True
        # The actor-side mock starts only after the real signed Meet preflight.
        self.enterContext(patch.object(cloud_operator_live,"meeting",side_effect=f.connect))
        # First verify the actual Calendar invitation, then let the actor
        # choose before starting the transport watcher. Its normal 20-second
        # scan can otherwise be longer than this test's 14-second purpose:
        # actual host departure after an already admitted quiet meeting.
        self.assertFalse(await asyncio.to_thread(meet._poll,f.service,f.calendar,api,int(time.time()),{}))
        with store.database(self.path,write=True) as db:
            offered=attendance.view(db,f.actor,int(time.time()))
            self.assertEqual(offered["state"],"offered")
            self.assertFalse(db.execute("SELECT 1 FROM org_calls").fetchone())
            self.assertTrue(attendance.request(db,f.actor,int(time.time()),
                                               offered["reference"],"join")["accepted"])
        watching=asyncio.create_task(meet.watch(f.service,f.calendar,api,f,f.stop))
        try:
            async with asyncio.timeout(14):
                await f.started.get()
                events.append(edge("guest",kind="leave",at=1300))
                while True:
                    with store.database(self.path) as db:
                        # No fast timer. The roster must wake Calendar and
                        # actually commit a renewed lease before the usual poll.
                        expiry = db.execute("SELECT expires FROM org_attendance WHERE ticket=%s",
                                            (self.ticket,)).fetchone()[0]
                        if expiry > self.invite.end:
                            self.assertTrue(attendance.following(db,int(time.time())))
                            break
                    await asyncio.sleep(.05)
                self.assertEqual(f.leaves,[])
                times=f.visits[0]["automatic_leave_settings"]
                self.assertGreater(times["max_uptime_seconds"],1800)
                self.assertEqual(times["silence_timeout_seconds"],times["max_uptime_seconds"])
                events.append(edge("lead",kind="leave",at=1600))
                while not f.leaves:
                    await asyncio.sleep(.05)
        finally:
            f.stop.set()
            await asyncio.wait_for(watching,4)
        self.assertEqual(f.leaves,["/bot_1/leave"])
        self.assertEqual(len(f.visits),1)
        with store.database(self.path) as db:
            self.assertEqual([tuple(r) for r in db.execute("SELECT status,usage_final,live_seconds FROM org_calls")],
                             [("ended",1,7)])
            self.assertFalse(attendance.allowed(db,self.ticket,int(time.time())))
