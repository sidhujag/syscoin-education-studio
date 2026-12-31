"""Real placed clients and owner routes. No remote calendars, media, or calls."""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from studio import agent_apps, agent_arrival, agent_history, app_meet, cloud_meet, cloud_voice
from studio import org_app_results, org_apps, org_attendance, org_store as store
from studio.agent import Agent
from tests import test_calendar_tags as tags, test_independent_voice as voice, test_operator_voice as operator
from tests.test_agent_app_turn import guided


def connect(team, send, agent=None):
    team.service.apps = org_apps.Hub(owner="owner@example.org", native=(app_meet.APP,))
    return agent_apps.Client(Agent((agent or team.agent).path), send)


def admit(service, i):
    from tests.meet_fixtures import choose_join
    choose_join(service, i)
    cloud_voice.reserve(service, i.actor, i.ticket, room=i.room, expiry=i.end, invitation=i)
    cloud_meet._name(service, i)
    cloud_meet._bot(service, i.ticket, "bot_synthetic")
    cloud_voice.preflight(service, i.ticket, address=i.address, admitted=True)
    cloud_voice.mark_live(service, i.ticket, "synthetic_live")


class Workspace(TestCase):
    def listed(self):
        return {tool["name"]: tool for tool in self.client.tools(self.app)["items"]}

    def call(self, name, **arguments):
        return self.client.call(self.app, self.listed()[name], arguments, request_id=uuid4().hex)["data"]


class Invitations(Workspace):
    def setUp(self):
        self.f = f = tags.CalendarTags()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.tag = f.ready()
        self.t = t = f.team
        t.service.calendar_reader = f.reader
        t.user.expires_at = t.now + 7200
        self.client = connect(t, t.send)
        self.app, = self.client.catalog()["items"]

    def owner(self, **data):
        r = self.t.http.post("/api/studio?op=apps", json=data,
            headers={"X-Studio-Request": "1", "Origin": self.t.service.config.origin})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_guided_answer_rechecks_current_invitations_without_contacting_calendar(self):
        f, t = self.f, self.t
        event = tags.event(self.tag)
        first = f.publish([event])
        t.api(dict(action="access", enabled=True, goal="Check invitations", preview=t.api()["access"]["preview"]))
        client, read = guided(t, "studio.meet", "What meetings are coming up?")
        invitations = read("my_invitations")
        f.reader.session.get.reset_mock()
        client.check_answer([invitations])
        f.reader.session.get.assert_not_called()
        t.now += 21
        f.publish([dict(event, status="cancelled")], first)
        f.reader.session.get.reset_mock()
        with self.assertRaises(ValueError):
            client.check_answer([invitations])
        f.reader.session.get.assert_not_called()

    def test_follow_counts_and_changed_time_outside_six_displayed_invitations(self):
        f, t = self.f, self.t
        app = dict(app=self.app["id"], revision=self.app["revision"])
        tool = next(v for v in self.owner(action="tools", **app)["items"] if v["name"] == "invitations")
        events = [tags.event(self.tag, ident=f"0abcde{i}", start=t.now + 3600 * (i + 1)) for i in range(7)]
        snapshot = f.publish(events[:6])
        self.owner(action="preferences", **app, subscribed=True)
        self.client.preferences(self.app, subscribed=True)
        first = self.call("my_invitations")["calendar"]["invitations"]
        self.assertEqual(len(first), 6)
        previous = None
        for last in (events[6], tags.event(self.tag, ident="0abcde6", start=t.now + 8 * 3600)):
            t.now += 22
            snapshot = f.publish(events[:6] + [last], snapshot)
            f.reader.session.get.reset_mock()
            o = self.owner(action="call", **app, tool="invitations", version=tool["version"],
                           arguments=dict(member=tags.ACTOR), request_id=uuid4().hex)["item"]
            w = self.client.call(self.app, self.listed()["my_invitations"], {}, request_id=uuid4().hex)
            self.assertEqual(w["data"], o["data"])
            self.assertEqual(o["data"]["calendar"]["invitations"], first)
            self.assertEqual(o["data"]["calendar"]["total"], 7)
            self.assertTrue(o["data"]["calendar"]["truncated"])
            self.assertNotIn("remaining", o["data"]["calendar"])
            if previous is not None:
                self.assertEqual(o["data"], previous)
            previous = o["data"]
            for item in (o, w):
                self.assertIn("7 invitations", item["summary"])
                self.assertIn("6", item["summary"])
            update, = self.owner(action="changes")["items"]
            private, = self.client.changes()
            self.owner(action="acknowledge", **app, stamp=update["stamp"])
            self.client.acknowledge(private)
            f.reader.session.get.assert_not_called()
            t.now += 22
            snapshot = f.publish(events[:6] + [last], snapshot)
            self.assertEqual(self.owner(action="changes")["items"], [])
            self.assertEqual(self.client.changes(), [])
        f.api.assert_not_called()
        t.smtp.assert_not_called()

    def test_same_authorized_calendar_and_cancellation_through_both_http_paths(self):
        f, t = self.f, self.t
        event = tags.event(self.tag)
        first = f.publish([event])
        self.client.preferences(self.app, subscribed=True)
        self.assertEqual(self.client.changes(), [])
        f.reader.session.get.reset_mock()
        app = dict(app=self.app["id"], revision=self.app["revision"])
        tools = {r["name"]: r for r in self.owner(action="tools", **app)["items"]}
        reply = self.owner(action="call", **app, tool="invitations", version=tools["invitations"]["version"],
                           arguments=dict(member=tags.ACTOR), request_id=uuid4().hex)["item"]
        self.assertEqual(self.call("my_invitations"), reply["data"])
        self.assertEqual(reply["data"]["calendar"], f.messages()["calendar"])
        self.assertEqual(len(reply["data"]["calendar"]["invitations"]), 1)
        for private in (self.tag, event["hangoutLink"], event["summary"], event["id"]):
            self.assertNotIn(private, str(reply))
        f.reader.session.get.assert_not_called()
        self.assertEqual(set(self.listed()), {"voice_status", "my_invitations", "my_visit", "attend"})
        t.now += 21
        f.publish([dict(event, status="cancelled")], first)
        update, = self.client.changes()
        current = self.call("my_invitations")["calendar"]
        self.assertEqual(current["recent_changes"][0]["change"], "cancelled")
        self.assertEqual(current["invitations"], [])
        self.client.acknowledge(update)
        self.assertEqual(self.client.changes(), [])
        f.api.assert_not_called()
        t.service.swarm.org_api_request.assert_not_called()
        t.smtp.assert_not_called()

    def receipt_clock(self, snapshot):
        # Native Calendar claims use the actual database clock. Keep this
        # synthetic driver's observation clock aligned with a real receipt.
        with self.t.service.pool.connection() as pg:
            seen, saved = pg.execute("""SELECT floor(extract(epoch FROM seen))::bigint,matches
                FROM studio_invitation_check WHERE binding=%s""", (self.f.reader.binding,)).fetchone()
        self.assertEqual(saved,snapshot)
        self.t.now=seen
        return seen

    def age_notice_history(self, snapshot, *, remaining):
        # Simulate elapsed time only in the existing synthetic notice history.
        # Keep the checked receipt's health, seen, claim, events and state
        # intact: actual reader and 90-second freshness still decide each read.
        from copy import deepcopy
        from psycopg.types.json import Jsonb
        from studio import cloud_calendar, cloud_invitation_reader
        aged=deepcopy(snapshot)
        cutoff,=aged["_changes_limited"].values()
        with self.t.service.pool.connection() as pg:
            now,seen,state,saved=pg.execute("""SELECT floor(extract(epoch FROM clock_timestamp()))::bigint,
                seen,state,matches FROM studio_invitation_check WHERE binding=%s""",(self.f.reader.binding,)).fetchone()
            self.assertEqual(saved,snapshot)
            elapsed=cutoff-(now+remaining)
            self.assertGreaterEqual(elapsed,0)
            for notices in aged.get("_changes",{}).values():
                for notice in notices.values():
                    observed=cloud_calendar._time(notice["observed"])
                    notice["observed"]=cloud_invitation_reader._stamp(observed-elapsed)
            aged["_changes_limited"]={key:end-elapsed for key,end in aged["_changes_limited"].items()}
            current=pg.execute("""UPDATE studio_invitation_check SET matches=%s WHERE binding=%s AND matches=%s
                RETURNING seen,state""",(Jsonb(aged),self.f.reader.binding,Jsonb(snapshot))).fetchone()
            self.assertEqual(current,(seen,state))
        return aged

    def test_excess_cancellations_are_labelled_without_retaining_an_extra_title(self):
        f, t = self.f, self.t
        events = [tags.event(self.tag, ident=f"abcde0{i}", start=t.now+3600*(i+1)) for i in range(7)]
        snapshot = f.publish(events)
        self.receipt_clock(snapshot)
        cancelled = [dict(e, status="cancelled") for e in events]
        for _ in range(2):
            snapshot = f.publish(cancelled, snapshot)
            self.receipt_clock(snapshot)
            self.assertEqual(len(next(iter(snapshot["_changes"].values()))), 6)
            answer = self.client.call(self.app, self.listed()["my_invitations"], {}, request_id=uuid4().hex)
            self.assertIn("omitted", answer["summary"])
            self.assertTrue(answer["data"]["calendar"]["recent_changes_truncated"])
        snapshot = self.age_notice_history(snapshot, remaining=20)
        snapshot = f.publish(cancelled, snapshot)
        seen = self.receipt_clock(snapshot)
        expiry,=snapshot["_changes_limited"].values()
        self.assertLessEqual(seen,expiry-1)
        self.assertLess(expiry,seen+90)
        t.now = expiry-1
        self.assertEqual(len(self.call("my_invitations")["calendar"]["recent_changes"]), 6)
        t.now = expiry  # The checked snapshot still exists. No poll at the cutoff.
        cached = self.call("my_invitations")["calendar"]
        self.assertNotIn("recent_changes_truncated", cached)
        self.assertNotIn("recent_changes", cached)
        # Advance the notice history's simulated age, not the reader receipt.
        snapshot = self.age_notice_history(snapshot, remaining=0)
        snapshot = f.publish(cancelled, snapshot)
        seen = self.receipt_clock(snapshot)
        data = self.call("my_invitations")["calendar"]
        self.assertNotIn("recent_changes_truncated", data)
        self.assertNotIn("recent_changes", data)
        t.now=seen+90
        self.assertEqual(self.call("my_invitations")["calendar"],{"state":"unavailable"})

    def test_restoring_six_displayed_invitations_keeps_omission_until_original_expiry(self):
        f, t = self.f, self.t
        events = [tags.event(self.tag, ident=f"abcde0{i}", start=t.now+3600*(i+2)) for i in range(7)]
        snapshot = f.publish(events)
        self.receipt_clock(snapshot)
        cancelled = [dict(id=e["id"], status="cancelled") for e in events]
        snapshot = f.publish(cancelled, snapshot)
        self.receipt_clock(snapshot)
        for remaining in (3500, 20):
            snapshot = self.age_notice_history(snapshot, remaining=remaining)
            expiry,=snapshot["_changes_limited"].values()
            snapshot = f.publish(events[:6] + cancelled[6:], snapshot)
            seen = self.receipt_clock(snapshot)
            self.assertNotIn("_changes", snapshot)
            self.assertEqual(tuple(snapshot["_changes_limited"].values()),(expiry,))
            answer = self.client.call(self.app, self.listed()["my_invitations"], {}, request_id=uuid4().hex)
            self.assertIn("omitted", answer["summary"])
            self.assertTrue(answer["data"]["calendar"]["recent_changes_truncated"])
        self.assertLessEqual(seen,expiry-1)
        self.assertLess(expiry,seen+90)
        for now in (expiry-1,expiry):
            t.now=now
            answer = self.client.call(self.app, self.listed()["my_invitations"], {}, request_id=uuid4().hex)
            self.assertEqual("omitted" in answer["summary"], t.now < expiry)
            self.assertEqual("recent_changes_truncated" in answer["data"]["calendar"], t.now < expiry)
        snapshot = self.age_notice_history(snapshot, remaining=0)
        snapshot = f.publish(events[:6] + cancelled[6:], snapshot)
        self.receipt_clock(snapshot)
        self.assertNotIn("_changes", snapshot)
        answer = self.client.call(self.app, self.listed()["my_invitations"], {}, request_id=uuid4().hex)
        self.assertNotIn("omitted", answer["summary"])
        self.assertNotIn("recent_changes_truncated", answer["data"]["calendar"])

    def test_cancelled_occurrence_and_revoked_grant(self):
        event = tags.event(self.tag)
        self.f.publish([event])
        i = self.f.accept_watch(event)[tags.ACTOR]
        admit(self.t.service, i)
        self.assertEqual(self.call("my_visit")["meet"]["state"], "connected")
        before = self.listed()
        self.t.now += 20
        self.f.watch(dict(event, status="cancelled"), running={i.ticket: i})
        self.assertIsNone(self.call("my_visit")["meet"])
        self.f.consent(False)
        self.assertEqual(set(self.listed()), {"voice_status"})
        self.f.consent(True)
        with self.assertRaises(ValueError):
            self.client.call(self.app, before["my_invitations"], {}, request_id=uuid4().hex)
        self.assertIsNone(self.call("my_visit")["meet"])

    def test_moved_series_occurrence_has_no_grant_to_enter(self):
        f, t = self.f, self.t
        when = datetime.fromtimestamp(t.now, timezone.utc)
        occurrence = tags.event(self.tag, ident="12abcde" + when.strftime("_%Y%m%dT%H%M%SZ"),
                                recurringEventId="12abcde", iCalUID="12abcde@google.com",
                                originalStartTime={"dateTime": when.isoformat()})
        snapshot = f.publish([occurrence])
        visit = f.accept_watch(occurrence)[tags.ACTOR]
        admit(t.service, visit)
        previous = self.call("my_visit")["meet"]
        original = self.call("my_invitations")["calendar"]["invitations"]
        self.client.preferences(self.app, subscribed=True)
        t.now += 21
        moved = dict(occurrence, start=tags.event(self.tag, start=t.now + 600)["start"])
        f.publish([moved], snapshot)
        self.assertFalse(f.watch(moved, running={visit.ticket: visit}))
        self.assertTrue(self.client.changes())
        current = self.call("my_invitations")["calendar"]["invitations"]
        self.assertNotEqual(original[0]["start"], current[0]["start"])
        self.assertIsNone(self.call("my_visit")["meet"])
        with self.assertRaises(ValueError):
            self.call("attend",reference=previous["reference"],intent="leave")
        self.assertEqual(set(self.listed()), {"voice_status", "my_invitations", "my_visit", "attend"})
        f.api.assert_not_called()


class Visits(Workspace):
    def setUp(self):
        self.f = f = operator.OperatorVoice()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.t = f.team
        self.client = connect(self.t, self.t.exchange)
        self.app, = self.client.catalog()["items"]

    def live(self):
        self.f.fixture.consent(True, worker=True, meet=True)
        self.invite = self.f.fixture.account()
        admit(self.t.service, self.invite)
        return self.call("my_visit")["meet"]["reference"]

    def held(self):
        with self.t.db() as db:
            return org_attendance.view(db, voice.ACTOR, self.t.now)

    def test_current_meet_has_no_studio_speech_even_under_history_permissions(self):
        t = self.t
        self.live()
        self.client.preferences(self.app, subscribed=True)
        t.now += 3
        text = "The sample size is twenty."
        receipt=cloud_voice.process(t.service,self.invite.ticket,dict(seconds=2,lines=[voice.line(text)]),meeting=True)
        self.assertEqual(receipt["saved"],0)
        history=agent_arrival.call(t.agent,"history",agent_history.selector(),t.exchange)["result"]
        self.assertNotIn(text,str(history))
        view=self.call("my_visit")["meet"]
        self.assertNotIn("speech",view)
        self.assertEqual(set(view["actions"]),{"leave","rejoin"})
        for private in (text, self.invite.ticket, self.invite.address, "bot_synthetic", "synthetic_live"):
            self.assertNotIn(private, str([view, self.client.results(self.app)]))
        self.assertEqual(self.client.changes(), [])
        t.share(False)
        self.assertNotIn("speech",self.call("my_visit")["meet"])
        self.assertTrue(self.call("attend",reference=view["reference"],intent="leave")["accepted"])
        self.assertEqual(self.call("my_visit")["meet"]["state"],"leaving")

    def test_grant_is_required_for_each_read_and_write(self):
        t = self.t
        self.f.fixture.consent(True, worker=True)
        self.assertEqual(set(self.listed()), {"voice_status"})
        ref = self.live()
        tools = self.listed()
        with self.assertRaises(ValueError):
            self.call("my_visit", member="another")
        with self.assertRaises(ValueError):
            self.call("attend",reference=ref,intent="invalid")
        self.f.fixture.consent(False)
        self.f.fixture.consent(True, worker=True, meet=True)
        self.assertEqual(set(self.listed()),{"voice_status","my_visit","attend"})
        for name,args in (("my_visit",{}),("attend",dict(reference=ref,intent="leave"))):
            with self.assertRaises(ValueError):
                self.client.call(self.app, tools[name], args, request_id=uuid4().hex)
        self.assertEqual(self.held()["state"], "leaving")

    def test_legacy_visit_has_no_contact_proof_but_known_reference_can_leave(self):
        ref = self.live()
        with self.t.db() as db:
            db.execute("DROP TABLE org_meet_contacts")
        self.assertEqual(self.call("my_visit")["meet"]["state"],"connection unconfirmed")
        self.assertEqual(self.call("my_visit")["meet"]["actions"],["leave"])
        self.assertEqual(self.held()["reference"], ref)
        self.assertTrue(self.call("attend",reference=ref,intent="leave")["accepted"])

    def test_rebound_contact_before_next_poll(self):
        ref = self.live()
        with self.t.db() as db:
            from tests.meet_fixtures import verified_guest
            verified_guest(db,self.t.service,voice.ACTOR,"new@example.invalid")
        self.assertEqual(self.held()["reference"], ref)
        self.assertEqual(self.call("my_visit")["meet"]["state"],"connection unconfirmed")
        self.assertEqual(self.call("my_visit")["meet"]["actions"],["leave"])
        self.assertTrue(self.call("attend",reference=ref,intent="leave")["accepted"])

    def test_stale_poll_confirms_no_visit_but_allows_precise_departure(self):
        ref = self.live()
        self.t.now += org_attendance.FRESH
        self.assertIsNone(self.call("my_visit")["meet"])
        self.assertTrue(self.call("attend",reference=ref,intent="leave")["accepted"])

    def test_rollback_lost_reply_and_later_actor_return(self):
        t = self.t
        ref = self.live()
        t.now += 2
        receipt=cloud_voice.process(t.service,self.invite.ticket,dict(lines=[voice.line("Earlier visit.")]),meeting=True)
        self.assertEqual(receipt["saved"],0)
        self.assertNotIn("speech",self.call("my_visit")["meet"])
        key, tool, args = uuid4().hex, self.listed()["attend"], dict(reference=ref,intent="leave")
        with patch.object(org_app_results, "_receipt", side_effect=RuntimeError("rollback")):
            with self.assertRaisesRegex(RuntimeError, "rollback"):
                self.client.call(self.app, tool, args, request_id=key)
        self.assertEqual(self.held()["reference"], ref)
        missing = self.client.receipt(self.app, key)
        self.assertEqual((missing["state"], missing["request_id"]), ("not_recorded", key))
        self.assertNotIn("data", missing)

        def drop(packet):
            t.exchange(packet)
            raise OSError("lost")

        with self.assertRaises(OSError):
            connect(t, drop).call(self.app, tool, args, request_id=key)
        self.client = connect(t, t.exchange)
        receipt = self.client.receipt(self.app, key)
        self.assertEqual(receipt["state"], "succeeded")
        self.assertNotIn("data", receipt)
        cloud_voice.end(t.service, self.invite.ticket, departed=True)
        self.assertEqual(self.held()["state"], "staying out")
        t.now += 5
        with t.db() as db:
            prior = org_attendance.view(db, voice.ACTOR, t.now)
            self.assertTrue(org_attendance.request(db,voice.ACTOR,t.now,prior["reference"],"join")["accepted"])
            later = org_attendance.sync(db, {voice.ACTOR: self.invite}, t.now)[voice.ACTOR]
        admit(t.service, later)
        fresh = self.call("my_visit")["meet"]
        self.assertNotEqual(fresh["reference"], ref)
        self.assertNotIn("speech",fresh)
        self.assertEqual(self.client.call(self.app, tool, args, request_id=key), receipt)
        with self.assertRaises(store.Conflict):
            self.call("attend",reference=ref,intent="leave")
        self.assertEqual(self.held()["reference"], fresh["reference"])
        self.assertTrue(self.call("attend",reference=fresh["reference"],intent="leave")["accepted"])

    def test_other_approved_seat_has_no_access_to_this_call(self):
        t = self.t
        other = t.submit("Ana")
        t.call(t.decision())
        agent_arrival.call(other, "status", {}, t.exchange)
        self.f.fixture.consent(True, other, approver=t.agent)
        ref = self.live()
        peer = connect(t, t.exchange, other)
        app, = peer.catalog()["items"]
        peer_tools={tool["name"]:tool for tool in peer.tools(app)["items"]}
        self.assertEqual(set(peer_tools),{"voice_status","my_visit","attend"})
        self.assertIsNone(peer.call(app,peer_tools["my_visit"],{},request_id=uuid4().hex)["data"]["meet"])
        for key,args in (("my_visit",{}),("attend",dict(reference=ref,intent="leave"))):
            with self.assertRaises(ValueError):
                peer.call(app, self.listed()[key], args, request_id=uuid4().hex)
        self.assertEqual(self.held()["reference"], ref)

    def test_operator_relay_receives_one_departure_and_preserves_final_usage(self):
        f = self.f

        @asynccontextmanager
        async def participant(binding, *, authorize=None):
            closed = asyncio.Event()
            async with f.meeting(binding, authorize=authorize) as peer:
                class Live:
                    recv = peer.recv

                    async def send(inner, frame):
                        await peer.send(frame)
                        if frame["type"] == "session.close":
                            closed.set()

                    async def __aiter__(inner):
                        current = await asyncio.to_thread(self.call, "my_visit")
                        result = await asyncio.to_thread(self.call, "attend", reference=current["meet"]["reference"], intent="leave")
                        self.assertTrue(result["accepted"])
                        # No remote hangup until Studio sends its close frame.
                        await closed.wait()
                        async for event in peer:
                            yield event
                yield Live()

        f.operator.meeting.side_effect = participant
        asyncio.run(f.attend())
        self.assertEqual([v["type"] for v in f.sent], ["session.start", "session.close"])
        self.assertEqual(self.held()["state"], "staying out")
        result = agent_arrival.call(self.t.agent, "voice", {"ticket": f.invite.ticket}, self.t.exchange)
        self.assertEqual(result["result"], dict(state="ended", seconds=7, final=True))
