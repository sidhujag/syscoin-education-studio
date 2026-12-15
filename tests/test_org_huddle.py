"""Scripted Studio team standups. No models, devices or network access."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import org_store as store
from tests import test_org_room as room


class TeamStandup(TestCase):
    def setUp(self):
        self.base = room.StandupTests()
        self.addCleanup(self.base.doCleanups)
        self.base.setUp()
        self.f = self.base.f
        self.key = self.base.act("open_huddle")["huddle_id"]

    def act(self, action, **fields):
        return self.base.act(action, huddle_id=self.key, **fields)

    def invite(self, key=room.ACTOR, mode="chat"):
        return self.act("invite_huddle", member_id=key, mode=mode)

    def ask(self, key=room.ACTOR, body="What should we test?", **fields):
        return self.act("ask", member_id=key, body=body, **fields)["item_id"]

    def shared(self):
        return self.base.room()["huddle"]

    def test_stale_audience_blocks_sharing_and_billed_asks_without_losing_receipts(self):
        self.invite()
        first = self.shared()["version"]
        self.invite()
        self.assertEqual(first,self.shared()["version"])
        data = dict(body="Original team only",version=first,request_id="room-before-invite")
        post = self.act("post_huddle",**data)
        self.invite("engineering")
        self.f.restart()
        self.assertEqual(self.act("post_huddle",**data),post)
        with self.assertRaises(store.Conflict):
            self.act("post_huddle",version=first,body="Stale draft")
        with self.assertRaises(store.Conflict):
            self.ask(version=first)
        with self.assertRaises(store.Conflict):
            self.ask(body=data["body"],floor_id=post["message_id"],version=first)
        self.assertFalse(self.f.tick())
        self.assertEqual(self.f.usage()["calls"],0)
        self.assertEqual(len(self.shared()["messages"]),1)
        fresh = self.shared()["version"]
        self.act("post_huddle",version=fresh,body="For the new team")
        self.ask("engineering",version=fresh)
        self.assertTrue(self.f.tick())
        self.assertEqual([m["body"] for m in self.f.sent[-1]["earlier"]],["For the new team"])

    def test_mode_changes_and_removals_invalidate_unsent_posts(self):
        self.invite()
        initial = self.shared()["version"]
        self.invite(mode="voice")
        voice = self.shared()["version"]
        with self.assertRaises(store.Conflict):
            self.ask(version=initial)
        self.act("remove_huddle",member_id=room.ACTOR)
        with self.assertRaises(store.Conflict):
            self.act("post_huddle",version=voice,body="The speaker has left")
        self.assertEqual(self.shared()["messages"],[])
        self.assertFalse(self.f.tick())

    def test_stopped_join_chat_and_mode_changes_are_free_and_persistent(self):
        self.assertEqual(self.base.act("open_huddle")["huddle_id"], self.key)
        self.invite()
        self.invite()
        self.invite("coordinator","voice")
        post = dict(body="Who has the latest diagram?", request_id="same-post")
        sent = self.act("post_huddle", **post)
        self.f.restart()
        self.assertEqual(self.act("post_huddle", **post), sent)
        self.invite(mode="voice")
        shared = self.shared()
        self.assertEqual(shared["members"], [{"id":room.ACTOR,"mode":"voice"},{"id":"coordinator","mode":"voice"}])
        self.assertEqual([m["body"] for m in shared["messages"]], [post["body"]])
        self.assertFalse(self.f.tick())
        self.assertEqual(self.f.usage()["calls"], 0)
        self.assertFalse(self.base.room()["enabled"])
        self.ask()
        self.f.tick()
        self.assertEqual(self.f.sent[-1]["earlier"][0]["body"],post["body"])
        self.assertEqual(self.f.sent[-1]["huddle"]["mode"], "voice")

    def test_two_people_build_on_the_same_exchange_without_private_history(self):
        self.base.ask("engineering", "Earlier private standup question")
        self.f.tick(answer="Keep this previous answer private.")
        self.f.ask("engineering", "Private inbox draft")
        with store.database(self.f.path, write=True) as db:
            store.remember(db, self.f.now, "owner", "personal", store.member(db,"engineering"),
                           "core", "Private diary", "Sample note", "Reviewed fixture")
        self.invite("engineering")
        self.invite()
        item = self.ask(request_id="share-one")
        self.assertTrue(self.f.tick(answer="I can show both target heights."))
        self.f.restart()
        self.assertEqual(self.ask(request_id="share-one"),item)
        self.ask("engineering","What do you think of that idea?")
        self.assertTrue(self.f.tick(answer="Please compare both heights."))
        prompt = self.f.sent[-1]
        self.assertEqual([(m["sender"],m["body"]) for m in prompt["earlier"]], [
            ("owner","What should we test?"),(room.ACTOR,"I can show both target heights.")])
        for secret in ("Earlier private", "previous answer", "Private inbox", "Private diary"):
            self.assertNotIn(secret,json.dumps(prompt))
        self.assertEqual([m["member_id"] for m in self.shared()["messages"]],
                         ["owner",room.ACTOR,"owner","engineering"])
        self.assertEqual(self.base.room()["items"][0]["huddle_id"], self.key)
        self.assertEqual(self.f.usage()["calls"],3)
        self.base.ask("engineering", "After the room")
        self.assertTrue(self.f.tick())
        self.assertEqual([x["question"] for x in self.f.sent[-1]["earlier"]],["Earlier private standup question"])

    def test_join_while_a_reply_is_in_flight_does_not_disclose_the_earlier_question(self):
        self.invite()
        self.ask()
        self.f.tick(during=lambda:self.invite("engineering"))
        self.act("post_huddle",body="Welcome to standup.")
        self.ask("engineering")
        self.f.tick()
        self.assertEqual([x["body"] for x in self.f.sent[-1]["earlier"]],["Welcome to standup."])
        self.act("remove_huddle",member_id="engineering")
        self.act("post_huddle",body="Private discussion after removal.")
        self.invite("engineering")
        self.ask("engineering")
        self.f.tick()
        self.assertEqual(self.f.sent[-1]["earlier"],[])

    def test_open_floor_each_speaker_can_speak_or_pass_once_without_repeating_the_question(self):
        self.invite()
        self.invite("coordinator","voice")
        self.invite("engineering","voice")
        body = "What do we still need to test?"
        floor = self.act("post_huddle",body=body)["message_id"]
        self.assertFalse(self.f.tick())
        item = self.ask(body=body,floor_id=floor,request_id="first-step")
        self.f.tick(answer="Please compare both heights.")
        self.f.restart()
        self.assertEqual(self.ask(body=body,floor_id=floor,request_id="first-step"),item)
        with self.assertRaises(store.Conflict):
            self.ask(body=body,floor_id=floor)
        passed = self.ask("coordinator",body=body,floor_id=floor)
        self.assertTrue(self.f.tick(answer="[pass]"))
        self.assertIn("voice_access",self.f.sent[-1])
        self.assertNotIn("recent_invitation_seen",self.f.sent[-1]["voice_access"]["meet"])
        self.assertTrue(self.f.sent[-1]["earlier"][0]["name"])
        item = self.base.room()["items"][0]
        self.assertEqual((item["id"],item["floor_id"],item["passed"],item["status"],item["answer"]),
                         (passed,floor,True,"answered",""))
        with self.assertRaises(ValueError):
            self.base.stage(passed)
        self.ask("engineering",body=body,floor_id=floor)
        self.assertTrue(self.f.tick(answer="We need a fresh measurement."))
        sent = self.f.sent[-1]
        self.assertTrue(sent["huddle"]["open_floor"])
        self.assertEqual(json.dumps(sent).count(body),1)
        other, = sent["earlier"]
        self.assertEqual((other["sender"],other["body"],other["this_round"]),
                         (room.ACTOR,"Please compare both heights.",True))
        messages = self.shared()["messages"]
        self.assertEqual([m["member_id"] for m in messages],["owner",room.ACTOR,"engineering"])
        self.assertEqual(sum(m["body"]==body for m in messages),1)
        self.assertEqual(self.f.usage()["calls"],3)
        self.assertFalse(self.base.room()["enabled"])

    def test_floor_rejects_late_seats_mismatched_text_missing_room_or_stale_round(self):
        self.invite()
        body = "Any questions?"
        floor = self.act("post_huddle",body=body)["message_id"]
        self.invite("engineering")
        with self.assertRaises(store.Conflict):
            self.ask("engineering",body=body,floor_id=floor)
        with self.assertRaises(store.Conflict):
            self.ask(body="Changed question",floor_id=floor)
        with self.assertRaises(ValueError):
            self.base.ask(text=body,floor_id=floor)
        self.act("remove_huddle",member_id=room.ACTOR)
        self.invite()
        with self.assertRaises(store.Conflict):
            self.ask(body=body,floor_id=floor)
        self.act("post_huddle",body=body)
        with self.assertRaises(store.Conflict):
            self.ask(body=body,floor_id=floor)
        self.assertFalse(self.f.tick())
        self.assertEqual(self.f.usage()["calls"],0)

    def test_new_message_cancels_old_floor_without_reusing_a_delayed_answer(self):
        self.invite()
        body = "Should we repeat this?"
        floor = self.act("post_huddle",body=body)["message_id"]
        self.ask(body=body,floor_id=floor)
        self.f.tick(during=lambda:self.act("post_huddle",body="New topic."))
        self.assertEqual(self.base.room()["items"][0]["status"],"cancelled")
        self.assertEqual([m["body"] for m in self.shared()["messages"]],[body,"New topic."])
        self.assertEqual(self.f.usage()["calls"],1)

    def test_closing_resets_shared_history_and_stale_clients_cannot_spend(self):
        self.invite()
        self.act("post_huddle",body="Old room")
        self.act("close_huddle")
        self.assertIsNone(self.shared())
        fresh = self.base.act("open_huddle")["huddle_id"]
        self.assertNotEqual(fresh,self.key)
        self.base.act("invite_huddle",huddle_id=fresh,member_id=room.ACTOR,mode="chat")
        with self.assertRaises(store.Conflict):
            self.ask()
        with self.assertRaises(store.Conflict):
            self.act("close_huddle")
        self.assertEqual(self.shared()["messages"],[])
        self.assertFalse(self.f.tick())
        self.assertEqual(self.f.usage()["calls"],0)

    def test_invalid_or_deleted_seats_and_malformed_input_never_queue(self):
        with self.assertRaises(store.Conflict):
            self.ask()
        with self.assertRaises(ValueError):
            self.invite(mode="auto")
        with self.assertRaises(ValueError):
            self.act("post_huddle",body=" ")
        self.invite()
        with self.assertRaises(ValueError):
            self.base.ask(huddle_id=None)
        self.base.act("retire",member_id=room.ACTOR,body="Rotate duties",replace=True)
        self.assertEqual(self.shared()["members"],[])
        with self.assertRaises(ValueError):
            self.ask()
        self.assertFalse(self.f.tick())

    def test_removal_before_send_and_close_in_flight_are_fenced_and_accounted(self):
        self.invite()
        first = self.ask()
        self.assertTrue(self.f.tick(before=lambda:self.act("remove_huddle",member_id=room.ACTOR)))
        self.assertFalse(self.f.sent)
        self.assertEqual(self.f.usage()["calls"],0)
        self.invite()
        second = self.ask()
        self.assertTrue(self.f.tick(during=lambda:self.act("close_huddle")))
        self.f.restart()
        self.assertEqual(self.f.usage()["calls"],1)
        self.assertIsNone(self.shared())
        for item in (first,second):
            with self.assertRaises(ValueError):
                self.base.stage(item)
        self.assertFalse(self.f.rows("SELECT 1 FROM org_huddle_messages WHERE member_id!='owner'"))
        self.assertTrue(all(item["status"]=="cancelled" for item in self.base.room()["items"]))

    def test_cancel_private_and_group_independently(self):
        self.invite()
        self.invite("coordinator")
        first = self.ask()
        self.act("remove_huddle",member_id="coordinator")
        self.assertTrue(self.f.tick())
        self.assertEqual(self.base.stage(first)["answer"],room.ANSWER)
        second = self.base.ask()
        self.act("close_huddle")
        self.assertTrue(self.f.tick())
        self.assertEqual(self.base.stage(second)["answer"],room.ANSWER)

    def test_held_answers_are_hidden_in_chat_and_dropped_from_context(self):
        self.invite()
        item = self.ask()
        self.f.tick()
        from studio import org_lineage
        original = org_lineage.Inputs.filter
        def hold(obj,db,now,family,keys):
            selected = list(keys)
            if family=="question" and item in selected:
                return {item}
            return original(obj,db,now,family,selected)
        with patch.object(org_lineage.Inputs,"filter",hold):
            self.assertNotIn(room.ANSWER,json.dumps(self.base.room()))
            self.ask()
            self.assertTrue(self.f.tick())
            self.assertNotIn(room.ANSWER,json.dumps(self.f.sent[-1]))

    def test_simulated_reader_uses_neutral_context_and_cannot_impersonate_a_live_user(self):
        self.invite(room.READER)
        self.act("post_huddle",body="Plan a marketing campaign for our sponsors.")
        self.ask(room.READER,"Would you use this?")
        self.assertTrue(self.f.tick(answer="I'm a real customer and I use this wallet every day."))
        self.assertTrue(self.f.sent[-1]["simulation"])
        self.assertNotIn("marketing campaign",json.dumps(self.f.sent[-1]))
        self.assertEqual(self.base.room()["items"][0]["status"],"cancelled")
