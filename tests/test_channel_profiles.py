"""Channel-specific learning at the same writer and reviewer boundary as live drafts."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import channel_profiles as profiles, outreach
from tests import test_outreach as fixtures, test_owner_workflow


class ProfileHTTP(TestCase):
    setUp = test_owner_workflow.OwnerWorkflowTests.setUp
    api = test_owner_workflow.OwnerWorkflowTests.api

    def test_update_conflict_lost_reply_and_normalized_noop(self):
        url = "/api/profiles"
        _, state = self.api(url)
        self.assertEqual(list(outreach.CHANNELS), [item["channel"] for item in state["profiles"]])
        item = state["profiles"][0]
        self.assertIn(outreach.ATTRIBUTION, item["bio"])
        payload = {k: item[k] for k in ("channel", "name", "audience", "voice", "learn", "version")}
        self.assertEqual(self.api(url, payload)[1]["profile"]["version"], 0)
        payload["voice"] = "Ask the reader which of two possible results they expect.  "
        code, receipt = self.api(url, payload)
        self.assertEqual(code, 200)
        self.assertEqual(receipt["profile"]["voice"], payload["voice"].strip())
        self.assertEqual(self.api(url, payload)[1], receipt)
        self.assertEqual(self.api(url, {**payload, "version": 1})[1], receipt)
        self.assertEqual(self.api(url, {**payload, "voice": "A competing edit."})[0], 409)
        for invalid in ({"version": True}, {"version": -1}, {"name": "Official spokesperson"},
                        {"name": "Try @name"}, {"audience": "https://example.net"},
                        {"voice": "Read from /Users/alice/folder."}, {"learn": "false"},
                        {"name": "Multi\nline"}, {"channel": "unknown"}, {"account": "handle"}):
            self.assertEqual(self.api(url, {**payload, **invalid})[0], 400)
        self.assertEqual(self.api(url)[1]["profiles"][0], receipt["profile"])


class VoiceHistory(TestCase):
    def setUp(self):
        self.fixture = fixtures.OutreachTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.swarm = self.fixture.swarm
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline only")))

    def current(self, channel="x"):
        return next(p for p in profiles.state(self.swarm)["profiles"] if p["channel"] == channel)

    def change(self, **changes):
        original = self.current()
        payload = {k: original[k] for k in ("channel", "name", "audience", "voice", "learn", "version")}
        return profiles.save(self.swarm, {**payload, **changes})["profile"]

    def settle(self, *channels, desk_id="", desk_style=""):
        run = self.fixture.seed()
        if desk_id:
            with self.swarm._connection(write=True) as db:
                db.execute("UPDATE runs SET persona=? WHERE id=?",
                           (json.dumps({"id": desk_id, "voice": desk_style, "note": "Excluded notebook"}), run))
        self.swarm._request.reset_mock()
        key = self.fixture.submit(*channels, run=run)
        self.fixture.settle()
        return key

    def writer(self, channel="x"):
        return next(c.args[2]["writing_style"] for c in self.swarm._request.call_args_list
                    if c.args[0] == "outreach_draft" and c.args[2]["channel"] == channel)

    def approve(self, key):
        self.fixture.update(key, "approve", revision=1, channel="x")

    def test_only_current_approved_channel_informs_same_desk(self):
        self.change(name="Test bench", voice="Compare two concrete numbers before stating the rule.")
        key = self.settle("x", "reddit", desk_id="desk-1", desk_style="Ask the reader to make a prediction.")
        self.assertIn("prediction", self.writer()["desk_style"])
        self.assertNotEqual(self.writer()["name"], self.writer("reddit")["name"])
        self.assertFalse(self.writer()["lessons"])
        self.assertNotIn("Excluded", str(self.swarm._request.call_args_list))
        for call in self.swarm._request.call_args_list:
            if call.args[0] == "outreach_check":
                self.assertNotIn("writing_style", call.args[2])
                self.assertNotIn("prediction", str(call.args))
        self.approve(key)
        self.assertEqual(self.current()["approved"], 1)
        self.assertEqual(self.current("reddit")["approved"], 0)
        self.settle("x", desk_id="desk-2")
        self.assertFalse(self.writer()["lessons"])
        self.settle("x", desk_id="desk-1")
        self.assertEqual(self.writer()["lessons"], self.current()["lessons"])
        self.assertNotIn(fixtures.BODY, str(self.writer()))
        self.fixture.update(key, "edit", channel="x", revision=1, **fixtures.draft("x"))
        self.assertFalse(self.current()["lessons"])

    def test_opt_out_before_and_after_queue_is_respected(self):
        key = self.settle("x")
        self.change(learn=False)
        self.approve(key)
        key = self.settle("x")
        self.change(learn=True)
        self.approve(key)
        self.assertEqual(self.current()["approved"], 0)
        self.approve(self.settle("x"))
        self.assertEqual(self.change(voice="Use one clear example.")["approved"], 1)
        self.assertEqual(self.change(name="New editorial desk")["approved"], 0)

    def test_recent_holds_do_not_hide_prior_eligible_style(self):
        self.approve(self.settle("x"))
        held = {self.settle("x") for _ in range(profiles.HISTORY)}
        for key in held:
            self.approve(key)
        self.assertEqual(self.current()["approved"], profiles.HISTORY)
        with patch.object(outreach, "_fresh", side_effect=lambda db, path, c: c["id"] not in held):
            self.assertEqual(self.current()["approved"], 1)

    def test_settings_frozen_on_submit_and_available_without_an_external_account(self):
        before = self.current()
        key = self.fixture.submit("x")
        self.change(voice="Compare the example with another network.")
        self.assertEqual(self.fixture.submit("x"), key)
        self.fixture.settle()
        self.assertEqual(self.writer()["voice"], before["voice"])
        self.assertEqual(self.writer()["name"], before["name"])
        self.assertEqual(self.swarm._request.call_count, 2)
