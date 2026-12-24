"""A private-call grant cannot stand in for Meet approval between Calendar polls."""
import json
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_meet, cloud_voice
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
        self.assertIn(visit.actor, cloud_meet._poll(self.service, calendar, None, f.team.now, {}))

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
            self.assertIn(voice.ACTOR, poll())
            self.assertFalse(poll())
            self.assertIn(voice.ACTOR, exported[-1]["visits"])
            self.assertFalse(poll())
            self.assertFalse(exported[-1]["visits"])
            f.voice.consent(True)
            # Reapproval restores the offer, never an instruction to rejoin.
            self.assertFalse(poll())
            self.assertIn(voice.ACTOR, exported[-1]["visits"])
            visit, = f.page()["items"]
            self.assertEqual(visit["state"], "staying out")
            f.call("attend", member=voice.ACTOR, reference=visit["reference"], intent="join")
            self.assertIn(voice.ACTOR, poll())
            self.assertEqual(session.get.call_count, 5)
        self.assertNotIn("@example.invalid", str(exported))
        with f.team.db() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM org_calls").fetchone())

    def test_owner_reads_and_writes_agree_after_downgrade(self):
        f = self.app
        self.assertTrue(f.voice.messages()["meet_voice"])
        self.assertIn("join", f.voice.messages()["meet"]["actions"])
        f.voice.consent(True, worker=True)
        dm = f.voice.messages()
        self.assertTrue(dm["voice"])
        self.assertFalse(dm["meet_voice"])
        visit, = f.page()["items"]
        self.assertEqual(visit["reference"], dm["meet"]["reference"])
        self.assertEqual(visit["actions"], [])
        self.assertEqual(dm["meet"]["actions"], [])
        args = dict(member=visit["member"], reference=visit["reference"], intent="join")
        with self.assertRaises(ValueError):
            cloud_voice.route(self.service, dict(action="meet", **args))
        with self.assertRaises(ValueError):
            f.call("attend", **args)
        self.assertEqual(dm["meet"], f.voice.messages()["meet"])

    def test_loss_of_voice_preserves_exact_leave_and_filters_the_response(self):
        f = self.app
        with patch.dict(os.environ, STUDIO_SHARED_VOICE="0"):
            visit = f.voice.messages()["meet"]
            self.assertEqual(visit["actions"], ["leave"])
            self.assertEqual(visit["actions"], f.page()["items"][0]["actions"])
            result = cloud_voice.route(self.service, dict(action="meet", member=voice.ACTOR,
                                       reference=visit["reference"], intent="leave"))["meet"]
            self.assertEqual(result["state"], "staying out")
            self.assertEqual(result["actions"], [])
        self.assertEqual(f.voice.messages()["meet"]["actions"], ["join"])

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
        visit = self.private()
        change = voice.tool("meet_attendance", action="join", reference=visit["reference"])
        for _ in range(2):
            result = self.ask(change)
            self.assertFalse(result.get("leaving"))
            self.assertFalse(json.loads(result["events"][0]["item"]["output"])["accepted"])
        self.assertEqual(visit["actions"], [])
        self.assertEqual(visit, self.app.voice.messages()["meet"])
        with self.app.team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_calls WHERE channel='Meet'").fetchone())

    def test_approved_private_call_can_still_transfer(self):
        self.app.voice.consent(True, worker=True,meet=True)
        visit = self.private()
        self.assertIn("join", visit["actions"])
        change = voice.tool("meet_attendance", action="join", reference=visit["reference"])
        self.assertTrue(self.ask(change)["leaving"])
