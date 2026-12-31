"""A private-call grant cannot stand in for Meet approval between Calendar polls."""
import json
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_meet, cloud_voice, org_attendance, org_voice_access, org_store as store
from tests import test_app_meet_pages as pages, test_independent_voice as voice


class MeetPermissions(TestCase):
    def setUp(self):
        self.app = f = pages.Pages()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.service = f.team.service
        f.voice.consent(True)
        visit = f.voice.account()
        calendar = SimpleNamespace(poll=lambda now, *, replies: {visit.actor: visit})
        self.assertFalse(cloud_meet._poll(self.service,calendar,None,f.team.now,{}))

    def test_worker_and_api_both_require_the_current_approval(self):
        from unittest.mock import MagicMock
        from studio import cloud_calendar_bridge as bridge, cloud_invitation_reader as reader
        from tests import test_invitation_reader as source

        f = self.app
        self.service.config.owner = source.OWNER
        self.service.calendar_reader = reader.Reader(self.service, source.SERVICE, source.PROVIDER)
        session = MagicMock()
        event = source.event(f.team.now-10, f.team.now+600, hangoutLink="https://meet.google.com/abc-defg-hij",
                             attendees=[dict(email=voice.ACTOR+"@example.invalid", responseStatus="accepted")])
        session.get.return_value = source.page(items=[event])
        exported = []

        def request(action):
            page = bridge.handle(self.service, action, "synthetic-subject")
            exported.append(page)
            if len(exported) == 2:
                f.voice.consent(False)
            return page

        bridge.attach(self.service, request)
        calendar = self.service.calendar_reader.bridge_calendar("host", lambda: None)
        with patch.object(bridge, "_host", return_value="host"), patch.object(reader, "_session") as connect:
            connect.return_value.__enter__.return_value = session
            def poll():
                return cloud_meet._poll(self.service, calendar, None, f.team.now, {})
            self.assertFalse(poll())
            with f.team.db() as db:
                offered=org_attendance.view(db,voice.ACTOR,f.team.now)
                self.assertTrue(org_attendance.request(db,voice.ACTOR,f.team.now,offered["reference"],"join")["accepted"])
            self.assertFalse(poll())
            self.assertIn(voice.ACTOR, exported[-1]["visits"])
            self.assertFalse(poll())
            self.assertFalse(exported[-1]["visits"])
            f.voice.consent(True)
            # Reapproval restores the offer, never an instruction to rejoin.
            self.assertFalse(poll())
            self.assertIn(voice.ACTOR, exported[-1]["visits"])
            visit, = f.page()["items"]
            self.assertEqual(visit["state"], "offered")
            with f.team.db() as db:
                self.assertTrue(org_attendance.request(db,voice.ACTOR,f.team.now,visit["reference"],"join")["accepted"])
            self.assertIn(voice.ACTOR, poll())
            self.assertEqual(session.get.call_count, 5)
        self.assertNotIn("@example.invalid", str(exported))
        with f.team.db() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM org_calls").fetchone())

    def test_owner_status_is_read_only_and_downgrade_removes_own_join(self):
        f=self.app
        self.assertTrue(f.voice.messages()["meet_voice"])
        self.assertNotIn("actions",f.voice.messages()["meet"])
        with f.team.db() as db:
            self.assertIn("join",org_voice_access.meet_view(db,voice.ACTOR,f.team.now,self.service.config.deployment,own=True)["actions"])
        f.voice.consent(True,worker=True)
        dm=f.voice.messages()
        self.assertTrue(dm["voice"])
        self.assertFalse(dm["meet_voice"])
        visit,=f.page()["items"]
        self.assertEqual(visit["reference"],dm["meet"]["reference"])
        self.assertNotIn("actions",visit)
        self.assertNotIn("actions",dm["meet"])
        self.assertNotIn("attend",f.tools)
        with self.assertRaises(ValueError):
            cloud_voice.route(self.service,dict(action="meet",member=voice.ACTOR,reference=visit["reference"],intent="join"))
        with f.team.db() as db:
            self.assertNotIn("join",org_voice_access.meet_view(db,voice.ACTOR,f.team.now,self.service.config.deployment,own=True)["actions"])
        self.assertEqual(dm["meet"],f.voice.messages()["meet"])

    def test_loss_of_voice_never_exposes_owner_actions_or_own_join(self):
        f=self.app
        with patch.dict(os.environ,STUDIO_SHARED_VOICE="0"):
            visit=f.voice.messages()["meet"]
            self.assertNotIn("actions",visit)
            self.assertNotIn("actions",f.page()["items"][0])
            with f.team.db() as db:
                self.assertNotIn("join",org_voice_access.meet_view(db,voice.ACTOR,f.team.now,self.service.config.deployment,own=True)["actions"])
        self.assertNotIn("actions",f.voice.messages()["meet"])
        with f.team.db() as db:
            self.assertIn("join",org_voice_access.meet_view(db,voice.ACTOR,f.team.now,self.service.config.deployment,own=True)["actions"])

    def private(self):
        cloud_voice.reserve(self.service, voice.ACTOR, voice.PRIVATE)
        cloud_voice.preflight(self.service, voice.PRIVATE, admitted=True)
        cloud_voice.mark_live(self.service, voice.PRIVATE, "synthetic")
        status = self.ask(voice.tool("studio_status", refresh_servers=False))
        return json.loads(status["events"][0]["item"]["output"])["meet"]

    def ask(self, tool):
        return cloud_voice.process(self.service, voice.PRIVATE, {"tools": [tool]})

    def test_private_only_voice_cannot_clear_stay_out_or_trigger_a_handoff(self):
        self.app.voice.consent(True, worker=True)
        offer = self.private()
        self.assertEqual(offer["state"], "offered")
        self.assertEqual(offer["actions"], ["leave"])
        # The agent chooses to stay out. A change in voice consent alone
        # does not decline an unanswered offer on the agent's behalf.
        decline = voice.tool("meet_attendance", action="leave", reference=offer["reference"])
        result = self.ask(dict(decline, call_id="decline_offer"))
        self.assertTrue(json.loads(result["events"][0]["item"]["output"])["accepted"])
        self.assertFalse(result.get("leaving"))
        status = self.ask(dict(voice.tool("studio_status", refresh_servers=False), call_id="after_decline"))
        visit = json.loads(status["events"][0]["item"]["output"])["meet"]
        self.assertEqual(visit["state"], "staying out")
        change = voice.tool("meet_attendance", action="join", reference=visit["reference"])
        for _ in range(2):
            result = self.ask(change)
            self.assertFalse(result.get("leaving"))
            self.assertFalse(json.loads(result["events"][0]["item"]["output"])["accepted"])
        self.assertEqual(visit["actions"], [])
        self.assertEqual({k:v for k,v in visit.items() if k!="actions"},self.app.voice.messages()["meet"])
        with self.app.team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_calls WHERE channel='Meet'").fetchone())

    def test_approved_private_call_can_still_transfer(self):
        self.app.voice.consent(True, worker=True,meet=True)
        visit = self.private()
        self.assertIn("join", visit["actions"])
        change = voice.tool("meet_attendance", action="join", reference=visit["reference"])
        self.assertTrue(self.ask(change)["leaving"])
