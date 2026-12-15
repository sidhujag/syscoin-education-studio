"""Exercise Studio brief handoffs and chat receipts with a scripted, offline team."""
from unittest import TestCase

from studio import org_chat, org_store
from tests import test_org_coordination as fixtures


DRAFT = dict(kind="brief", title="Private copy", body="X draft\nCheck the two targets separately.")
QUESTION = "Separately, what is the feedback deadline?"
ANSWER = "Send feedback by Friday."


class MarketingReceipts(TestCase):
    def setUp(self):
        c = self.c = fixtures.Coordination()
        self.addCleanup(c.doCleanups)
        c.setUp()
        self.r = c.r
        c.create("marketing")
        c.turn("coordinator", lead="marketing", status="active")
        self.assignment = self.r.one("SELECT assignment_id FROM org_projects")[0]

    def chat(self):
        with org_store.database(self.r.path) as db:
            return org_chat.history(db, self.r.now, "dm:marketing")["items"]

    def pending(self):
        return {r[0] for r in self.r.rows("SELECT id FROM org_events WHERE peer_id='marketing' AND unread")}

    def submit(self, status="done", **kw):
        return self.c.turn("marketing", status=status, deliverable=DRAFT, report=ANSWER,
                           revisit_minutes=480, **kw)

    def test_lead_finishes_draft_for_review_but_cannot_close_the_brief(self):
        question = self.r.ask("marketing", QUESTION)
        self.submit()
        self.r.restart()
        item = self.c.item()
        self.assertEqual((item["phase"],item["status"],item["local_accepted"]),
                         ("check_marketing","active",False))
        self.assertEqual(item["work"]["marketing"]["id"],1)
        self.assertEqual(self.r.one("SELECT body FROM org_work")[0],DRAFT["body"])
        self.assertIsNone(self.r.one("SELECT work_id FROM org_events WHERE id=?",self.assignment)[0])
        self.assertFalse(self.pending())
        self.assertEqual(tuple(self.r.one("SELECT peer_id,work_id FROM org_events WHERE unread")),
                         ("coordinator",1))
        original, answer = self.chat()
        self.assertEqual((original["id"],original["unread"]),(question,0))
        self.assertEqual((answer["body"],answer["answers"]),(ANSWER,[question]))
        self.assertEqual(self.r.usage()["calls"],2)
        self.c.turn("coordinator",status="done")
        self.assertEqual(self.c.item()["phase"],"owner")

    def test_rejected_reassignment_keeps_assignment_and_dm_for_one_correction(self):
        question = self.r.ask("marketing", QUESTION)
        self.submit(lead="engineering")
        self.r.restart()
        self.assertEqual(self.pending(),{self.assignment,question})
        self.assertEqual(self.c.item()["phase"],"marketing")
        self.assertFalse(self.r.rows("SELECT id FROM org_work"))
        self.assertEqual([m["body"] for m in self.chat()],[QUESTION])
        self.assertFalse(self.r.rows("SELECT * FROM org_chat_answers"))
        self.assertFalse(self.r.tick(after=894))
        prompt = self.submit(status="")
        self.assertIn("previous project update was held", self.r.request.call_args.args[4])
        self.assertEqual({m["id"] for m in prompt["messages"]},{self.assignment,question})
        self.assertEqual(self.c.item()["phase"],"check_marketing")
        self.assertFalse(self.pending())
        self.assertEqual(self.chat()[-1]["answers"],[question])
        self.assertEqual(self.r.usage()["calls"],3)

    def test_repeated_hold_is_visible_and_does_not_buy_another_early_turn(self):
        self.submit(status="paused")
        self.assertFalse(self.r.tick(after=894))
        self.submit(status="paused")
        self.r.restart()
        self.assertEqual(self.pending(),{self.assignment})
        notice = self.r.one("SELECT title,reply_to FROM org_events WHERE attention")
        self.assertEqual(tuple(notice),("Project change held",self.assignment))
        self.assertFalse(self.r.tick(after=900))
        self.assertEqual(self.r.usage()["calls"],3)
        self.r.ask("marketing","Check that assignment again.")
        self.submit(status="paused")
        self.assertEqual(self.r.one("SELECT count(*) FROM org_events WHERE attention")[0],1)
        self.assertFalse(self.r.tick(after=6))

    def test_later_owner_direction_wakes_early_without_losing_the_original(self):
        self.submit(status="paused",during=lambda:self.r.ask("marketing",QUESTION))
        self.r.restart()
        self.assertEqual(len(self.pending()),2)
        prompt = self.submit(status="")
        self.assertIn(QUESTION,[m["body"] for m in prompt["messages"]])
        self.assertFalse(self.pending())
        self.assertEqual(self.chat()[-1]["body"],ANSWER)

    def test_stop_and_archive_cancel_recovery_of_exact_assignment(self):
        self.submit(status="paused")
        self.r.stop()
        self.r.restart()
        self.assertFalse(self.r.tick(after=900))
        self.c.decide("archive")
        self.assertFalse(self.pending())
        self.assertEqual(self.c.item()["phase"],"archived")
        self.assertEqual(self.r.usage()["calls"],2)

    def test_archive_during_recovery_restores_ordinary_schedule(self):
        self.submit(status="paused")
        self.r.restart()
        self.c.decide("archive")
        self.assertFalse(self.pending())
        self.assertFalse(self.r.tick(after=900))
        self.assertEqual(self.r.usage()["calls"],2)
        self.assertEqual(self.r.one("SELECT next_at FROM org_minds WHERE id='marketing'")[0],
                         self.r.now-900+480*60)

    def test_done_without_work_still_needs_a_submission(self):
        self.c.turn("marketing", status="done")
        self.assertEqual(self.c.item()["phase"],"marketing")
        self.assertIsNone(self.c.item()["work"]["marketing"])
        self.assertEqual(self.pending(),{self.assignment})
        self.assertFalse(self.r.tick(after=6))

    def test_wrong_project_id_cannot_consume_either_assignment_or_loop(self):
        self.c.create("marketing",title="Separate brief")
        self.c.turn("coordinator",key=2,lead="marketing",status="active")
        self.submit(key=2)
        self.assertEqual(len(self.pending()),2)
        self.assertFalse(self.r.rows("SELECT id FROM org_work"))
        self.assertFalse(self.r.tick(after=6))
        self.assertEqual(self.r.usage()["calls"],3)

    def test_funding_cannot_become_a_marketing_submission(self):
        self.c.turn("marketing",status="done",deliverable=dict(DRAFT,kind="funding"))
        self.assertEqual(self.c.item()["phase"],"marketing")
        self.assertFalse(self.r.rows("SELECT id FROM org_work"))
        self.assertFalse(self.r.rows("SELECT id FROM org_events WHERE peer_id='coordinator' AND unread"))
        self.assertEqual(self.pending(),{self.assignment})
