"""Synthetic Standup history and in-flight corrections. No external calls."""

from unittest import TestCase

from studio import org_episodes, org_store
from tests import test_org_huddle as scripted


class RoomRecall(TestCase):
    def setUp(self):
        self.room = scripted.TeamStandup()
        self.addCleanup(self.room.doCleanups)
        self.room.setUp()
        self.f = self.room.f
        self.room.invite("engineering")
        self.room.invite("coordinator")

    def post(self, text):
        return self.room.act("post_huddle", body=text)["message_id"]

    def close(self):
        self.room.act("close_huddle")
        self.f.restart()

    def private(self, actor, text):
        self.room.base.ask(actor, text)
        self.assertTrue(self.f.tick(after=5, answer="Okay."))
        return self.f.sent[-1].get("earlier_studio", [])

    def test_direct_answer_follows_its_question_only_for_original_participants(self):
        question = "Where should we hold the picnic?"
        self.room.ask("engineering", question)
        self.assertTrue(self.f.tick(during=lambda: self.room.invite("marketing"), answer="Birch Grove."))
        self.close()
        mine = self.private("engineering", "Where did you suggest holding the picnic?")
        self.assertEqual([(r["sender"], r["text"]) for r in mine],
                         [("owner", question), ("you", "Birch Grove.")])
        query = "What did Engineering suggest for the picnic in the team room?"
        heard = self.private("coordinator", query)
        self.assertIn(("engineering", "Birch Grove."), [(r["sender"], r["text"]) for r in heard])
        self.assertFalse(self.private("marketing", query))

    def test_floor_answers_stay_with_their_post_and_ignore_passes(self):
        self.room.invite("marketing")
        self.room.ask("engineering", "What is on the menu?")
        self.assertTrue(self.f.tick(answer="Soup."))
        question = "What color should we pick for the banner?"
        floor = self.post(question)
        for speaker, answer in (("coordinator", "[pass]"), ("engineering", "Teal."), ("marketing", "Blue.")):
            self.room.ask(speaker, question, floor_id=floor)
            self.assertTrue(self.f.tick(after=5, answer=answer))
        self.close()
        rows = self.private("coordinator", "What colors did the team suggest for the banner in our last standup?")
        self.assertCountEqual([(r["sender"], r["text"]) for r in rows],
                              [("owner", question), ("engineering", "Teal."), ("marketing", "Blue.")])
        self.assertTrue(all(r["via"]=="team room" and "post_id" not in r and "room_id" not in r for r in rows))

    def test_team_room_request_uses_room_even_with_newer_private_material(self):
        post = "The installer tag is Cobalt."
        self.post(post)
        self.close()
        self.assertEqual(self.private("coordinator", "What did we decide at the last standup?")[0]["text"], post)
        self.assertEqual(self.private("engineering", "What did I say in our last standup?")[0]["text"], post)
        for label in ("Copper", "Lime", "Berry"):
            self.private("engineering", f"The installer tag is {label}.")
        result = self.private("engineering", "What installer tag did I suggest in the team room?")
        self.assertEqual([r["text"] for r in result], [post])
        with org_store.database(self.f.path) as db:
            for source in ("the last Google Meet", "Google Meet", "the previous call", "this Google Meet"):
                query = f"What installer tag did I suggest in {source}?"
                self.assertFalse(org_episodes.statements(db, query, self.f.now, member="engineering"))

    def correction(self, change):
        f = self.f
        self.post("The picnic date is Thursday.")
        for phase, count in (("before", 0), ("during", 1)):
            with self.subTest(phase=phase):
                item = self.room.ask("engineering", "What is the picnic date?")
                self.assertTrue(f.tick(after=5, answer="Thursday.", **{phase:change}))
                f.restart()
                status = f.one("SELECT status,answer FROM org_questions WHERE id=?", item)
                self.assertEqual(tuple(status), ("cancelled", ""))
                self.assertEqual((len(f.sent), f.usage()["calls"]), (count, count))
                self.assertFalse(f.rows("SELECT 1 FROM org_huddle_messages WHERE member_id!='owner'"))

    def test_owner_correction_in_the_room_cancels_direct_reply(self):
        self.correction(lambda: self.post("Actually, make that Friday instead."))

    def test_owner_correction_in_direct_message_cancels_room_reply(self):
        self.correction(lambda: self.room.base.act("message", member_id="engineering",
                                                  body="Correction. Our picnic date is Friday."))

    def test_unrelated_post_and_private_turn_stay_independent(self):
        item = self.room.ask("engineering", "What is the picnic date?")
        self.assertTrue(self.f.tick(before=lambda: self.post("The picnic banner is teal."),
                                    during=lambda: self.post("Use bigger letters."), answer="Friday."))
        self.assertEqual(self.room.base.stage(item)["answer"], "Friday.")
        private = self.room.base.ask("engineering", "When is our review?")
        self.assertTrue(self.f.tick(during=lambda: self.post("Correction. The picnic is Sunday."), answer="Monday."))
        self.assertEqual(self.room.base.stage(private)["answer"], "Monday.")
