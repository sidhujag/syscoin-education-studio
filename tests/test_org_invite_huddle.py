"""Spoken team invitations use the owner transaction, never a model turn."""
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
from unittest import TestCase

from studio import organization, org_store as store
from tests import test_org_room as room


ENGINEERING = "Invite the head of Engineering"
HEADS = "Invite the heads of Marketing and Engineering"


class SpokenInvitations(TestCase):
    def setUp(self):
        self.base = room.StandupTests()
        self.addCleanup(self.base.doCleanups)
        self.base.setUp()
        self.f = self.base.f
        self.act = self.base.act

    def invite(self, body=ENGINEERING, key=0, **options):
        if key == 0:
            options.setdefault("member_id", "coordinator")
        return self.act("voice_invite", body=body, huddle_id=key, **options)

    def shared(self):
        return self.base.room()["huddle"]

    def test_private_call_to_two_guests_is_free_atomic_and_replayable_while_stopped(self):
        version = self.base.version()
        fields = dict(version=version, request_id="two-guests")
        result = self.invite(HEADS, **fields)
        self.assertIs(result["handled"], True)
        self.assertTrue(result["message"])
        self.assertEqual(result["members"], [{"id":"marketing","name":"Romi Tejada"},
                                             {"id":"engineering","name":"Mika Soren"}])
        self.assertEqual(result["roster"], ["coordinator", "marketing", "engineering"])
        self.assertEqual(result["version"], version + 1)
        self.f.restart()
        self.assertEqual(self.invite(HEADS, **fields), result)
        with self.assertRaises(store.Conflict):
            self.invite(ENGINEERING, **fields)
        repeat = self.invite(HEADS)
        self.assertEqual(repeat["version"], result["version"])
        shared = self.shared()
        self.assertEqual(shared["id"], result["huddle_id"])
        self.assertEqual(shared["members"], [{"id":key,"mode":"voice"} for key in result["roster"]])
        self.assertEqual(shared["messages"], [])
        self.assertFalse(self.base.room()["enabled"])
        self.assertFalse(self.f.tick())
        self.assertFalse(self.f.rows("SELECT 1 FROM org_questions"))
        self.assertEqual(self.f.usage()["calls"], 0)
        self.f.request.assert_not_called()

    def test_private_history_and_invite_are_absent_from_the_shared_exchange(self):
        self.base.ask("coordinator", "Private planning question")
        self.assertTrue(self.f.tick(answer="Private planning answer."))
        result = self.invite()
        self.assertEqual(self.shared()["messages"], [])
        self.assertEqual(self.f.usage()["calls"], 1)
        self.f.restart()
        for actor in ("coordinator", "engineering"):
            self.base.ask(actor, "Which part should we check?", huddle_id=result["huddle_id"])
            self.assertTrue(self.f.tick())
            prompt = json.dumps(self.f.sent[-1])
            self.assertNotIn("Private planning", prompt)
            self.assertNotIn(ENGINEERING, prompt)
        self.assertEqual(self.f.sent[-2]["earlier"], [])
        self.assertNotIn("Private planning", json.dumps(self.shared()))
        self.assertFalse(self.base.room()["enabled"])

    def test_team_promotes_only_requested_seats_and_preserves_join_boundaries(self):
        key = self.act("open_huddle")["huddle_id"]
        for actor in ("community", "engineering"):
            self.act("invite_huddle", huddle_id=key, member_id=actor, mode="chat")
        body = "Before the next invitation."
        floor = self.act("post_huddle", huddle_id=key, body=body)["message_id"]
        version = self.base.version()
        result = self.invite(HEADS, key)
        self.assertEqual(result["huddle_id"], key)
        self.assertEqual(result["roster"], ["community", "engineering", "marketing"])
        self.assertEqual(result["version"], version + 1)
        self.assertEqual(self.shared()["members"], [{"id":"community","mode":"chat"},
                                                    {"id":"engineering","mode":"voice"},
                                                    {"id":"marketing","mode":"voice"}])
        with self.assertRaises(store.Conflict):
            self.act("post_huddle", huddle_id=key, version=version, body="Stale audience")
        with self.assertRaises(store.Conflict):
            self.base.ask("engineering", version=version, huddle_id=key)
        with self.assertRaises(store.Conflict):
            self.base.ask("marketing", body, huddle_id=key, floor_id=floor)
        for actor, expected in (("marketing", []), ("engineering", [body])):
            self.base.ask(actor, huddle_id=key)
            self.assertTrue(self.f.tick())
            history = [m["body"] for m in self.f.sent[-1]["earlier"]]
            self.assertEqual(history[:1], expected)
            self.assertNotIn(HEADS, history)

    def test_private_command_cannot_silently_expand_an_existing_audience(self):
        key = self.act("open_huddle")["huddle_id"]
        self.act("invite_huddle", huddle_id=key, member_id="community", mode="chat")
        self.act("post_huddle", huddle_id=key, body="Earlier team discussion")
        original = self.shared()
        reply = self.invite()
        self.assertIs(reply["handled"], True)
        self.assertEqual(reply["huddle_id"], 0)
        self.assertEqual(reply["members"], [])
        self.assertNotIn("roster", reply)
        self.assertIn("room", reply["message"].lower())
        for value in ("community", "Idris Noll", "Earlier team discussion"):
            self.assertNotIn(value, json.dumps(reply))
        self.assertEqual(self.shared(), original)
        self.assertFalse(self.f.tick())
        self.f.request.assert_not_called()

    def test_compatible_private_room_can_resume_without_showing_new_guest_earlier_posts(self):
        key = self.act("open_huddle")["huddle_id"]
        self.act("invite_huddle", huddle_id=key, member_id="coordinator", mode="chat")
        self.act("post_huddle", huddle_id=key, body="Before the guest joined")
        result = self.invite()
        self.assertEqual(result["huddle_id"], key)
        self.assertEqual(result["roster"], ["coordinator", "engineering"])
        self.assertEqual([x["mode"] for x in self.shared()["members"]], ["voice", "voice"])
        self.base.ask("engineering", huddle_id=key)
        self.assertTrue(self.f.tick())
        self.assertEqual(self.f.sent[-1]["earlier"], [])

    def test_regular_speech_and_clarifications_never_open_post_or_ask(self):
        version = self.base.version()
        ordinary = self.invite("What did Engineering finish yesterday?")
        self.assertIs(ordinary["handled"], False)
        self.assertNotIn("roster", ordinary)
        reply = self.invite("Invite the head of Engineering and Unknown Visitor")
        self.assertIs(reply["handled"], True)
        self.assertTrue(reply["message"])
        self.assertEqual((reply["members"],reply["huddle_id"],reply["version"]), ([],0,version))
        self.assertIsNone(self.shared())
        self.assertFalse(self.f.rows("SELECT 1 FROM org_questions"))
        self.assertFalse(self.f.tick())
        self.f.request.assert_not_called()

    def test_spanish_invitation_keeps_the_current_private_speaker_once(self):
        result = self.invite("Invita a Mika Soren y a Romi Tejada a esta llamada.", member_id="engineering")
        self.assertEqual(result["roster"], ["engineering", "marketing"])
        self.assertEqual([m["id"] for m in result["members"]], ["engineering", "marketing"])
        self.assertEqual(self.shared()["messages"], [])
        self.assertFalse(self.f.tick())
        self.f.request.assert_not_called()

    def test_pending_private_and_team_replies_reject_invites_until_they_end(self):
        self.base.ask()
        with self.assertRaises(store.Conflict):
            self.invite()
        self.assertIsNone(self.shared())
        self.act("stop")
        key = self.invite()["huddle_id"]
        self.base.ask("engineering", huddle_id=key)
        before = self.shared()

        def while_speaking():
            with self.assertRaises(store.Conflict):
                self.invite(HEADS, key)

        self.assertTrue(self.f.tick(during=while_speaking))
        self.assertEqual(self.shared()["members"], before["members"])
        self.assertEqual(self.f.usage()["calls"], 1)
        self.assertEqual(self.invite(HEADS, key)["roster"], ["coordinator", "engineering", "marketing"])

    def test_stale_stop_room_version_and_original_receipt_cannot_reopen_or_join(self):
        self.act("start")
        version = self.base.version()
        self.act("stop")
        with self.assertRaises(store.Conflict):
            self.invite(version=version)
        fields = dict(version=self.base.version(), request_id="old-invite")
        original = self.invite(**fields)
        old = original["huddle_id"]
        self.act("close_huddle", huddle_id=old)
        key = self.act("open_huddle")["huddle_id"]
        with self.assertRaises(store.Conflict):
            self.invite(key=old)
        self.assertEqual(self.invite(**fields), original)
        self.assertEqual(self.shared()["id"], key)
        self.assertEqual(self.shared()["members"], [])
        self.assertFalse(self.f.tick())

    def test_invalid_or_retired_private_member_does_not_create_a_room(self):
        self.act("retire", member_id=room.ACTOR, replace=False, body="Rotate duties")
        for bad in (dict(member_id=room.ACTOR), dict(member_id=None), dict(member_id="missing"),
                    dict(body=" "), dict(huddle_id=False), dict(huddle_id="0"), dict(huddle_id=-1)):
            data = dict(body=ENGINEERING, huddle_id=0, member_id="coordinator")
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.act("voice_invite", **{**data, **bad})
        self.assertIsNone(self.shared())
        self.assertFalse(self.f.rows("SELECT 1 FROM org_questions"))

    def test_failed_second_seat_rolls_back_room_members_version_and_receipt(self):
        args = dict(request_id="transient-failure", version=self.base.version())
        self.f.update("""CREATE TRIGGER interrupt_guest BEFORE INSERT ON org_huddle_members
                       WHEN new.member_id='engineering' BEGIN SELECT raise(ABORT, 'busy'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.invite(**args)
        self.f.restart()
        self.assertIsNone(self.shared())
        self.assertEqual(self.base.version(), args["version"])
        self.assertFalse(self.f.rows("SELECT 1 FROM org_huddle_members"))
        self.assertFalse(self.f.rows("SELECT 1 FROM org_receipts WHERE request_id=?", args["request_id"]))
        self.f.update("DROP TRIGGER interrupt_guest")
        self.assertEqual(self.invite(**args)["roster"], ["coordinator", "engineering"])

    def test_concurrent_private_requests_cannot_merge_audiences(self):
        initial = dict(action="voice_invite", version=self.base.version(), huddle_id=0, member_id="coordinator")

        def submit(index):
            data = dict(initial, request_id=f"tab-{index}", body=(ENGINEERING, HEADS)[index])
            try:
                return organization.act(self.f.swarm, data, now=self.f.now)
            except store.Conflict:
                return None

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(submit, range(2)))
        winner, = [row for row in results if row]
        self.assertEqual(winner["roster"], [m["id"] for m in self.shared()["members"]])
        self.assertEqual(self.base.version(), initial["version"] + 1)
        self.assertFalse(self.f.tick())
        self.f.request.assert_not_called()
