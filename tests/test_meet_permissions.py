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
        calendar = SimpleNamespace(poll=lambda now: {visit.actor: visit})
        self.assertIn(visit.actor, cloud_meet._poll(self.service, calendar, None, f.team.now, {}))

    def test_owner_reads_and_writes_agree_after_downgrade(self):
        f = self.app
        self.assertIn("join", f.voice.messages()["meet"]["actions"])
        f.voice.consent(True, worker=True)
        dm = f.voice.messages()
        self.assertTrue(dm["voice"])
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
        visit = self.private()
        self.assertIn("join", visit["actions"])
        change = voice.tool("meet_attendance", action="join", reference=visit["reference"])
        self.assertTrue(self.ask(change)["leaving"])
