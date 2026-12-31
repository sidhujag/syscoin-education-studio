"""Two Studio processes sharing a disposable workspace, synthetic Google only."""
import asyncio
from dataclasses import replace
from datetime import datetime, timezone
import json
import os
import threading
import time
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from tests.independent_pg_fixture import IndependentService
from studio.agent_arrival import public_key
from tests.test_pg_invitation_check import CONFIG
from studio import (cloud_calendar, cloud_calendar_bridge as bridge, cloud_invitation_reader as display,
                    cloud_meet, cloud_meet_host as host, cloud_meet_link, cloud_operator_live,
                    org_attendance, org_store as store)


class CalendarBridge(TestCase):
    def setUp(self):
        import requests
        self.enterContext(patch.dict(os.environ, CONFIG, STUDIO_OPERATOR_MEET="1", STUDIO_LIVE_OPERATOR="fixture", STUDIO_SHARED_VOICE="1",
                                     VERCEL_OIDC_TOKEN_FILE="/must/not/use/local/file"))
        self.enterContext(patch.object(cloud_operator_live, "route", return_value="a"*64))
        self.f = f = IndependentService()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.addCleanup(self.assertEqual, f.calls, [])
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("Offline only")))
        f.config = replace(f.config, deployment="dpl_one")
        self.api, self.worker = f.cold(), f.cold()
        self.worker.heartbeat()
        self.path = self.worker.swarm.db_path
        self.actor = f.members["engineering"]
        f.owner = self.api
        self.enterContext(patch.object(cloud_operator_live, "operator", return_value=public_key(f.agents["coordinator"])))
        self.assertTrue(f.agents["engineering"].voice(enabled=True, worker=True, meet=True,
                            approver=f.agents["coordinator"])["enabled"])
        with store.database(self.path, write=True) as db:
            from tests.meet_fixtures import verified_guest
            verified_guest(db,self.api,self.actor,"engineering@example.org")

        def stamp(offset):
            return dict(dateTime=datetime.fromtimestamp(f.now+offset, timezone.utc).isoformat())

        self.event = dict(id="private-source", summary="Engineering review", status="confirmed",
            organizer=dict(email=f.config.owner, displayName="Morgan Lane"), start=stamp(-30), end=stamp(600),
            attendees=[dict(email="engineering@example.org", responseStatus="needsAction"),
                       dict(email="unrelated@example.org", responseStatus="accepted")],
            description="private description", hangoutLink="https://meet.google.com/abc-defg-hij")
        self.page = dict(kind="calendar#events", accessRole="reader", items=[self.event])
        self.token = "request-one"
        self.subjects, self.reads, self.actions = [], [], []
        self.during = self.after = None

        def send(session, req, **kwargs):
            r = requests.Response()
            r.status_code = 200
            r.request = req
            if req.url == "https://sts.googleapis.com/v1/token":
                form = parse_qs(req.body.decode())
                self.subjects.extend(form["subject_token"])
                self.assertEqual(form["audience"], [CONFIG["CLOUD_CALENDAR_PROVIDER"]])
                payload = dict(access_token="fixture-exchange", expires_in=3600, token_type="Bearer")
            elif req.url == ("https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/"
                             + CONFIG["CLOUD_CALENDAR_READER"] + ":generateAccessToken"):
                self.assertEqual(json.loads(req.body)["scope"], [display.SCOPE])
                payload = dict(accessToken="fixture-calendar", expireTime="2099-01-01T00:00:00Z")
            elif req.url.startswith("https://www.googleapis.com/calendar/v3/calendars/owner%40example.org/events?"):
                self.assertEqual(req.method, "GET")
                self.assertEqual(req.headers["Authorization"], "Bearer fixture-calendar")
                self.reads.append(parse_qs(req.url.partition("?")[2]))
                if self.during:
                    self.during()
                payload = self.page
            else:
                raise AssertionError("Unexpected transport")
            r._content = json.dumps(payload).encode()
            return r

        self.enterContext(patch.object(requests.Session, "send", send))
        bridge.attach(self.worker, self.request)

    def request(self, action):
        self.actions.append(action)
        self.wire = wire = json.dumps(bridge.handle(self.api, action, self.token))
        for absent in (self.token, "fixture-calendar", "fixture-exchange", "private-source",
                       "@example.org", "private description", "iam.gserviceaccount.com"):
            self.assertNotIn(absent, self.wire)
        if self.after:
            self.after()
        return json.loads(wire)

    def select(self, action="auto"):
        view = host.status(self.api)
        data = dict(action=action, revision=view["revision"])
        if action == "auto":
            option, = view["options"]
            data.update(slot="operator", proof=option["proof"])
        host.change(self.api, data, authorize=lambda:True)

    def watch(self):
        self.select()
        binding, _ = host.current(self.worker)
        def valid():
            grant = host.current(self.worker)
            if not grant or grant[0] != binding:
                raise PermissionError()
        self.watch_calendar = self.worker.calendar_reader.bridge_calendar(binding, valid)
        return self.watch_calendar

    def poll(self):
        return cloud_meet._poll(self.worker, self.watch_calendar, None, int(time.time()), {})

    def accept_poll(self):
        # Calendar verification presents an offer; this fixture chooses the
        # exact actor's visit before testing connector admission/withdrawal.
        self.assertFalse(self.poll())
        with store.database(self.path,write=True) as db:
            now=int(time.time())
            current=org_attendance.view(db,self.actor,now)
            self.assertIsNotNone(current)
            self.assertTrue(org_attendance.request(db,self.actor,now,current["reference"],"join")["accepted"])
        return self.poll()

    def current_visits(self):
        with store.database(self.path) as db:
            return list(db.execute("""SELECT ticket,binding,expires FROM org_attendance
                WHERE actor=%s AND checked>0 AND expires>%s ORDER BY ticket""",
                (self.actor,int(time.time()))))

    def tick(self):
        self.worker.calendar_reader.tick(self.worker)
        with store.database(self.path) as db:
            return self.worker.swarm.org_calendar(db, self.actor, int(time.time()))

    def test_display_separate_subjects_claim_and_cancellation(self):
        first = self.tick()
        self.assertEqual(first["invitations"][0]["title"], self.event["summary"])
        self.assertEqual(json.loads(self.wire), {"binding": self.api.calendar_reader.binding})
        self.assertEqual(self.tick(), first)
        self.assertEqual(self.subjects, ["request-one"])
        self.assertEqual(self.reads[0]["showDeleted"], ["true"])
        self.token = "request-two"
        with self.f.pool.connection() as pg:
            pg.execute("UPDATE studio_invitation_check SET started=started-interval '30 seconds'")
        self.page["items"] = [dict(id=self.event["id"], status="cancelled")]
        self.assertEqual(self.tick()["recent_changes"][0]["change"], "cancelled")
        self.assertEqual(self.subjects, ["request-one", "request-two"])
        self.assertEqual(self.actions, ["invitations"]*3)
        self.assertIsNone(self.api.calendar_reader.session)
        self.assertIsNone(self.worker.calendar_reader.session)
        with self.f.pool.connection() as pg:
            saved, = pg.execute("SELECT matches::text FROM studio_invitation_check").fetchone()
        for absent in ("request-", "fixture-", "https://", "@example.org"):
            self.assertNotIn(absent, saved)

    def test_approved_meet_round_trip_and_cancel(self):
        self.watch()
        actual = self.accept_poll()
        with store.database(self.path) as db:
            contacts=cloud_calendar.contacts(db,config=self.api.config)
        expected = cloud_calendar.invitations([self.event],self.f.config.owner,contacts,self.f.now)
        self.assertEqual(actual, expected)
        self.assertEqual(actual[self.actor].organizer, "Morgan Lane")
        self.assertEqual(set(json.loads(self.wire)), {"binding","calendar","checked","visits"})
        self.assertEqual(self.reads[0]["maxResults"], ["101"])
        first, = self.current_visits()
        self.assertEqual(first["ticket"],actual[self.actor].ticket)
        self.assertEqual(first["binding"],actual[self.actor].binding)
        self.poll()
        self.assertEqual(self.current_visits(), [first])
        self.page["items"] = [dict(self.event, status="cancelled")]
        self.assertEqual(self.poll(), {})
        self.assertEqual(self.current_visits(), [])
        self.assertEqual(self.actions, ["meet"]*4)
        self.assertIsNone(self.api.calendar_reader.session)

    def test_existing_call_and_verified_host_follow_the_owner_across_the_calendar_bridge(self):
        from studio import cloud_voice
        self.watch()
        now = int(time.time())
        self.event.update(start=dict(dateTime=datetime.fromtimestamp(now-1900, timezone.utc).isoformat()),
                          end=dict(dateTime=datetime.fromtimestamp(now+40, timezone.utc).isoformat()))
        original = self.accept_poll()[self.actor]
        ticket = original.ticket
        with patch.object(self.worker.vault,"metadata",return_value=dict(configured=True,revision=1)):
            cloud_voice.reserve(self.worker, original.actor, ticket, room=original.room,
                                invitation=original, expiry=original.start+cloud_voice.LENGTH)
            cloud_voice.mark_live(self.worker, ticket, "ls_one")
        for delta in (0, 20, 40, 60, 80):
            stamp = now+delta
            with patch.object(time,"time",return_value=stamp):
                with store.database(self.path,write=True) as db:
                    if delta:
                        org_attendance.observe_host(db,ticket,stamp-10)
                    org_attendance.observe_host(db,ticket,stamp)
                current=cloud_meet._poll(self.worker,self.watch_calendar,None,stamp,{ticket:original})[self.actor]
                self.assertEqual(current.ticket,ticket)
                self.assertEqual(current.scheduled,original.end)
                self.assertEqual(current.end,stamp+org_attendance.FRESH)
                self.assertNotIn(ticket,self.wire)
                self.assertNotIn("participant_user_uuid",self.wire)
                with store.database(self.path) as db:
                    self.assertTrue(org_attendance.allowed(db,ticket,stamp))
        with patch.object(time,"time",return_value=now+81):
            self.page["items"]=[dict(self.event,status="cancelled")]
            self.assertFalse(cloud_meet._poll(self.worker,self.watch_calendar,None,now+81,{ticket:original}))
            with store.database(self.path) as db:
                self.assertFalse(org_attendance.allowed(db,ticket,now+81))
                self.assertEqual(db.execute("SELECT count(*) FROM org_calls").fetchone()[0],1)

    def test_no_host_unknown_action_or_bad_subject(self):
        for action, token in (("meet",self.token), ("POST",self.token), ("invitations",None),
                              ("invitations",""), ("invitations","bad\nsubject")):
            with self.assertRaises((ValueError,PermissionError)):
                bridge.handle(self.api, action, token)
        self.assertEqual(self.subjects, [])
        self.assertEqual(self.reads, [])

    def test_server_rechecks_approval_after_calendar(self):
        self.watch()
        def replace_host():
            self.select("disable")
            self.select()
        self.during = replace_host
        with self.assertRaises(PermissionError):
            bridge.handle(self.api, "meet", self.token)
        self.assertEqual(len(self.reads), 1)
        with self.assertRaises(PermissionError):
            self.poll()
        self.assertEqual(len(self.reads), 1)

    def test_client_rechecks_approval_after_calendar(self):
        self.watch()
        self.poll()
        self.assertTrue(self.current_visits())
        self.after = lambda:self.select("disable")
        with self.assertRaises(PermissionError):
            self.poll()
        self.assertEqual(self.current_visits(), [])

    def test_guest_proof_rebound_before_delivery(self):
        self.watch()
        def replace_mailbox():
            with store.database(self.path, write=True) as db:
                from tests.meet_fixtures import verified_guest
                verified_guest(db,self.api,self.actor,"changed@example.org")
        self.after = replace_mailbox
        self.assertEqual(self.poll(), {})
        self.assertEqual(self.current_visits(), [])

    def test_wrong_release_binding_and_old_snapshot(self):
        calendar = self.watch()
        page = self.request("meet")
        for change in (dict(binding="wrong"), dict(calendar="wrong"), dict(checked=self.f.now-org_attendance.FRESH)):
            self.worker.calendar_reader.request = Mock(return_value={**page, **change})
            with self.assertRaises(PermissionError):
                calendar.poll(int(time.time()))

    def test_denied_read_and_interrupted_bridge_do_not_use_local_google(self):
        self.watch()
        self.page["accessRole"] = "writer"
        with self.assertRaises(RuntimeError):
            self.poll()
        self.assertEqual(self.tick()["state"], "unavailable")
        self.worker.calendar_reader.request = Mock(side_effect=TimeoutError)
        with patch.object(display, "_session", side_effect=AssertionError) as local:
            with self.assertRaises(TimeoutError):
                self.tick()
            with self.assertRaises(TimeoutError):
                self.poll()
            local.assert_not_called()

    def test_replaced_reader_cannot_publish_or_return_result(self):
        source = self.api.calendar_reader
        new = display.Reader(self.api, source.reader, source.provider+"-two")
        self.during = lambda:setattr(self.api, "calendar_reader", new)
        with self.assertRaises(PermissionError):
            self.tick()
        with self.f.pool.connection() as pg:
            self.assertEqual(pg.execute("SELECT state,seen FROM studio_invitation_check").fetchall(),
                             [("waiting",None)])
        self.api.calendar_reader = source
        self.watch()
        with self.assertRaises(PermissionError):
            bridge.handle(self.api, "meet", self.token)
        self.assertEqual(len(self.reads), 2)

    def test_organizer_email_and_unverified_or_ambiguous_occurrences_withheld(self):
        self.watch()
        self.event["organizer"]["displayName"] = self.f.config.owner
        item = self.accept_poll()[self.actor]
        self.assertEqual(item.organizer, "")
        self.page["items"].append(dict(id=self.event["id"], status="cancelled"))
        self.assertEqual(self.poll(), {})
        self.assertEqual(self.current_visits(), [])
        self.page["items"] = [dict(self.event, attendeesOmitted=True)]
        self.assertEqual(self.poll(), {})
        self.assertEqual(self.current_visits(), [])

    def test_stopped_link_never_leaves_a_local_session(self):
        self.select()
        binding, _ = host.current(self.worker)
        stop, observed = threading.Event(), Mock()
        self.page["items"] = []
        async def linked():
            lease = asyncio.Event()
            proc = Mock(wait_closed=lease.wait)
            def current():
                return host.current(self.worker)
            def observe(*args, **kwargs):
                observed(*args, **kwargs)
                stop.set()
            with patch.object(cloud_meet_link, "_RECHECK", .03):
                with self.assertRaisesRegex(cloud_meet_link._Unavailable, "stopped"):
                    await asyncio.wait_for(cloud_meet_link._linked(
                        self.worker, stop, current, observe, binding, proc, None, None, 1), 5)
        asyncio.run(linked())
        observed.assert_called_once()
        self.assertEqual(observed.call_args.args, (binding,"connected"))
        self.assertTrue(observed.call_args.kwargs["released"].is_set())
        self.assertEqual(self.actions, ["meet"])
        self.assertIsNone(self.worker.calendar_reader.session)

    def test_future_invite_is_display_only_until_guest_proof_changes(self):
        self.watch()
        self.event["start"] = dict(dateTime=datetime.fromtimestamp(self.f.now+300, timezone.utc).isoformat())
        self.assertEqual(self.poll(), {})
        self.assertEqual(self.current_visits(), [])
        self.assertNotIn("meet.google.com", self.wire)
        self.assertEqual(self.tick()["invitations"][0]["title"],self.event["summary"])
        with store.database(self.path,write=True) as db:
            from tests.meet_fixtures import verified_guest
            verified_guest(db,self.api,self.actor,"replacement@example.org")
        with store.database(self.path) as db:
            self.assertEqual(self.worker.swarm.org_calendar(db,self.actor,int(time.time())),{"state":"unavailable"})
        self.assertEqual(self.poll(), {})
        self.assertEqual(self.current_visits(), [])

    def test_older_success_cannot_revive_overlapping_cancellation(self):
        self.watch()
        self.assertTrue(self.accept_poll())
        def newer_poll():
            self.after = None
            self.page["items"] = []
            self.assertEqual(self.poll(), {})
        self.after = newer_poll
        self.assertEqual(self.poll(), {})
        self.assertEqual(self.current_visits(), [])
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT checked FROM org_attendance").fetchone()[0], 0)
