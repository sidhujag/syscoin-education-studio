"""One worker reply can repeat a vote without reopening a settled question."""
from unittest import TestCase

from studio import org_chat, org_store
from tests import test_org_groups as rooms


ACTOR = "spanish-examples"
LEAD = "community-spanish"
ANSWER = "There are twelve samples."
WARNING = "I couldn't deliver every message. "
CONFLICT = "Finish any outstanding replies and check the latest agreement."
STALE = "Check the latest group, replies and reporting line before acting."


class VoteBatch(TestCase):
    def setUp(self):
        self.rig = rooms.Groups()
        self.addCleanup(self.rig.doCleanups)
        self.rig.setUp()
        self.f = self.rig.f
        self.room = self.rig.room()
        self.vote = dict(action="conclude_group", group_id=self.room)

    def reply(self, *between, actor=ACTOR, during=None, extra=()):
        question = self.f.ask(actor, "How many samples in three sets of four?")
        self.assertTrue(self.f.tick(report=ANSWER, during=during,
                                   messages=[self.vote, *between, self.vote.copy(), *extra]))
        self.f.restart()
        with self.rig.db() as db:
            items = org_chat.history(db, self.f.now, "dm:"+actor)["items"]
        answer, = [item for item in items if item["answers"] == [question]]
        return answer["body"]

    def returns(self):
        return [r[0] for r in self.f.rows("SELECT body FROM org_events WHERE kind='returned' ORDER BY id")]

    def test_duplicate_vote_preserves_independent_owner_answer(self):
        self.assertEqual(self.reply(), ANSWER)
        self.assertEqual(self.returns(), [])
        self.assertEqual(self.f.one("SELECT action FROM org_group_actions")[0], "agreed")
        self.assertFalse(self.rig.status(self.room)["concluded"])

    def test_final_vote_concludes_once_and_prior_packet_stays_stale(self):
        self.rig.decide(self.room, LEAD)
        packet = self.rig.packet(ACTOR)[0]
        self.assertEqual(self.reply(), ANSWER)
        self.assertEqual([r[0] for r in self.f.rows("SELECT action FROM org_group_actions ORDER BY id")],
                         ["agreed", "agreed", "concluded"])
        self.assertTrue(self.rig.status(self.room)["concluded"])
        with self.assertRaises(org_store.Conflict):
            self.rig.decide(self.room, ACTOR, packet=packet)

    def test_unrelated_room_gets_its_own_vote(self):
        other = self.rig.room("Guide", "For reference only. The guide is ready.")
        self.assertEqual(self.reply(dict(self.vote, group_id=other)), ANSWER)
        self.assertEqual([r[0] for r in self.f.rows("SELECT room FROM org_group_actions ORDER BY id")],
                         [self.room, other])

    def test_vote_already_saved_outside_the_batch_is_still_rejected(self):
        packet = self.rig.packet(ACTOR)[0]
        body = self.reply(during=lambda: self.rig.decide(self.room, ACTOR, packet=packet))
        self.assertEqual(body, WARNING+CONFLICT)
        self.assertEqual(self.returns(), [CONFLICT, CONFLICT])
        self.assertEqual(self.f.one("SELECT action FROM org_group_actions")[0], "agreed")

    def test_new_post_between_votes_still_requires_fresh_agreement(self):
        post = dict(action="group_message", group_id=self.room, body="For reference only. A date changed.")
        self.assertEqual(self.reply(post), WARNING+STALE)
        self.assertEqual(self.rig.status(self.room)["agreed"], 0)

    def test_membership_change_even_when_voter_stays_in_room(self):
        change = dict(action="remove_group", group_id=self.room, members=[ACTOR], teams=[])
        self.assertEqual(self.reply(change, actor=LEAD), WARNING+STALE)
        self.assertEqual(self.rig.page(self.room)["group"]["revision"], 2)
        self.assertEqual(self.rig.status(self.room)["agreed"], 0)

    def test_other_failed_delivery_is_still_reported(self):
        invalid = dict(to="marketing", subject="Notice", body="The sample is ready.")
        self.assertEqual(self.reply(invalid), WARNING+"Choose a current contact from your reporting line.")
        self.assertEqual(len(self.returns()), 1)

    def test_repeats_do_not_expand_message_limit(self):
        extra = dict(to=LEAD, subject="Notice", body="The sample is ready.")
        self.assertIn("Only the first three message actions", self.reply(self.vote.copy(), extra=[extra]))
        self.assertEqual(len(self.returns()), 1)
        self.assertFalse(self.f.rows("SELECT id FROM org_events WHERE kind='handoff'"))
